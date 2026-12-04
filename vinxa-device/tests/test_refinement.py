import asyncio
import json
import httpx
import pytest
from backend.app.intelligence.refinement import build_refinement
from backend.app.intelligence.engine import GroqEngine, reconcile, validate_report


def proposal(original, replacement, sid='s1'):
    return dict(segment_id=sid, original=original, replacement=replacement, reason='Possible recognition error')


def test_refinement_keeps_raw_and_protects_values():
    segments=[dict(id='s1',text='Hyacothal project. Not 85 degrees. Tuesday.')]
    changes=[proposal('Hyacothal','hackathon'),proposal('Not','Now'),proposal('85','95'),proposal('Tuesday','Friday'),proposal('missing','word'),proposal('project','plan','unknown')]
    refined,accepted=build_refinement({'corrections':changes},segments)
    assert refined[0]['text']==segments[0]['text']
    assert refined[0]['proposed_text']=='hackathon project. Not 85 degrees. Tuesday.'
    assert len(accepted)==1
    assert 'proposed_text' not in segments[0]


def test_ambiguous_partial_and_overlapping_corrections():
    segments=[dict(id='s1',text='bad bad. post gres sql')]
    edits=[proposal('bad','good'),proposal('ost','host'),proposal('post gres','Postgre'),proposal('gres sql','greSQL')]
    refined,accepted=build_refinement({'corrections':edits},segments)
    assert len(accepted)==1
    assert refined[0]['proposed_text']=='bad bad. Postgre sql'


def report_fixture():
    ev=[dict(segment_id='s1',quote='Hyacothal project')]
    finding=dict(description='Plan work',evidence=ev)
    return dict(title='hackathon planning',context='Project',summary=finding,sections=[dict(title='Tasks',items=[finding])],action_items=[dict(finding,assignee=None,deadline=None),dict(finding,assignee=None,deadline=None)])


def test_reconcile_keeps_distinct_owners_and_removes_exact_duplicates():
    raw=report_fixture();raw['action_items'].append(dict(raw['action_items'][0],assignee='Aman'))
    validated=validate_report(raw,[dict(id='s1',text='Hyacothal project')])
    report=reconcile(validated)
    assert len(report['action_items'])==2
    assert report['sections']==[]


@pytest.mark.parametrize('refinement_fails',[False,True])
def test_two_pass_analysis_and_fallback(refinement_fails):
    calls=[]
    def handler(request):
        payload=json.loads(request.content)
        calls.append(payload)
        if len(calls)==1:
            if refinement_fails:return httpx.Response(400)
            raw={'corrections':[proposal('Hyacothal','hackathon')]}
        else:
            data=json.loads(payload['messages'][1]['content'])['transcript'][0]
            assert data['text']=='Hyacothal project'
            assert data.get('proposed_text')==(None if refinement_fails else 'hackathon project')
            raw=report_fixture()
        return httpx.Response(200,json={'choices':[{'message':{'content':json.dumps(raw)}}]})
    result=asyncio.run(GroqEngine('test','test',httpx.MockTransport(handler)).analyze([dict(id='s1',text='Hyacothal project')]))
    assert len(calls)==2
    assert result['refinement']['status']==('unavailable' if refinement_fails else 'ready')
    assert len(result['refinement']['corrections'])==(0 if refinement_fails else 1)
    assert len(result['action_items'])==1


def test_corrected_quote_cannot_replace_raw_evidence():
    raw=report_fixture();raw['summary']['evidence']=[dict(segment_id='s1',quote='hackathon project')]
    with pytest.raises(ValueError):validate_report(raw,[dict(id='s1',text='Hyacothal project')])
