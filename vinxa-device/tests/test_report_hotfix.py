import asyncio,json
import httpx,pytest
from backend.app.intelligence.engine import GroqEngine,hydrate_evidence,validate_report,citation_id_schema
from backend.app.intelligence.recovery import InvalidCitation,OutputTruncated,validation_details


def report(sid):
    return {'title':'Meeting','context':'Discussion','summary':{'description':'Reported discussion','evidence':[{'segment_id':sid}]}}

def test_server_attaches_original_evidence():
    seg=[{'id':'s','text':'Nisha will configure backups by Friday.'}]
    raw=report('s')
    result=validate_report(hydrate_evidence(raw,seg),seg)
    assert result['summary']['evidence'][0]['quote']==seg[0]['text']
    assert 'quote' not in raw['summary']['evidence'][0]
    assert 'quote' not in citation_id_schema()['$defs']['Evidence']['properties']

def test_unknown_id_and_fabricated_quote_rejected():
    seg=[{'id':'s','text':'Real statement'}]
    with pytest.raises(InvalidCitation): hydrate_evidence(report('fake'),seg)
    raw=report('s');raw['summary']['evidence'][0]['quote']='Fabricated quote'
    with pytest.raises(InvalidCitation): validate_report(hydrate_evidence(raw,seg),seg)

def test_distinct_diagnostics():
    assert validation_details(OutputTruncated())[0]['type']=='output_truncated'
    assert validation_details(InvalidCitation())[0]['type']=='invalid_transcript_citation'

def test_truncated_report_splits_and_preserves_evidence():
    calls=[]
    seg=[{'id':str(i),'text':f'Observation {i}'} for i in range(4)]
    def handler(req):
        data=json.loads(json.loads(req.content)['messages'][1]['content'])['transcript'];calls.append(len(data))
        if len(data)>2: return httpx.Response(200,json={'choices':[{'finish_reason':'length','message':{'content':'{'}}]})
        return httpx.Response(200,json={'choices':[{'finish_reason':'stop','message':{'content':json.dumps(report(data[0]['id']))}}]})
    engine=GroqEngine('fake','fake',httpx.MockTransport(handler),refinement_max_chars=0)
    result=asyncio.run(engine.analyze(seg))
    assert calls==[4,2,2]
    assert [e['quote'] for e in result['summary']['evidence']]==['Observation 0','Observation 2']
