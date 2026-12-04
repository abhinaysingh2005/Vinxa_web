"""Exercise Deepgram adapter using a fake provider socket, not a live API."""
import asyncio
import json
from types import SimpleNamespace
from backend.app import transcription


def test_deepgram_adapter_finalizes(monkeypatch):
    class FakeSocket:
        def __init__(self):
            self.incoming=asyncio.Queue()
            self.sent=[]
            self.closed=False
        def __aiter__(self): return self
        async def __anext__(self):
            item=await self.incoming.get()
            if item is None: raise StopAsyncIteration
            return item
        async def send(self,payload):
            self.sent.append(payload)
            if isinstance(payload, bytes):
                self.incoming.put_nowait(json.dumps({'type':'Results','start':0,'duration':.02,'is_final':False,'channel':{'alternatives':[{'transcript':'hello','confidence':.9}]}}))
            elif json.loads(payload)['type']=='CloseStream':
                self.incoming.put_nowait(json.dumps({'type':'Results','start':0,'duration':.02,'is_final':True,'channel':{'alternatives':[{'transcript':'Hello.','confidence':.95}]}}))
                self.incoming.put_nowait(None)
        async def close(self): self.closed=True

    async def scenario():
        socket=FakeSocket()
        async def fake_connect(url, **kwargs):
            assert 'encoding=linear16' in url and 'sample_rate=16000' in url
            assert kwargs['additional_headers']=={'Authorization':'Token fake-key'}
            return socket
        monkeypatch.setattr(transcription,'connect',fake_connect)
        results=[]
        async def emit(*args): results.append(args)
        adapter=transcription.DeepgramTranscriber(SimpleNamespace(model='nova-3',language='en',deepgram_key='fake-key'),emit)
        await adapter.open()
        await adapter.send_audio(bytes(640))
        await adapter.finish()
        assert [r[:2] for r in results]==[('hello',False),('Hello.',True)]
        assert socket.closed
        assert json.loads(socket.sent[-1])=={'type':'CloseStream'}
    asyncio.run(scenario())


def test_diarized_word_groups(monkeypatch):
    class FakeSocket:
        def __init__(self):self.done=False
        def __aiter__(self):return self
        async def __anext__(self):
            if self.done:raise StopAsyncIteration
            self.done=True
            return json.dumps({'type':'Results','is_final':True,'start':0,'duration':1,'channel':{'alternatives':[{'transcript':'Hello. Hi.','confidence':.9,'words':[{'word':'hello','punctuated_word':'Hello.','start':0,'end':.4,'speaker':0},{'word':'hi','punctuated_word':'Hi.','start':.5,'end':.9,'speaker':1}]}]}})
    async def scenario():
        out=[]
        async def emit(*a):out.append(a)
        adapter=transcription.DeepgramTranscriber(SimpleNamespace(),emit);adapter.ws=FakeSocket();adapter.closing=True
        await adapter._read()
        assert out==[('Hello.',True,0,.4,.9,0),('Hi.',True,.5,.9,.9,1)]
    asyncio.run(scenario())
