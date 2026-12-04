import asyncio
import json
from types import SimpleNamespace
import httpx
import pytest
from fastapi.testclient import TestClient
from backend.app.intelligence.budget import Budget, BudgetUnavailable, duration, estimate, request_purpose
from backend.app.intelligence.engine import GroqEngine, PartialReportError, AdaptiveReport, compact_schema
from backend.app.intelligence.context import select_context
from backend.app.memory.answers import answer_question
from backend.app.main import create_app


def run(coro): return asyncio.run(coro)

def response(value,usage=None,headers=None):
    return httpx.Response(200,json={'choices':[{'message':{'content':json.dumps(value)}}], 'usage':usage or {}},headers=headers)

def report_for(seg):
    return {'title':'Topic','context':'Reported discussion','summary':{'description':seg['text'][:20],'evidence':[{'segment_id':seg['id'],'quote':seg['text'][:20]}]}}


def test_rate_limit_cooldown_and_usage_without_hammering():
    async def scenario():
        now=[10.];b=Budget(clock=lambda:now[0]);calls=[]
        def handler(req):
            calls.append(req);return httpx.Response(429,headers={'Retry-After':'120','x-ratelimit-remaining-requests':'24','x-ratelimit-remaining-tokens':'2'})
        e=GroqEngine('fake','primary',httpx.MockTransport(handler),budget=b,fast_model='fast',fallback_model='other')
        async with httpx.AsyncClient(transport=e.transport) as c:
            with pytest.raises(httpx.HTTPStatusError):await e._request(c,'system',{}, {})
            async with request_purpose('background'):
                with pytest.raises(BudgetUnavailable):await e._request(c,'system',{}, {})
        assert len(calls)==1 and b.snapshot()['cooldown_seconds']==120
        assert b.snapshot()['models']['primary']['remaining_requests']==24
        now[0]+=121;assert b.snapshot()['cooldown_seconds']==0
    run(scenario())


def test_provider_reported_usage_and_reserve():
    async def scenario():
        b=Budget(tpm=4000,reserve=2000)
        b.observe('m',response({}, {'prompt_tokens':600,'completion_tokens':200,'total_tokens':800}, {'x-ratelimit-remaining-tokens':'3000'}),1000)
        assert b.spent('m')==800
        with pytest.raises(BudgetUnavailable):
            async with b.slot('m',1500,'background'): pass
        async with b.slot('m',1500,'voice'): pass
        stats=b.snapshot()['models']['m'];assert stats['reported_total_tokens']==800 and stats['deferred']==1
    run(scenario())


def test_priority_and_cancellation_release():
    async def scenario():
        b=Budget();order=[]
        async def do(kind):
            async with b.slot('m',100,kind): order.append(kind)
        async with b.slot('m',100,'final'):
            low=asyncio.create_task(do('final'));await asyncio.sleep(0)
            high=asyncio.create_task(do('voice'));await asyncio.sleep(0)
            cancelled=asyncio.create_task(do('final'));await asyncio.sleep(0);cancelled.cancel()
            with pytest.raises(asyncio.CancelledError): await cancelled
        await asyncio.gather(low,high)
        assert order==['voice','final'] and not b.active and not b.waiters
    run(scenario())


def test_bounded_context_keeps_earlier_relevant_speech_and_latest():
    segs=[{'id':str(i),'text':('Rare Atlas Railway decision ' if i==0 else 'unrelated filler ')*12} for i in range(25)]
    result=select_context(segs,'Atlas Railway',max_chars=1600,recent_chars=600)
    assert result[0]['id']=='0' and result[-1]['id']=='24'
    assert sum(len(s['text'].encode())+100 for s in result)<=1600
    assert [s['text'] for s in result]==[segs[int(s['id'])]['text'] for s in result]


def test_partial_notes_resume_after_provider_failure():
    async def scenario():
        calls=[];fail=[True];clock=[100.]
        segs=[{'id':str(i),'text':f'Segment {i} '+('content '*100)} for i in range(3)]
        def handler(req):
            payload=json.loads(req.content);batch=json.loads(payload['messages'][1]['content'])['transcript'];calls.append(batch[0]['id'])
            if batch[0]['id']=='1' and fail[0]:return httpx.Response(429,headers={'Retry-After':'120'})
            return response(report_for(batch[0]))
        b=Budget(clock=lambda:clock[0]);e=GroqEngine('fake','m',httpx.MockTransport(handler),budget=b,batch_chars=1000,refinement_max_chars=0)
        with pytest.raises(PartialReportError) as exc:await e.analyze(segs)
        partial=exc.value.report;assert partial['coverage']['completed']==1 and not partial['coverage']['complete']
        fail[0]=False;clock[0]+=121
        final=await e.analyze(segs,checkpoint=partial)
        assert calls==['0','1','1','2'] and final['coverage']['complete'] and final['coverage']['total']==3
        assert 'checkpoints' not in final['coverage'] and len(final['summary']['evidence'])==3
    run(scenario())


def test_small_model_and_output_cap_and_compact_schema():
    async def scenario():
        calls=[]
        def handler(req):calls.append(json.loads(req.content));return response({'observation':'','question':'','segment_ids':[]})
        e=GroqEngine('fake','openai/gpt-oss-120b',httpx.MockTransport(handler),fast_model='openai/gpt-oss-20b')
        async with httpx.AsyncClient(transport=e.transport) as c:
            async with request_purpose('background'):await e._request(c,'system',{}, {})
        p=calls[0];assert p['model']=='openai/gpt-oss-20b' and p['reasoning_effort']=='low' and p['max_completion_tokens']==450
        schema=compact_schema(AdaptiveReport.model_json_schema());assert 'title' in schema['properties'] and 'description' in schema['$defs']['Finding']['properties']
    run(scenario())


def test_usage_endpoint_no_credentials(tmp_path):
    settings=SimpleNamespace(provider='mock',device_token='test',groq_key='secret-key',groq_model='m',db_path=str(tmp_path/'data.db'))
    with TestClient(create_app(settings)) as c:
        r=c.get('/api/usage');assert r.status_code==200 and r.json()['configured'] and 'secret-key' not in r.text
        assert c.get('/health').json()['version']=='0.8.0'


def test_exact_memory_cache_changes_with_evidence():
    async def scenario():
        calls=[]
        def handler(req):
            calls.append(req);d=json.loads(json.loads(req.content)['messages'][1]['content']);s=d['sources'][0]
            return response({'answer':s['text'],'status':'supported','citations':[{'source_id':s['id'],'quote':s['text']}]})
        e=GroqEngine('fake','m',httpx.MockTransport(handler))
        matches=[{'id':'x','title':'Notes','date':'today','text':'Railway selected.'}]
        await answer_question(e,'Which provider?',matches);await answer_question(e,'Which provider?',matches)
        assert len(calls)==1
        matches[0]['text']='AWS proposed.';out=await answer_question(e,'Which provider?',matches)
        assert len(calls)==2 and out['answer']=='AWS proposed.'
    run(scenario())


def test_provider_duration_formats():
    assert duration('1m2.5s')==62.5 and duration('300ms')==.3 and duration('12')==12 and duration('nonsense') is None
