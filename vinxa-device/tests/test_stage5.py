import asyncio
import json
import struct
from types import SimpleNamespace
import httpx
import pytest
from backend.app.intelligence.engine import GroqEngine
from backend.app.intelligence import recovery
from backend.app.live import LiveAssistant, Route, commands
from backend.app import live
from backend.app.sessions import Session
from device.core.vad import SpeechGate


def run(coro): return asyncio.run(coro)


def response(value):
    return httpx.Response(200,json={'choices':[{'message':{'content':json.dumps(value)}}]})


def test_report_recovery_invalid_schema_then_valid():
    calls=[]
    segments=[{'id':'s','text':'We chose PostgreSQL.'}]
    report={'title':'Decision','context':'Project','summary':{'description':'PostgreSQL chosen','evidence':[{'segment_id':'s','quote':'We chose PostgreSQL.'}]}}
    def handler(req):
        calls.append(json.loads(req.content))
        if len(calls)==1: return response({'corrections':[]})
        if len(calls)==2: return response(dict(report,context='x'*201))
        return response(report)
    out=run(GroqEngine('fake','fake',httpx.MockTransport(handler)).analyze(segments))
    assert out['title']=='Decision' and len(calls)==3
    assert 'string_too_long' in calls[2]['messages'][0]['content']


def test_evidence_recovery_never_accepts_fabrication():
    calls=[]
    def handler(req):
        calls.append(req)
        if len(calls)==1:return response({'corrections':[]})
        return response({'title':'Decision','context':'Project','summary':{'description':'Made up','evidence':[{'segment_id':'s','quote':'fake'}]}})
    with pytest.raises(ValueError):run(GroqEngine('fake','fake',httpx.MockTransport(handler)).analyze([{'id':'s','text':'Real statement'}]))
    assert len(calls)==3


def test_http_retry_and_nonretryable(monkeypatch):
    async def no_sleep(_):pass
    monkeypatch.setattr(recovery.asyncio,'sleep',no_sleep)
    async def scenario():
        codes=iter([429,503,200]);calls=[]
        def handler(req):
            code=next(codes);calls.append(code);return httpx.Response(code,headers={'Retry-After':'0'})
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            r=await recovery.post_with_retry(c,'https://example.test');assert r.status_code==200
        assert calls==[429,503,200]
        calls.clear()
        def permanent(req):calls.append(401);return httpx.Response(401)
        async with httpx.AsyncClient(transport=httpx.MockTransport(permanent)) as c:
            with pytest.raises(httpx.HTTPStatusError):await recovery.post_with_retry(c,'https://example.test')
        assert calls==[401]
    run(scenario())


def test_long_retry_after_is_not_ignored():
    assert recovery.retry_delay(httpx.Response(429,headers={'Retry-After':'60'}),0) is None


def test_noise_floor_and_start_gate(monkeypatch):
    import webrtcvad
    monkeypatch.setattr(webrtcvad,'Vad',lambda mode:SimpleNamespace(is_speech=lambda f,s:True))
    monkeypatch.setenv('VINXA_VAD_MIN_RMS','100');monkeypatch.setenv('VINXA_VAD_START_FRAMES','8')
    quiet=struct.pack('<320h',*([20]*320));loud=struct.pack('<320h',*([400]*320))
    gate=SpeechGate()
    assert all(gate.feed(quiet)==[] for _ in range(25))
    assert all(gate.feed(loud)==[] for _ in range(7))
    assert gate.feed(loud)[0].type=='speech.started'


def test_combined_route_uses_current_and_memory_flag(monkeypatch):
    async def scenario():
        s=Session('d','deepgram');calls=[];sent=[]
        async def fake_route(*args):return Route(route='combined',question='Compare hosting decisions',answer='')
        monkeypatch.setattr(live,'route',fake_route)
        async def memory(q,sid,combined):
            calls.append((q,sid,combined));return {'answer':'Current and prior proposals differ.','sources':[],'citations':[]}
        async def sender(event):sent.append(event)
        async def tts(*args):return None
        a=LiveAssistant(s,None,SimpleNamespace(),sender,memory,tts)
        await a.respond({'text':'compare our current and old plans','ids':['s']})
        assert calls==[('Compare hosting decisions',s.id,True)]
        assert sent[0]['turn']['basis']=='combined_evidence'
    run(scenario())


def test_proactive_voice_controls_and_mute():
    async def scenario():
        s=Session('d','deepgram');s.set_status('armed');sent=[]
        async def sender(e):sent.append(e)
        async def tts(*args):return 'AAA='
        a=LiveAssistant(s,None,SimpleNamespace(),sender,None,tts)
        assert not a.proactive
        await a.respond({'text':'enable proactive suggestions','ids':['1']});assert a.proactive
        item={'observation':'Review the timeline.','question':'Is there a deadline?','segment_ids':['1']}
        await a.speak_insight(item);assert sent[-1]['turn']['basis']=='tentative_live_insight'
        await a.respond({'text':'mute yourself','ids':['2']});n=len(sent)
        await a.speak_insight(item);assert len(sent)==n
        await a.respond({'text':'only speak when asked','ids':['3']});assert not a.proactive
    run(scenario())
