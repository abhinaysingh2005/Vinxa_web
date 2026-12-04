import asyncio
import json
from types import SimpleNamespace
import httpx
import pytest
from fastapi.testclient import TestClient
from backend.app.intelligence.engine import validate_report, GroqEngine
from backend.app.main import create_app


def fixture(text, title, heading=None):
    segments=[{'id':'s1','text':text}]
    ev=[{'segment_id':'s1','quote':text}]
    finding={'description':text,'evidence':ev}
    raw={'title':title,'context':title,'summary':finding,'sections':[{'title':heading,'items':[finding]}] if heading else [],'action_items':[],'open_questions':[],'suggested_followups':[],'answers':[]}
    return segments,raw


@pytest.mark.parametrize('text,title,heading',[
    ('Pump P-204 has excessive vibration. Pressure not checked.','Pump inspection','Reported conditions'),
    ('Server S-12 is at 95 percent CPU utilization.','IT incident','Reported metrics'),
    ('The teacher explained photosynthesis.','Biology lecture','Key concepts'),
    ('We agreed to use PostgreSQL.','Planning meeting','Decisions'),
    ('The customer said the package arrived damaged.','Customer support','Customer complaint'),
    ('I had a nice walk this morning.','Casual conversation',None),
    ('The motor is noisy. Also, our launch is next Friday.','Mixed discussion','Different topics'),
])
def test_open_domain_schema(text,title,heading):
    segments,raw=fixture(text,title,heading)
    report=validate_report(raw,segments)
    assert report['title']==title
    assert 'checklist' not in report and 'equipment_id' not in report
    assert report['suggested_followups']==[]
    assert report['sections']==raw['sections']


def test_invalid_evidence():
    segments,raw=fixture('Pump vibrates','Inspection')
    raw['summary']['evidence'][0]['quote']='invented quote'
    with pytest.raises(ValueError):validate_report(raw,segments)


def test_suggestions_and_answers_separate():
    segments,raw=fixture('Vinxa, what is a database?','Database question')
    ev=raw['summary']['evidence']
    raw['answers']=[{'question':'What is a database?','answer':'An organized collection of data.','basis':'general_knowledge_unverified','evidence':ev}]
    raw['suggested_followups']=[{'description':'Ask about database types if useful.','evidence':ev}]
    report=validate_report(raw,segments)
    assert report['answers'][0]['basis']=='general_knowledge_unverified'
    assert report['action_items']==[]
    assert len(report['suggested_followups'])==1


def test_reject_unlabeled_answer():
    segments,raw=fixture('What is a database?','Database question')
    raw['answers']=[{'question':'What is a database?','answer':'Data store.','basis':'verified_web','evidence':raw['summary']['evidence']}]
    with pytest.raises(ValueError):validate_report(raw,segments)


def test_no_injected_template_fields():
    segments,raw=fixture('A pump is noisy','Inspection')
    raw['checklist']=[]
    with pytest.raises(ValueError):validate_report(raw,segments)


def test_groq_request():
    segments,raw=fixture('Solar panel A7 is dusty.','Solar inspection','Observations')
    def handler(request):
        assert request.headers['Authorization']=='Bearer test'
        payload=json.loads(request.content);assert payload['model']=='test-model'
        data=json.loads(payload['messages'][1]['content'])['transcript']
        if 'conservative speech recognition corrections' in payload['messages'][0]['content']:
            assert data==segments
            return httpx.Response(200,json={'choices':[{'message':{'content':json.dumps({'corrections':[]})}}]})
        assert data==[dict(s,proposed_text=s['text']) for s in segments]
        assert 'No equipment checklists' in payload['messages'][0]['content']
        return httpx.Response(200,json={'choices':[{'message':{'content':json.dumps(raw)}}]})
    engine=GroqEngine('test','test-model',httpx.MockTransport(handler))
    assert asyncio.run(engine.analyze(segments))['title']=='Solar inspection'


class FixtureSpeech:
    def __init__(self, settings, emit):self.emit=emit
    async def open(self):pass
    async def send_audio(self,data):pass
    async def end_utterance(self):await self.emit('PostgreSQL selected.',True,0,.02,None)
    async def finish(self):pass
    async def abort(self):pass


class FixtureEngine:
    async def analyze(self,segments):
        ev=[{'segment_id':segments[0]['id'],'quote':'PostgreSQL selected.'}]
        finding={'description':'PostgreSQL selected','evidence':ev}
        return validate_report({'title':'Database decision','context':'Planning','summary':finding,'sections':[{'title':'Decisions','items':[finding]}]},segments)


@pytest.mark.parametrize('arm',[{'type':'session.arm'},{'type':'session.arm','mode':'field','template':'unknown-equipment'}])
def test_completed_session_analysis(arm):
    app=create_app(SimpleNamespace(provider='deepgram',device_token='test'),FixtureSpeech,FixtureEngine())
    with TestClient(app) as client:
        with client.websocket_connect('/ws/device/test',headers={'Authorization':'Bearer test'}) as device:
            device.receive_json();device.send_json(arm);sid=device.receive_json()['session_id']
            with client.websocket_connect('/ws/dashboard/'+sid) as dash:
                snap=dash.receive_json();assert snap['session']['mode']=='auto'
                device.send_json({'type':'speech.started','start_ms':0});device.send_bytes(bytes(640));device.send_json({'type':'speech.ended'});device.send_json({'type':'session.stop'});assert device.receive_json()['type']=='session.complete'
                for _ in range(10):
                    event=dash.receive_json()
                    if event['type']=='analysis.updated' and event['session']['analysis_status']=='ready':break
                assert event['report']['sections'][0]['title']=='Decisions'
            assert client.get('/api/sessions/'+sid).json()['session']['analysis_status']=='ready'


def test_mock_skips_analysis():
    app=create_app(SimpleNamespace(provider='mock',device_token='test'),intelligence_engine=FixtureEngine())
    with TestClient(app) as client:
        with client.websocket_connect('/ws/device/test',headers={'Authorization':'Bearer test'}) as device:
            device.receive_json();device.send_json({'type':'session.arm'});sid=device.receive_json()['session_id']
            device.send_json({'type':'speech.started','start_ms':0});device.send_bytes(bytes(640));device.send_json({'type':'speech.ended'});device.send_json({'type':'session.stop'});assert device.receive_json()['type']=='session.complete'
        snap=client.get('/api/sessions/'+sid).json()
        assert snap['session']['analysis_status']=='skipped' and snap['report'] is None
