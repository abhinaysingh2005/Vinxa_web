"""Provider boundary. Mock produces fixed fixture text, never speech recognition."""
import asyncio
import json
import time
from urllib.parse import urlencode
from websockets.asyncio.client import connect

class MockTranscriber:
    def __init__(self, settings, emit):
        self.emit = emit
        self.total = 0
        self.start = 0
        self.active = False
        self.count = 0

    async def open(self): pass

    async def send_audio(self, data):
        self.total += len(data) / 32000
        if not self.active:
            self.active = True
            self.start = self.total - len(data) / 32000
            await self.emit('[MOCK] Sample transcript', False, self.start, self.total, None)

    async def end_utterance(self):
        if self.active:
            self.count += 1
            await self.emit(f'[MOCK] Sample utterance {self.count}. No speech recognition performed.', True, self.start, self.total, None)
            self.active = False

    async def finish(self):
        await self.end_utterance()

    async def abort(self): pass

class DeepgramTranscriber:
    def __init__(self, settings, emit):
        self.settings = settings
        self.emit = emit
        self.ws = None
        self.reader = None
        self.keeper = None
        self.last_send = time.monotonic()
        self.closing = False
        self.send_lock = asyncio.Lock()
        self.failure = None

    async def open(self):
        params = urlencode({'model': self.settings.model, 'language': self.settings.language,
            'encoding': 'linear16', 'sample_rate': 16000, 'channels': 1,
            'interim_results': 'true', 'punctuate': 'true', 'smart_format': 'true',
            'endpointing': 500, 'diarize': 'true'})
        self.ws = await connect('wss://api.deepgram.com/v1/listen?' + params,
            additional_headers={'Authorization': f'Token {self.settings.deepgram_key}'},
            open_timeout=10, close_timeout=3)
        self.reader = asyncio.create_task(self._read())
        self.keeper = asyncio.create_task(self._keepalive())

    async def _send(self, payload):
        async with self.send_lock:
            await self.ws.send(payload)
            self.last_send = time.monotonic()

    async def _read(self):
        try:
            async for raw in self.ws:
                msg = json.loads(raw)
                if msg.get('type') == 'Error':
                    raise RuntimeError('Speech provider returned an error')
                if msg.get('type') != 'Results':
                    continue
                alternatives = msg.get('channel', {}).get('alternatives', [])
                if not alternatives:
                    continue
                alt = alternatives[0]
                text = alt.get('transcript', '').strip()
                if not text:
                    continue
                start = float(msg.get('start', 0))
                end = start + float(msg.get('duration', 0))
                words = alt.get('words', [])
                if words:
                    start = float(words[0].get('start', start))
                    end = float(words[-1].get('end', end))
                # Split contiguous word groups by provider speaker label, preserving timing.
                if words and any(isinstance(w.get('speaker'),int) for w in words):
                    groups=[]
                    for w in words:
                        speaker=w.get('speaker')
                        if not groups or groups[-1][0]!=speaker: groups.append((speaker,[]))
                        groups[-1][1].append(w)
                    if not msg.get('is_final'):
                        await self.emit(text,False,start,end,alt.get('confidence'),groups[0][0] if len(groups)==1 else None)
                    else:
                        for speaker, group in groups:
                            phrase=' '.join(w.get('punctuated_word') or w.get('word','') for w in group).strip()
                            if phrase: await self.emit(phrase,True,float(group[0].get('start',start)),float(group[-1].get('end',end)),alt.get('confidence'),speaker)
                else:
                    await self.emit(text, bool(msg.get('is_final')), start, end, alt.get('confidence'))
            if not self.closing:
                self.failure = RuntimeError('Speech provider disconnected unexpectedly')
        except Exception as exc:
            self.failure = exc

    async def _keepalive(self):
        try:
            while not self.closing:
                await asyncio.sleep(1)
                if not self.closing and time.monotonic() - self.last_send >= 3:
                    await self._send(json.dumps({'type': 'KeepAlive'}))
        except Exception as exc:
            self.failure = exc

    async def send_audio(self, data):
        if self.failure:
            raise RuntimeError('Speech provider unavailable') from self.failure
        await self._send(data)

    async def end_utterance(self):
        # The gate sends trailing silence, allowing provider endpointing.
        if self.failure:
            raise RuntimeError('Speech provider unavailable') from self.failure

    async def finish(self):
        self.closing = True
        try:
            if self.keeper:
                self.keeper.cancel()
                await asyncio.gather(self.keeper, return_exceptions=True)
            if self.failure:
                raise RuntimeError('Speech provider unavailable') from self.failure
            await self._send(json.dumps({'type': 'CloseStream'}))
            await asyncio.wait_for(self.reader, timeout=12)
            if self.failure:
                raise RuntimeError('Speech provider finalization failed') from self.failure
        finally:
            await self.abort()

    async def abort(self):
        self.closing = True
        for task in (self.keeper, self.reader):
            if task and not task.done():
                task.cancel()
        await asyncio.gather(*(t for t in (self.keeper, self.reader) if t), return_exceptions=True)
        if self.ws:
            await self.ws.close()


def make_transcriber(settings, emit):
    return (MockTranscriber if settings.provider == 'mock' else DeepgramTranscriber)(settings, emit)
