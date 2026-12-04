import json
import os
import asyncio
from urllib.parse import quote
from websockets.asyncio.client import connect

class DeviceClient:
    def __init__(self, base_url, device_id, token, mode="auto", template=None):
        self.url = base_url.rstrip('/') + '/ws/device/' + quote(device_id, safe='')
        self.token = token
        self.ws = None
        self.reader = None
        self.events = asyncio.Queue()
        self.voice_events = asyncio.Queue(maxsize=16)
        self.failure = None
        self.provider = None

    async def __aenter__(self):
        self.ws = await connect(self.url, additional_headers={'Authorization': 'Bearer ' + self.token}, open_timeout=10, max_size=4*1024*1024)
        self.reader = asyncio.create_task(self._read())
        self.provider = (await self.wait_for('device.connected'))['provider']
        return self

    async def __aexit__(self, *args):
        if self.ws:
            await self.ws.close()
        if self.reader:
            self.reader.cancel()
            await asyncio.gather(self.reader, return_exceptions=True)

    async def _read(self):
        try:
            async for raw in self.ws:
                event = json.loads(raw)
                if event.get('type') == 'error':
                    self.failure = RuntimeError(event.get('message', 'Device error'))
                if event.get('type') == 'voice.reply':
                    if self.voice_events.full(): self.voice_events.get_nowait()
                    self.voice_events.put_nowait(event)
                else: await self.events.put(event)
            if self.failure is None:
                self.failure = RuntimeError('Backend disconnected')
        except Exception as exc:
            self.failure = exc
        finally:
            self.events.put_nowait({'type': 'disconnected'})

    async def wait_for(self, kind):
        async with asyncio.timeout(25):
            while True:
                event = await self.events.get()
                if event['type'] == kind:
                    return event
                if event['type'] in ('error', 'disconnected'):
                    raise self.failure or RuntimeError('Backend disconnected')

    async def control(self, kind, **fields):
        if self.failure:
            raise self.failure
        await self.ws.send(json.dumps({'type': kind, **fields}))

    async def arm(self, voice=False):
        await self.control('session.arm', voice=voice)
        return (await self.wait_for('session.armed'))['session_id']

    async def send_event(self, event):
        if self.failure:
            raise self.failure
        if event.type == 'audio':
            await self.ws.send(event.audio)
        elif event.type == 'speech.started':
            await self.control(event.type, start_ms=event.start_ms)
            if os.getenv('VINXA_VERBOSE_VAD', 'false').lower() == 'true': print('● RECORDING — speech detected', flush=True)
        elif event.type == 'speech.ended':
            await self.control(event.type)
            if os.getenv('VINXA_VERBOSE_VAD', 'false').lower() == 'true': print('○ ARMED — waiting for speech', flush=True)

    async def stop(self):
        await self.control('session.stop')
        return await self.wait_for('session.complete')
