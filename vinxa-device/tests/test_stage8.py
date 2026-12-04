import asyncio
import socket
import threading
import time
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from backend.app.main import create_app
from backend.app.final_audio import validate_spans,parse_final
from backend.app.sessions import Session
from backend.app.transcription import MockTranscriber
from device.core.audio_spool import AudioSpool
from device.core.reliable import ReliableClient
from device.core.vad import GateEvent

HEADERS={'Authorization':'Bearer test-token'}

def settings(path):
    return SimpleNamespace(provider='deepgram',device_token='test-token',db_path=str(path),live_insights=False)

async def fake_final(settings,file,size,spans):
    assert file.read()==b'\x01'*size
    return [{'id':'final-1','text':'Nisha will finish database backups by Friday.','start_ms':spans[0]['session_start'],'end_ms':spans[-1]['session_start']+spans[-1]['duration'],'speaker':0,'confidence':.95}] if size else []

def arm(c):
    with c.websocket_connect('/ws/device/test',headers=HEADERS) as ws:
        assert ws.receive_json()['type']=='device.connected'
        ws.send_json({'type':'session.arm','reliable_audio':True})
        return ws.receive_json()['session_id']

def upload(c,sid,size=640,commit=True,device='test'):
    with c.websocket_connect('/ws/device/'+device,headers=HEADERS) as ws:
        ws.receive_json();ws.send_json({'type':'session.final_audio','session_id':sid,'size':size,'spans':[{'byte_start':0,'session_start':400}] if size else []})
        r=ws.receive_json()
        if r['type']!='audio.accepted': return r
        if not r.get('already_complete'):
            if size: ws.send_bytes(b'\x01'*size)
            if not commit: return r
            ws.send_json({'type':'audio.commit'})
        return ws.receive_json()

def test_disk_spool_survives_reopen(tmp_path):
    sid=str(uuid4());spool=AudioSpool(tmp_path,sid,True)
    spool.append(GateEvent('speech.started',400));spool.append(GateEvent('audio',audio=b'\x01'*640));spool.append(GateEvent('speech.ended'))
    spool.append(GateEvent('speech.started',3000));spool.append(GateEvent('audio',audio=b'\x02'*640));spool.mark_incomplete();spool.close()
    reopened=AudioSpool(tmp_path,sid)
    assert reopened.audio.read_bytes()==b'\x01'*640+b'\x02'*640
    assert reopened.metadata()=={'session_id':sid,'size':1280,'incomplete':True,'spans':[{'session_start':400,'byte_start':0},{'session_start':3000,'byte_start':640}]}
    assert validate_spans(1280,reopened.metadata()['spans'])==[dict(stream_start=0,session_start=400,duration=20),dict(stream_start=20,session_start=3000,duration=20)]

@pytest.mark.parametrize('size,spans',[(641,[]),(640,[]),(640,[{'byte_start':640,'session_start':0}]),(1280,[{'byte_start':0,'session_start':100},{'byte_start':640,'session_start':110}]),(115200640,[])])
def test_reject_invalid_spans(size,spans):
    with pytest.raises(ValueError): validate_spans(size,spans)

def test_final_mapping_and_diarization():
    s=Session('x','deepgram');s.audio_ms=80;s.spans=validate_spans(2560,[{'byte_start':0,'session_start':400},{'byte_start':1280,'session_start':3000}])
    words=[{'word':'hello','start':0,'end':.02,'speaker':0},{'word':'again','start':.04,'end':.06,'speaker':0},{'word':'yes','start':.06,'end':.08,'speaker':1}]
    result=asyncio.run(parse_final({'results':{'channels':[{'alternatives':[{'transcript':'hello again yes','words':words}]}]}},s))
    assert [(x['text'],x['start_ms'],x['end_ms'],x['speaker']) for x in result]==[('hello',400,420,0),('again',3000,3020,0),('yes',3020,3040,1)]

def test_final_report_uses_final_asr_and_idempotent_retry(tmp_path):
    calls=[]
    class Engine:
        async def analyze(self,segments):
            calls.append(segments);return {'title':'Final report'}
    with TestClient(create_app(settings(tmp_path/'db'),provider_factory=MockTranscriber,intelligence_engine=Engine(),final_transcriber=fake_final)) as c:
        with c.websocket_connect('/ws/device/test',headers=HEADERS) as ws:
            ws.receive_json();ws.send_json({'type':'session.arm','reliable_audio':True});sid=ws.receive_json()['session_id']
            ws.send_json({'type':'speech.started','start_ms':400});ws.send_bytes(b'\x01'*640);ws.send_json({'type':'speech.ended'})
            # Dashboard sync establishes that live processing has completed.
            for _ in range(100):
                if c.get('/api/sessions/'+sid).json()['segments']:break
                time.sleep(.01)
        assert c.get('/api/sessions/'+sid).json()['session']['status']=='awaiting_audio'
        assert upload(c,sid)['type']=='session.complete'
        for _ in range(100):
            snap=c.get('/api/sessions/'+sid).json()
            if snap['session']['analysis_status']=='ready': break
            time.sleep(.01)
        assert snap['segments'][0]['id']=='final-1' and snap['live_segments'][0]['text'].startswith('[MOCK]')
        assert snap['session']['final_audio_done'] is True
        assert calls[0][0]['text'].startswith('Nisha')
        assert upload(c,sid)['type']=='session.complete'
        assert len(calls)==1 and len(c.get('/api/sessions').json())==1

def test_restart_and_interrupted_upload(tmp_path):
    path=tmp_path/'db'
    with TestClient(create_app(settings(path),final_transcriber=fake_final)) as c: sid=arm(c)
    with TestClient(create_app(settings(path),final_transcriber=fake_final)) as c:
        assert c.get('/api/sessions/'+sid).json()['session']['status']=='awaiting_audio'
        assert upload(c,sid,commit=False)['type']=='audio.accepted'
        assert c.get('/api/sessions/'+sid).json()['session']['status']=='awaiting_audio'
        assert upload(c,sid)['type']=='session.complete'
    with TestClient(create_app(settings(path),final_transcriber=fake_final)) as c:
        assert upload(c,sid)['type']=='session.complete'
        assert c.get('/api/sessions/'+sid).json()['session']['final_audio_done']

def test_final_asr_failure_retains_session_for_recovery(tmp_path):
    attempts=[]
    async def final(*args):
        attempts.append(1)
        if len(attempts)==1: raise RuntimeError('provider unavailable')
        return await fake_final(*args)
    with TestClient(create_app(settings(tmp_path/'db'),final_transcriber=final)) as c:
        sid=arm(c)
        assert upload(c,sid)['type']=='error'
        snap=c.get('/api/sessions/'+sid).json()
        assert snap['session']['status']=='awaiting_audio' and snap['session']['final_audio_error']
        assert upload(c,sid)['type']=='session.complete'
        assert c.get('/api/sessions/'+sid).json()['session']['final_audio_error'] is None

def test_recovery_requires_same_device_and_existing_session(tmp_path):
    with TestClient(create_app(settings(tmp_path/'db'),final_transcriber=fake_final)) as c:
        sid=arm(c)
        assert upload(c,sid,device='other')['type']=='error'
        assert c.delete('/api/sessions/'+sid).status_code==200
        assert upload(c,sid)['type']=='error'

def test_real_websocket_client_reconnect_and_final_upload(tmp_path,monkeypatch):
    import uvicorn
    monkeypatch.setenv('VINXA_AUDIO_SPOOL',str(tmp_path/'spool'))
    final_sizes=[]
    async def final(settings,file,size,spans):
        final_sizes.append(size)
        return await fake_final(settings,file,size,spans)
    app=create_app(settings(tmp_path/'db'),provider_factory=MockTranscriber,final_transcriber=final)
    sock=socket.socket();sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    server=uvicorn.Server(uvicorn.Config(app,log_level='error',lifespan='on',ws='websockets'))
    thread=threading.Thread(target=server.run,kwargs={'sockets':[sock]},daemon=True);thread.start()
    try:
        for _ in range(200):
            if server.started: break
            time.sleep(.01)
        assert server.started
        async def scenario():
            async with ReliableClient(f'ws://127.0.0.1:{port}','test','test-token') as client:
                sid=await client.arm()
                async def speech(start):
                    await client.send_event(GateEvent('speech.started',start));await client.send_event(GateEvent('audio',audio=b'\x01'*640));await client.send_event(GateEvent('speech.ended'))
                await speech(400);await asyncio.sleep(.15)
                original_connect=client._connect;available=False
                async def controlled_connect():
                    if not available: raise OSError('simulated outage')
                    await original_connect()
                client._connect=controlled_connect
                await client.ws.close()
                async with asyncio.timeout(4):
                    while client.online: await asyncio.sleep(.03)
                await speech(3000)
                assert client.spool.size==1280
                available=True
                async with asyncio.timeout(8):
                    while not client.online: await asyncio.sleep(.03)
                await speech(6000);await asyncio.sleep(.15)
                result=await client.stop()
                assert result['session_id']==sid
                assert not (tmp_path/'spool'/sid).exists()
        asyncio.run(scenario())
        assert final_sizes==[1920]
    finally:
        server.should_exit=True;thread.join(5);sock.close()

def test_prerecorded_request_streams_valid_wav(monkeypatch):
    import io
    import wave
    import httpx
    from backend.app import final_audio
    original=httpx.AsyncClient
    async def handle(request):
        assert request.headers['authorization']=='Token test-key'
        assert request.headers['content-type']=='audio/wav'
        assert request.url.params['diarize_model']=='latest'
        assert request.url.params['model']=='nova-3'
        raw=await request.aread()
        assert len(raw)==684 and request.headers['content-length']=='684'
        with wave.open(io.BytesIO(raw),'rb') as wav:
            assert (wav.getframerate(),wav.getnchannels(),wav.getsampwidth())==(16000,1,2)
            assert wav.readframes(320)==b'\x01'*640
        return httpx.Response(200,json={'results':{'channels':[{'alternatives':[{'transcript':'hello','words':[{'word':'hello','start':0,'end':.02,'speaker':0}]}]}]}})
    monkeypatch.setattr(final_audio.httpx,'AsyncClient',lambda **kwargs: original(transport=httpx.MockTransport(handle),**kwargs))
    conf=SimpleNamespace(provider='deepgram',model='nova-3',language='en',deepgram_key='test-key')
    out=asyncio.run(final_audio.prerecorded(conf,io.BytesIO(b'\x01'*640),640,validate_spans(640,[{'byte_start':0,'session_start':400}])))
    assert out[0]['text']=='hello' and out[0]['start_ms']==400


def test_client_retains_buffer_until_valid_ack(tmp_path,monkeypatch):
    from device.core.reliable import FinalAudioRejected
    monkeypatch.setenv('VINXA_AUDIO_SPOOL',str(tmp_path))
    async def scenario():
        client=ReliableClient('ws://localhost','test','token')
        sid=str(uuid4());client.spool=AudioSpool(tmp_path,sid,True)
        await client.send_event(GateEvent('speech.started',0))
        await client.send_event(GateEvent('audio',audio=b'\x01'*640))
        await client.send_event(GateEvent('speech.ended'))
        async def failed(spool):
            assert spool.audio.read_bytes()==b'\x01'*640
            raise FinalAudioRejected('provider failed')
        client.upload=failed
        with pytest.raises(RuntimeError,match='Recover with --recover-audio'):
            await client.stop()
        assert AudioSpool(tmp_path,sid).size==640
    asyncio.run(scenario())
