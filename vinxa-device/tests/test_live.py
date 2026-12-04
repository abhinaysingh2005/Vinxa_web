import asyncio
from types import SimpleNamespace
from backend.app.live import commands, control_action, LiveAssistant, Route, route
from backend.app.sessions import Session
from backend.app import live
from fastapi.testclient import TestClient
from backend.app.main import create_app


def seg(text,i=1,speaker=0,start=0,end=1000):
    return {'text':text,'id':str(i),'speaker':speaker,'start_ms':start,'end_ms':end}


def test_wake_commands_and_speaker_boundary():
    assert not commands([seg('What did we decide?')])
    assert not commands([seg('I said hey Vinxa earlier')])
    batch=[seg('Hey, Vinxa,',1),seg('what did we decide?',2,start=1100,end=1800),seg('I think Railway.',3,speaker=1,start=1900,end=2200)]
    assert commands(batch)[0]['text'].strip()=='what did we decide?'
    assert commands(batch)[0]['ids']==['1','2']
    assert commands([seg('Hey',1),seg('assistant, summarize this',2,start=1000,end=2000)])[0]['ids']==['1','2']
    assert control_action('Could you stop recording please?')=='stop'
    assert control_action('Should we stop recording later?') is None
    assert control_action('mute yourself')=='mute'


def test_voice_routes_automatic_memory_and_preserves_citations(monkeypatch):
    async def scenario():
        session=Session('device','deepgram'); sent=[]; calls=[]; played=[]
        async def sender(event): sent.append(event)
        async def memory(q,sid):
            calls.append((q,sid));return {'answer':'Railway was selected.','citations':[{'source_id':'chunk','quote':'We selected Railway.'}],'sources':[{'id':'chunk','title':'Earlier meeting','kind':'session','start_ms':2000}]}
        async def tts(settings,text): played.append(text);return 'AAA='
        async def fake_route(engine,question,segments,turns): return Route(route='memory',question='What hosting provider was selected?',answer='')
        monkeypatch.setattr(live,'route',fake_route)
        assistant=LiveAssistant(session,None,SimpleNamespace(),sender,memory,tts)
        await assistant.respond(commands([seg('Hey Vinxa what did we choose?')])[0])
        assert calls==[('What hosting provider was selected?',session.id)]
        assert sent[0]['audio']=='AAA=' and sent[0]['turn']['sources'][0]['quote']=='We selected Railway.'
        assert session.snapshot()['voice_turns'][0]['answer']=='Railway was selected.'
        await assistant.respond(commands([seg('Hey Vinxa mute yourself',2)])[0]); assert sent[-1]['audio'] is None
        await assistant.respond(commands([seg('Hey Vinxa unmute yourself',3)])[0]); assert sent[-1]['audio']=='AAA='
        await assistant.respond(commands([seg('Hey Vinxa end the meeting',4)])[0]); assert sent[-1]['stop'] and assistant.stopping
    asyncio.run(scenario())


def test_live_tts_failure_does_not_drop_reply():
    async def scenario():
        sent=[];session=Session('device','deepgram')
        async def sender(e):sent.append(e)
        async def tts(*args):raise RuntimeError('unavailable')
        assistant=LiveAssistant(session,None,SimpleNamespace(),sender,None,tts)
        await assistant.respond(commands([seg('Hey assistant stop recording')])[0])
        assert sent[0]['stop'] and sent[0]['audio'] is None
    asyncio.run(scenario())


def test_speaker_labels_in_session():
    async def scenario():
        s=Session('d','deepgram');s.begin_span(0);s.add_audio(bytes(640))
        await s.transcript('Hello',True,0,.02,.9,0)
        await s.transcript('Hello',True,0,.02,.9,1)
        assert [x['speaker'] for x in s.segments]==[0,1]
    asyncio.run(scenario())


def test_voice_gateway_stop_and_persistence(tmp_path):
    class Provider:
        def __init__(self,settings,emit):self.emit=emit
        async def open(self):pass
        async def send_audio(self,data):pass
        async def end_utterance(self):await self.emit('Hey assistant, stop recording.',True,0,.02,.9,0)
        async def finish(self):pass
        async def abort(self):pass
    settings=SimpleNamespace(provider='deepgram',device_token='test',db_path=str(tmp_path/'voice.db'),tts_enabled=False,live_insights=False)
    headers={'Authorization':'Bearer test'}
    with TestClient(create_app(settings,Provider)) as c:
        with c.websocket_connect('/ws/device/test',headers=headers) as ws:
            ws.receive_json();ws.send_json({'type':'session.arm','voice':True});sid=ws.receive_json()['session_id']
            ws.send_json({'type':'speech.started','start_ms':0});ws.send_bytes(bytes(640));ws.send_json({'type':'speech.ended'})
            e=ws.receive_json();assert e['type']=='voice.reply' and e['stop']
            ws.send_json({'type':'session.stop'});assert ws.receive_json()['type']=='session.complete'
    with TestClient(create_app(settings,Provider)) as c:
        snap=c.get('/api/sessions/'+sid).json()
        assert snap['voice_turns'][0]['action']=='stop' and snap['segments'][0]['speaker']==0


def test_local_wake_exact_match(monkeypatch,tmp_path):
    import sys,json
    from device.core.voice import LocalWake
    class Recognizer:
        def __init__(self,*args):self.text='';self.resets=0
        def AcceptWaveform(self,frame):return True
        def Result(self):return json.dumps({'text':self.text})
        def Reset(self):self.resets+=1
    monkeypatch.setitem(sys.modules,'vosk',SimpleNamespace(Model=lambda p:None,KaldiRecognizer=Recognizer,SetLogLevel=lambda n:None))
    wake=LocalWake(tmp_path)
    wake.recognizer.text='I said hey assistant earlier';assert not wake.feed(bytes(640))
    wake.recognizer.text='hey assistant';assert wake.feed(bytes(640)) and wake.recognizer.resets==1
    wake.recognizer.text='hey assistant start the meeting';assert wake.feed(bytes(640))


def test_tts_raw_pcm_contract(monkeypatch):
    import httpx,base64
    real_client=httpx.AsyncClient
    def provider(req):
        assert req.url.path=='/v1/speak' and req.url.params['container']=='none'
        assert req.headers['authorization']=='Token fake'
        return httpx.Response(200,headers={'Content-Type':'audio/l16'},content=b'\0\0'*20)
    monkeypatch.setattr(live.httpx,'AsyncClient',lambda **kw:real_client(transport=httpx.MockTransport(provider),**kw))
    encoded=asyncio.run(live.synthesize(SimpleNamespace(deepgram_key='fake'),'Hello'))
    assert base64.b64decode(encoded)==b'\0\0'*20
