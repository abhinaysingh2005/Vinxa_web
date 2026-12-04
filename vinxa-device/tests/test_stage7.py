import asyncio
import time
from types import SimpleNamespace
import pytest
from fastapi.testclient import TestClient
from backend.app.main import create_app
from backend.app.memory.store import Store
from backend.app.memory.retrieval import Retriever
from backend.app.sessions import Session


def settings(path, **kw):
    return SimpleNamespace(provider='deepgram',device_token='test-token',db_path=str(path),**kw)


def test_vectors_persist_and_delete(tmp_path):
    path=tmp_path/'store.db'
    store=Store(str(path))
    store.put('document','d',{'id':'d'})
    key=store.vector_key('document:d:1:0','example')
    store.put_vectors([(key,'document','d',[1.0]+[0.0]*383)])
    new=Store(str(path))
    assert new.get_vectors([key])[key][0]==1
    assert new.delete('document','d')
    assert not new.get_vectors([key])
    new.put_vectors([(key,'document','d',[1.0]+[0.0]*383)])
    assert not new.get_vectors([key])


def test_persistent_retriever_reuses_embeddings(tmp_path):
    np=pytest.importorskip('numpy')
    class Model:
        calls=0
        def passage_embed(self, texts):
            self.calls+=1
            return [np.array([1.0]+[0.0]*383,dtype=np.float32) for _ in texts]
        def query_embed(self, query):
            return iter([np.array([1.0]+[0.0]*383,dtype=np.float32)])
    path=tmp_path/'store.db'
    store=Store(str(path));store.put('document','d',{'id':'d'})
    chunks=[{'id':'document:d:1:0','source_id':'d','kind':'document','text':'Nisha configured database backups','title':'test'}]
    first=Retriever(True,store);first.model=Model()
    assert first.search('database backups',chunks)[1]=='hybrid-bge'
    assert first.model.calls==1
    second=Retriever(True,Store(str(path)));second.model=Model()
    assert second.search('database backups',chunks)[1]=='hybrid-bge'
    assert second.model.calls==0


def test_interrupted_report_resumes(tmp_path):
    path=tmp_path/'store.db';store=Store(str(path))
    s=Session('test','deepgram');s.set_status('complete');s.analysis_status='processing'
    s.segments=[{'id':'s1','text':'Our project uses FastAPI.','start_ms':0,'end_ms':1000}]
    store.put('session',s.id,s.snapshot())
    class Engine:
        async def analyze(self,segments): return {'title':'Restored report'}
    with TestClient(create_app(settings(path),intelligence_engine=Engine())) as c:
        for _ in range(100):
            snap=c.get('/api/sessions/'+s.id).json()
            if snap['session']['analysis_status']=='ready': break
            time.sleep(.01)
        assert snap['report']['title']=='Restored report'
    assert Store(str(path)).all('session')[0]['session']['analysis_status']=='ready'


def test_admin_auth_and_device_independence(tmp_path):
    path=tmp_path/'store.db';store=Store(str(path))
    s=Session('test','deepgram');s.set_status('complete');s.analysis_status='ready';store.put('session',s.id,s.snapshot())
    with TestClient(create_app(settings(path,admin_password='strong-test-password'))) as c:
        assert c.get('/api/sessions').status_code==401
        assert c.get('/',follow_redirects=False).headers['location']=='/login'
        with pytest.raises(Exception):
            with c.websocket_connect('/ws/dashboard/'+s.id): pass
        assert c.post('/login',data={'password':'wrong'}).status_code==401
        assert c.post('/login',data={'password':'strong-test-password'},headers={'origin':'https://evil.example'}).status_code==403
        assert c.post('/login',data={'password':'strong-test-password'},follow_redirects=False).status_code==303
        assert c.get('/api/sessions').status_code==200
        with c.websocket_connect('/ws/dashboard/'+s.id) as ws:
            assert ws.receive_json()['type']=='session.snapshot'
        assert c.post('/api/logout').status_code==200
        assert c.get('/api/sessions').status_code==401
        with c.websocket_connect('/ws/device/device1',headers={'Authorization':'Bearer test-token'}) as ws:
            assert ws.receive_json()['type']=='device.connected'


def test_production_rejects_insecure_defaults(tmp_path):
    with pytest.raises(ValueError,match='Production requires'):
        create_app(settings(tmp_path/'store.db',production=True))


def test_checkpoint_saved_before_next_batch():
    from backend.app.intelligence.engine import GroqEngine
    import httpx,json
    async def scenario():
        checkpoints=[];calls=[]
        segments=[{'id':str(i),'text':f'Observation {i} '+('details '*100)} for i in range(3)]
        def handler(req):
            batch=json.loads(json.loads(req.content)['messages'][1]['content'])['transcript']
            calls.append(batch[0]['id'])
            if len(calls)>1: assert checkpoints
            return httpx.Response(200,json={'choices':[{'message':{'content':json.dumps({'title':'Meeting','context':'Discussion','summary':{'description':batch[0]['text'][:20],'evidence':[{'segment_id':batch[0]['id']}]}})}}]})
        engine=GroqEngine('fake','fake',httpx.MockTransport(handler),refinement_max_chars=0,batch_chars=1000)
        async def save(report): checkpoints.append(report)
        final=await engine.analyze(segments,on_checkpoint=save)
        assert len(checkpoints)==2 and checkpoints[0]['coverage']['completed']==1
        assert final['coverage']['complete']
        assert calls==['0','1','2']
    asyncio.run(scenario())
