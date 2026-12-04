"""Regression: voice recall must not bypass the working stored-memory pipeline."""
import asyncio
from types import SimpleNamespace

from fastapi.testclient import TestClient
from backend.app import live
from backend.app.live import LiveAssistant, Route, evidence_route
from backend.app.main import create_app
from backend.app.memory.store import Store
from backend.app.sessions import Session


def test_unscoped_recall_overrides_incorrect_current_route():
    plan = Route(route='current', question='Who was assigned to configure database backups for project Meridian?', answer='The current transcript does not mention a specific person.')
    assert evidence_route(plan, plan.question) == 'combined'
    # Even a confident answer from the current-only router is not enough for
    # an unscoped question about an earlier commitment.
    assert evidence_route(plan.model_copy(update={'answer':'Aman was assigned.'}), plan.question) == 'combined'


def test_explicit_current_scope_and_normal_evaluation_stay_current():
    plan = Route(route='current', question='Who was assigned in this meeting?', answer='No assignee was mentioned in this meeting.')
    assert evidence_route(plan, plan.question) == 'current'
    evaluation = Route(route='current', question='What do you think about this approach?', answer='Consider testing it with a small group first.')
    assert evidence_route(evaluation, evaluation.question) == 'current'
    general = Route(route='general', question='Who invented Python?', answer='Guido van Rossum.')
    assert evidence_route(general, general.question) == 'general'


def test_explicit_history_overrides_wrong_general_route():
    plan=Route(route='general', question='Which hosting provider did we previously select?', answer='I do not know.')
    assert evidence_route(plan, plan.question)=='memory'


def test_voice_recall_via_real_gateway_uses_same_memory_sources(tmp_path, monkeypatch):
    question='Who was assigned to configure database backups for project Meridian?'
    quote='Nisha will configure automated database backups by Friday.'
    source=Session('old-device','deepgram',id='meridian',status='complete',analysis_status='complete')
    source.segments=[{'id':'a','text':'We are discussing project Meridian.','start_ms':0,'end_ms':1000}, {'id':'b','text':quote,'start_ms':1000,'end_ms':2000}]
    path=tmp_path/'memory.db'
    Store(str(path)).put('session',source.id,source.snapshot())
    class Engine:
        transport=None
        async def _request(self,client,system,schema,data):
            if 'route' in schema['properties']:
                # Reproduce the actual observed wrong model routing.
                return {'route':'current','question':question,'answer':'I cannot identify who was assigned from the current transcript.'}
            assert 'sources' in data
            candidate=next(s for s in data['sources'] if quote in s['text'])
            assert all(s['title']!='Current conversation' for s in data['sources'])
            return {'answer':'Nisha, by Friday.','status':'supported','citations':[{'source_id':candidate['id'],'quote':quote}]}
    class Provider:
        def __init__(self,settings,emit):self.emit=emit
        async def open(self):pass
        async def send_audio(self,data):pass
        async def end_utterance(self):await self.emit('Hey assistant, '+question,True,0,.02,.9,0)
        async def finish(self):pass
        async def abort(self):pass
    settings=SimpleNamespace(provider='deepgram',device_token='test',db_path=str(path),tts_enabled=False,live_insights=False)
    with TestClient(create_app(settings,Provider,intelligence_engine=Engine())) as c:
        manual=c.post('/api/memory/ask',json={'question':question}).json()
        assert manual['answer']=='Nisha, by Friday.'
        with c.websocket_connect('/ws/device/test',headers={'Authorization':'Bearer test'}) as ws:
            ws.receive_json();ws.send_json({'type':'session.arm','voice':True});ws.receive_json()
            ws.send_json({'type':'speech.started','start_ms':0});ws.send_bytes(bytes(640));ws.send_json({'type':'speech.ended'})
            reply=ws.receive_json()
            assert reply['type']=='voice.reply'
            assert reply['turn']['answer']==manual['answer']
            assert reply['turn']['basis']=='combined_evidence'
            assert reply['turn']['sources'][0]['quote']==quote


def test_current_route_fallback_keeps_rewritten_followup_and_original(monkeypatch):
    async def scenario():
        session=Session('device','deepgram');sent=[];calls=[]
        async def route(*args):return Route(route='current',question='What is Nisha’s deadline for database backups?',answer='I need a little more context.')
        monkeypatch.setattr(live,'route',route)
        async def memory(query,sid,combined=False):
            calls.append((query,sid,combined));return {'answer':'Friday.','sources':[],'citations':[]}
        async def sender(event):sent.append(event)
        async def tts(*args):return None
        assistant=LiveAssistant(session,None,SimpleNamespace(),sender,memory,tts)
        await assistant.respond({'text':'When is her deadline?','ids':['s']})
        assert calls[0][2] and 'When is her deadline?' in calls[0][0] and 'Nisha' in calls[0][0]
        assert sent[0]['turn']['answer']=='Friday.'
    asyncio.run(scenario())
