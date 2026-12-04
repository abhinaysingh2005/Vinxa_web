from types import SimpleNamespace
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
import pytest
from backend.app.main import create_app

@pytest.fixture
def client():
    with TestClient(create_app(SimpleNamespace(provider='mock', device_token='test-token'))) as client:
        yield client

HEADERS={'Authorization':'Bearer test-token'}

def test_full_pipeline_and_timestamp_mapping(client):
    with client.websocket_connect('/ws/device/test', headers=HEADERS) as device:
        assert device.receive_json()['type']=='device.connected'
        device.send_json({'type':'session.arm'})
        sid=device.receive_json()['session_id']
        with client.websocket_connect('/ws/dashboard/'+sid) as dashboard:
            assert dashboard.receive_json()['session']['status']=='armed'
            for start in (400, 3000):
                device.send_json({'type':'speech.started','start_ms':start})
                assert dashboard.receive_json()['session']['status']=='recording'
                device.send_bytes(bytes(640))
                partial=dashboard.receive_json()
                assert partial['type']=='transcript.partial'
                assert partial['segment']['start_ms']==start
                device.send_bytes(bytes(640))
                device.send_json({'type':'speech.ended'})
                final=dashboard.receive_json()
                assert final['type']=='transcript.final'
                assert final['segment']['end_ms']==start+40
                assert dashboard.receive_json()['session']['status']=='armed'
            device.send_json({'type':'session.stop'})
            assert dashboard.receive_json()['session']['status']=='processing'
            assert dashboard.receive_json()['session']['status']=='complete'
            assert device.receive_json()['type']=='session.complete'
        snapshot=client.get('/api/sessions/'+sid).json()
        assert len(snapshot['segments'])==2
        assert snapshot['session']['audio_ms']==80
        assert snapshot['partial'] is None
        with client.websocket_connect('/ws/dashboard/'+sid) as viewer:
            assert len(viewer.receive_json()['segments'])==2

def test_unauthorized(client):
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect('/ws/device/test'): pass

def test_no_speech_session(client):
    with client.websocket_connect('/ws/device/test', headers=HEADERS) as device:
        device.receive_json();device.send_json({'type':'session.arm'});sid=device.receive_json()['session_id']
        device.send_json({'type':'session.stop'});assert device.receive_json()['type']=='session.complete'
        assert client.get('/api/sessions/'+sid).json()['segments']==[]

def test_invalid_frame(client):
    with client.websocket_connect('/ws/device/test', headers=HEADERS) as device:
        device.receive_json();device.send_json({'type':'session.arm'});sid=device.receive_json()['session_id']
        device.send_json({'type':'speech.started','start_ms':0});device.send_bytes(b'bad')
        assert device.receive_json()['type']=='error'
        assert client.get('/api/sessions/'+sid).json()['session']['status']=='error'

def test_dashboard_html(client):
    assert 'Vinxa — Meeting intelligence' in client.get('/').text
    assert 'Speak. See it live.' in client.get('/legacy').text
    assert client.get('/static/dashboard/dashboard.js').status_code==200
    assert client.get('/static/dashboard/vendor/react.js').status_code==200
    assert client.get('/static/app.js').status_code==200
