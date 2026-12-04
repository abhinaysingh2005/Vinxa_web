import asyncio
import json
from types import SimpleNamespace
from pathlib import Path
import httpx
import pytest
from fastapi.testclient import TestClient
from backend.app.main import create_app
from backend.app.sessions import Session
from backend.app.memory.store import Store
from backend.app.memory.retrieval import sources, Retriever, split_text
from backend.app.intelligence.engine import GroqEngine, reconcile, validate_report


def settings(path,provider='deepgram'):
    return SimpleNamespace(provider=provider,device_token='test',db_path=str(path))

class FakeSpeech:
    def __init__(self,settings,emit): self.emit=emit
    async def open(self): pass
    async def send_audio(self,data): pass
    async def end_utterance(self): await self.emit('We selected Railway for hosting.',True,0,.02,None)
    async def finish(self): pass
    async def abort(self): pass


def record(client):
    with client.websocket_connect('/ws/device/test',headers={'Authorization':'Bearer test'}) as d:
        assert d.receive_json()['type']=='device.connected'
        d.send_json({'type':'session.arm'}); sid=d.receive_json()['session_id']
        d.send_json({'type':'speech.started','start_ms':0});d.send_bytes(bytes(640));d.send_json({'type':'speech.ended'});d.send_json({'type':'session.stop'});assert d.receive_json()['type']=='session.complete'
    return sid


def pdf_bytes():
    import fitz
    with fitz.open() as pdf:
        pdf.new_page().insert_text((50,80),'The workshop is scheduled for 14 December.')
        pdf.new_page().insert_text((50,80),'The registration code is NOVA42.')
        return pdf.tobytes()


def fake_groq(invalid=False):
    def handler(request):
        payload=json.loads(request.content)
        data=json.loads(payload['messages'][1]['content'])
        assert 'sources' in data and 'question' in data
        src=data['sources'][0]
        raw={'answer':'Reported: '+src['text'],'status':'supported','citations':[{'source_id':src['id'],'quote':'invented quote' if invalid else src['text']}]}
        return httpx.Response(200,json={'choices':[{'message':{'content':json.dumps(raw)}}]})
    return GroqEngine('test','test',httpx.MockTransport(handler))


def test_restart_and_session_deletion(tmp_path):
    path=tmp_path/'memory.db'
    with TestClient(create_app(settings(path),FakeSpeech)) as c:
        sid=record(c)
        assert c.get('/health').json()['storage']=='sqlite'
    with TestClient(create_app(settings(path),FakeSpeech)) as c:
        snap=c.get('/api/sessions/'+sid).json()
        assert snap['segments'][0]['text']=='We selected Railway for hosting.'
        assert snap['session']['analysis_status']=='disabled'
        assert c.get('/api/sessions').json()[0]['id']==sid
        answer=c.post('/api/memory/ask',json={'question':'Which hosting provider?'}).json()
        assert answer['sources'][0]['source_id']==sid
        assert answer['sources'][0]['start_ms']==0
        assert c.delete('/api/sessions/'+sid).json()['deleted']
    with TestClient(create_app(settings(path),FakeSpeech)) as c:
        assert c.get('/api/sessions/'+sid).status_code==404
        assert c.post('/api/memory/ask',json={'question':'Which hosting provider?'}).json()['sources']==[]


def test_pdf_persistence_citation_and_delete(tmp_path):
    path=tmp_path/'memory.db'
    with TestClient(create_app(settings(path))) as c:
        r=c.post('/api/documents',files={'file':('workshop.pdf',pdf_bytes(),'application/pdf')})
        assert r.status_code==201,r.text
        did=r.json()['id']; assert r.json()['chunk_count']==2
    with TestClient(create_app(settings(path),intelligence_engine=fake_groq())) as c:
        assert c.get('/api/documents').json()[0]['id']==did
        ans=c.post('/api/memory/ask',json={'question':'What is the registration code?','kind':'document'}).json()
        assert ans['status']=='supported' and 'NOVA42' in ans['answer']
        assert ans['sources'][0]['page']==2
        assert ans['citations'][0]['source_id']==ans['sources'][0]['id']
        assert c.delete('/api/documents/'+did).status_code==200
        assert c.get('/api/documents').json()==[]
        assert c.post('/api/memory/ask',json={'question':'registration code'}).json()['status']=='insufficient_information'


def test_invalid_citation_rejected(tmp_path):
    with TestClient(create_app(settings(tmp_path/'mem.db'),intelligence_engine=fake_groq(True))) as c:
        c.post('/api/documents',files={'file':('workshop.pdf',pdf_bytes(),'application/pdf')})
        ans=c.post('/api/memory/ask',json={'question':'registration code'}).json()
        assert ans['status']=='insufficient_information' and not ans['citations'] and ans['sources']


def test_mock_not_retrieved(tmp_path):
    with TestClient(create_app(settings(tmp_path/'mem.db','mock'))) as c:
        sid=record(c)
        assert c.get('/api/sessions/'+sid).status_code==200
        assert c.post('/api/memory/ask',json={'question':'mock sample'}).json()['sources']==[]


def test_exclude_current_spoken_query(tmp_path):
    with TestClient(create_app(settings(tmp_path/'mem.db'),FakeSpeech)) as c:
        sid=record(c)
        r=c.post('/api/memory/ask',json={'question':'hosting','exclude_session_id':sid}).json()
        assert not r['sources']


def test_invalid_upload_and_origin(tmp_path):
    with TestClient(create_app(settings(tmp_path/'mem.db'))) as c:
        assert c.post('/api/documents',files={'file':('bad.pdf',b'not pdf','application/pdf')}).status_code==400
        assert c.post('/api/documents',files={'file':('bad.txt',b'test','text/plain')}).status_code==400
        assert c.post('/api/memory/ask',json={'question':'   '}).status_code==400
        assert c.get('/api/documents',headers={'Origin':'https://evil.example'}).status_code==403


def test_hybrid_vector_search_with_fake_embedder():
    class Vector(tuple):
        def __matmul__(self,other): return sum(a*b for a,b in zip(self,other))
    class Fake:
        def passage_embed(self,texts):
            return iter([Vector((1.,0.)) if 'Railway' in t else Vector((0.,1.)) for t in texts])
        def query_embed(self,query): return iter([Vector((1.,0.))])
    r=Retriever(semantic=True);r.model=Fake()
    chunks=[{'id':'a','title':'Project','text':'Railway is selected.'},{'id':'b','title':'Recipes','text':'Boil some water.'}]
    matches,method=r.search('deployment vendor',chunks)
    assert method=='hybrid-bge' and matches[0]['id']=='a'
    assert len(r.cache)==2
    r.clear();assert not r.cache


def test_memory_query_schema_and_conservative_dedup():
    segs=[{'id':'s','text':'Aman will complete database integration by Wednesday.'},{'id':'q','text':'What did we decide yesterday?'}]
    e=[{'segment_id':'s','quote':segs[0]['text']}]; q=[{'segment_id':'q','quote':segs[1]['text']}]
    item={'description':'Aman will complete database integration by Wednesday','evidence':e}
    raw={'title':'Planning','context':'Project','summary':item,'sections':[{'title':'Updates','items':[item,{'description':'Aman will test database integration','evidence':e}]}],'action_items':[{'description':'Complete database integration','assignee':'Aman','deadline':'Wednesday','evidence':e}],'memory_queries':[{'description':'What did we decide yesterday?','evidence':q}]}
    out=reconcile(validate_report(raw,segs))
    assert len(out['sections'][0]['items'])==1
    assert 'test' in out['sections'][0]['items'][0]['description']
    assert out['memory_queries'][0]['evidence']==q


def test_completed_report_restored(tmp_path):
    class Engine:
        async def analyze(self, segments):
            return {'title':'Hosting decision','summary':{'description':'Railway selected','evidence':[{'segment_id':segments[0]['id'],'quote':segments[0]['text']}]}}
    path=tmp_path/'reports.db'
    with TestClient(create_app(settings(path),FakeSpeech,Engine())) as c:
        sid=record(c)
        with c.websocket_connect('/ws/dashboard/'+sid) as dash:
            for _ in range(8):
                e=dash.receive_json()
                if e['session']['analysis_status']=='ready':
                    # Ready snapshots can be seen while the database thread is finishing.
                    import time
                    for _ in range(100):
                        stored=Store(str(path)).all('session')
                        if stored and stored[0]['session']['analysis_status']=='ready': break
                        time.sleep(.01)
                    assert stored[0]['session']['analysis_status']=='ready'
                    break
            assert e['report']['title']=='Hosting decision'
    with TestClient(create_app(settings(path),FakeSpeech)) as c:
        snap=c.get('/api/sessions/'+sid).json()
        assert snap['session']['analysis_status']=='ready'
        assert snap['report']['summary']['description']=='Railway selected'
