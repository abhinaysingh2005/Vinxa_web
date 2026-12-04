"""Memory retrieval regressions, without network calls or model downloads."""
from types import SimpleNamespace
from fastapi.testclient import TestClient
from backend.app.memory.retrieval import sources, Retriever
from backend.app.memory.store import Store
from backend.app.sessions import Session
from backend.app.main import create_app


def snapshot(sid, texts, report=None, status='complete', provider='deepgram'):
    s=Session('test',provider,id=sid,status=status,report=report)
    s.segments=[{'id':f'{sid}-{i}','text':t,'start_ms':i*1000,'end_ms':(i+1)*1000} for i,t in enumerate(texts)]
    return s.snapshot()


def search(query, snapshots, k=8):
    return Retriever().search(query,sources(snapshots,[]),k)[0]


def test_atlas_recognition_error_and_repeated_questions():
    original=snapshot('meeting',['For project Atless, we are discussing deployment and architecture.','We have decided to deploy the application using Rail way.'])
    distractors=[snapshot(f'q{i}',['Which hosting provider was previously selected for project Atlas?']) for i in range(10)]
    matches=search('What hosting provider did we previously select for project Atlas?',distractors+[original])
    assert matches[0]['source_id']=='meeting'
    assert 'atless' in matches[0]['match']['fuzzy_matches']['atlas']
    assert 'Rail way' in matches[0]['text']
    assert len([m for m in matches if m['source_id'].startswith('q')])<=1


def test_split_terms_and_query_typos_without_mutating_text():
    a=snapshot('a',['The team chose Rail way for production.'])
    b=snapshot('b',['The group chose a bicycle route.'])
    matches=search('Railway production',[a,b]); assert matches[0]['source_id']=='a'
    assert matches[0]['text']==a['segments'][0]['text']
    c=snapshot('c',['The workshop is named Polaris.'])
    assert search('Polaris workshop',[c])[0]['source_id']=='c'
    assert 'polaris' in search('Polris workshop',[c])[0]['match']['fuzzy_matches']['polris']


def test_correction_and_report_hints_are_not_evidence():
    raw='We chose p g vector as our retrieval extension.'
    report={'title':'Technical notes','refinement':{'corrections':[{'segment_id':'a-0','original':'p g vector','replacement':'pgvector','reason':'Common term'}]},'summary':{'description':'Vector database extension selected','evidence':[{'segment_id':'a-0','quote':raw}]},'answers':[{'answer':'SECRET_UNSUPPORTED_TERM'}]}
    a=snapshot('a',[raw],report)
    matches=search('pgvector',[a]); assert matches[0]['text']==raw
    assert matches[0]['correction_proposals'][0]['replacement']=='pgvector'
    assert 'pgvector' in matches[0]['match']['hint_terms']
    assert not search('SECRET_UNSUPPORTED_TERM',[a])


def test_unsafe_or_invented_hints_rejected():
    a=snapshot('a',['We have not selected a vendor.'],{'refinement':{'corrections':[{'segment_id':'a-0','original':'not','replacement':'now','reason':'Invalid'}]},'summary':{'description':'UnicornVendor chosen','evidence':[{'segment_id':'a-0','quote':'invented'}]}})
    c=list(sources([a],[]))[0]
    assert not c['correction_proposals'] and not c['search_hint']
    assert not search('UnicornVendor',[a])


def test_neighbor_context_and_same_session_association():
    a=snapshot('a',['Project Nebula requires review. '+('design context '*45), 'We finalized the provider. '+('technical details '*42), 'The vendor is Cloudflare.'])
    chunks=list(sources([a],[])); assert len(chunks)>=2
    matches=search('Nebula provider', [a]); assert any('Cloudflare' in c['text'] for c in matches)
    assert all(c['source_id']=='a' for c in matches)


def test_retrieval_diagnostics_survive_restart_and_exclude_deleted_sources(tmp_path):
    path=tmp_path/'memory.db'; store=Store(str(path)); a=snapshot('a',['We selected Railway for deployment of Atlas.'])
    store.put('session','a',a)
    settings=SimpleNamespace(provider='mock',device_token='test',db_path=str(path))
    with TestClient(create_app(settings)) as c:
        q={'question':'Atlas deployment'}
        result=c.post('/api/memory/search',json=q).json()
        assert result['diagnostics']['eligible_sessions']==1 and result['sources'][0]['source_id']=='a'
        assert result['diagnostics']['estimated_source_bytes']<=5600
        assert c.post('/api/memory/search',json={**q,'exclude_session_id':'a'}).json()['sources']==[]
        assert c.delete('/api/sessions/a').status_code==200
    with TestClient(create_app(settings)) as c:
        assert c.post('/api/memory/search',json=q).json()['sources']==[]


def test_diagnostics_never_call_llm_and_respect_kind(tmp_path):
    class NeverCall:
        async def _request(self,*args,**kwargs): raise AssertionError('search must not call LLM')
    path=tmp_path/'memory.db'; Store(str(path)).put('session','a',snapshot('a',['Atlas deployment selected Railway.']))
    with TestClient(create_app(SimpleNamespace(provider='mock',device_token='test',db_path=str(path)),intelligence_engine=NeverCall())) as c:
        out=c.post('/api/memory/search',json={'question':'Atlas deployment'}).json()
        assert out['sources'] and 'answer' not in out
        assert c.post('/api/memory/search',json={'question':'Atlas','kind':'document'}).json()['sources']==[]


def test_semantic_failure_falls_back_to_fuzzy():
    class Broken:
        def passage_embed(self,texts): raise RuntimeError('offline')
    r=Retriever(semantic=True);r.model=Broken()
    matches,method=r.search('Polris',sources([snapshot('a',['Polaris is the project.'])],[]))
    assert method=='hybrid-lexical-fuzzy-fallback' and matches[0]['source_id']=='a'
