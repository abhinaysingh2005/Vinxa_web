"""Best-effort live connection plus durable final audio delivery."""
import asyncio
import os
from pathlib import Path
from .client import DeviceClient
from .audio_spool import AudioSpool

class FinalAudioRejected(RuntimeError): pass

class ReliableClient(DeviceClient):
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        self.spool=None;self.worker=None;self.outgoing=asyncio.Queue(maxsize=250)
        self.online=True;self.voice=False;self.root=Path(os.getenv('VINXA_AUDIO_SPOOL','data/audio_spool'))

    async def arm(self,voice=False):
        while not self.outgoing.empty(): self.outgoing.get_nowait()
        self.voice=voice;self.online=True
        await self.control('session.arm',voice=voice,reliable_audio=True)
        sid=(await self.wait_for('session.armed'))['session_id']
        self.spool=AudioSpool(self.root,sid,True)
        self.worker=asyncio.create_task(self._stream())
        return sid

    async def send_event(self,event):
        try: self.spool.append(event)
        except Exception:
            try: self.spool.mark_incomplete()
            except OSError: pass
            raise
        if self.outgoing.full():
            while not self.outgoing.empty(): self.outgoing.get_nowait()
            self.outgoing.put_nowait(None) # force a clean live span on reconnect
        self.outgoing.put_nowait(event)

    async def _close_socket(self):
        if self.reader:
            self.reader.cancel();await asyncio.gather(self.reader,return_exceptions=True);self.reader=None
        if self.ws:
            await self.ws.close();self.ws=None
        self.events=asyncio.Queue();self.failure=None
        while not self.voice_events.empty(): self.voice_events.get_nowait()

    async def _connect(self):
        await self._close_socket()
        await super().__aenter__()

    async def _stream(self):
        active=False;delay=.5
        while True:
            if self.failure or not self.online:
                if self.online: print("! Live connection lost; buffering audio on disk.",flush=True)
                self.online=False;active=False
                while not self.outgoing.empty(): self.outgoing.get_nowait()
                try:
                    await self._connect()
                    await self.control('session.resume',session_id=self.spool.sid,voice=self.voice)
                    await self.wait_for('session.resumed')
                    self.online=True;delay=.5
                    print('✓ Live connection restored; buffered audio will be included in final transcription.',flush=True)
                    while not self.outgoing.empty(): self.outgoing.get_nowait()
                except asyncio.CancelledError: raise
                except Exception:
                    self.failure=None
                    await asyncio.sleep(delay);delay=min(10,delay*2);continue
            try:
                event=await asyncio.wait_for(self.outgoing.get(),.25)
            except TimeoutError: continue
            try:
                if event is None: raise RuntimeError('Live queue overflow')
                if event.type=='speech.started':
                    await asyncio.wait_for(super().send_event(event),2);active=True
                elif active:
                    await asyncio.wait_for(super().send_event(event),2)
                    if event.type=='speech.ended': active=False
            except asyncio.CancelledError: raise
            except Exception:
                self.online=False;active=False
                print('! Live service interrupted; continuing local audio capture.',flush=True)

    async def upload(self,spool):
        spool.close()
        await self._connect()
        await self.control('session.final_audio',**spool.metadata())
        result=await self.wait_for('audio.accepted')
        if not result.get('already_complete'):
            with spool.audio.open('rb') as f:
                while chunk:=f.read(64*1024): await asyncio.wait_for(self.ws.send(chunk),30)
            await self.control('audio.commit')
        async with asyncio.timeout(900):
            while True:
                result=await self.events.get()
                if result['type']=='session.complete': break
                if result['type']=='error': raise FinalAudioRejected('Backend rejected final audio; check dashboard and retry recovery when service is available')
                if result['type']=='disconnected': raise self.failure or RuntimeError('Final audio upload interrupted')
        if result.get('session_id')!=spool.sid: raise RuntimeError('Unexpected final acknowledgement')
        spool.remove();self.online=True
        return result

    async def stop(self):
        if self.worker:
            self.worker.cancel();await asyncio.gather(self.worker,return_exceptions=True);self.worker=None
        self.spool.close()
        sid=self.spool.sid
        try:
            for attempt in range(3):
                try:
                    result=await self.upload(self.spool);self.spool=None;return result
                except (asyncio.CancelledError,FinalAudioRejected): raise
                except Exception:
                    if attempt==2: raise
                    await asyncio.sleep(2**attempt)
        except Exception as exc:
            raise RuntimeError(f'Audio retained on disk. Recover with --recover-audio {sid}') from exc

    async def __aexit__(self,*args):
        if self.worker:
            self.worker.cancel();await asyncio.gather(self.worker,return_exceptions=True)
        if self.spool: self.spool.close()
        await super().__aexit__(*args)

    async def recover(self,sid):
        return await self.upload(AudioSpool(self.root,sid))
