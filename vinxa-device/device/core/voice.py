"""Voice-first simulator: local idle wake detection and half-duplex speaker playback."""
import asyncio
import base64
import json
import os
import time
from pathlib import Path
from .vad import SpeechGate
from .protocol import SAMPLE_RATE, FRAME_BYTES, FRAME_MS

class LocalWake:
    def __init__(self, model_path, phrase='hey assistant'):
        from vosk import Model, KaldiRecognizer, SetLogLevel
        SetLogLevel(-1)
        self.phrase=' '.join(phrase.lower().split())
        if not Path(model_path).is_dir(): raise ValueError('Set VINXA_WAKE_MODEL to an extracted Vosk model directory. See docs/STAGE4.md.')
        self.recognizer=KaldiRecognizer(Model(str(model_path)),SAMPLE_RATE)

    def feed(self,frame):
        if not self.recognizer.AcceptWaveform(frame): return False
        text=json.loads(self.recognizer.Result()).get('text','').lower().strip()
        matched=text==self.phrase or text==self.phrase+' start the meeting' or text==self.phrase+' start recording'
        if matched: self.recognizer.Reset()
        return matched

    def feed_stop(self,frame):
        if not self.recognizer.AcceptWaveform(frame): return False
        text=json.loads(self.recognizer.Result()).get('text','').lower().strip()
        return text in {self.phrase+' end the meeting',self.phrase+' stop recording','hey vinxa end the meeting','hey vinxa stop recording'}

    def reset(self): self.recognizer.Reset()

async def run_voice(client,input_device=None,output_device=None,auto_arm=False):
    import sounddevice as sd
    model_path=os.getenv('VINXA_WAKE_MODEL','')
    phrase=os.getenv('VINXA_IDLE_WAKE_PHRASE','hey assistant')
    wake=LocalWake(model_path,phrase) if model_path else None
    if not wake and not auto_arm: raise ValueError('Configure VINXA_WAKE_MODEL for offline standby, or use --voice --auto-arm for the first test.')
    if client.provider=='mock': raise ValueError('Voice mode requires real Deepgram transcription.')
    loop=asyncio.get_running_loop(); frames=asyncio.Queue(maxsize=500); failure=[]; suppress=False; session_active=False
    gate=None
    def push(data,status):
        if suppress: return
        if not session_active and frames.full(): frames.get_nowait()
        if status or frames.full():
            if not failure: failure.append('Microphone capture error; stopping to prevent silent loss.')
            return
        frames.put_nowait(data)
    def callback(indata,frame_count,time_info,status):
        loop.call_soon_threadsafe(push,bytes(indata),bool(status))
    sd.check_input_settings(device=input_device,channels=1,dtype='int16',samplerate=SAMPLE_RATE)
    stream=sd.RawInputStream(device=input_device,samplerate=SAMPLE_RATE,blocksize=FRAME_BYTES//2,channels=1,dtype='int16',callback=callback)
    def drain():
        while not frames.empty(): frames.get_nowait()
    async def arm():
        nonlocal gate, session_active
        sid=await client.arm(voice=True); gate=SpeechGate(); session_active=True
        print(f'● ARMED — {sid}. Say "Hey Vinxa" or "Hey assistant" before asking.',flush=True)
    def playback(raw,rate):
        if rate!=24000: raise ValueError('Unexpected TTS sample rate')
        pcm=base64.b64decode(raw,validate=True)
        if not pcm or len(pcm)>24000*2*40 or len(pcm)%2: raise ValueError('Invalid playback audio')
        with sd.RawOutputStream(device=output_device,samplerate=rate,channels=1,dtype='int16') as speaker:
            speaker.write(pcm)
    try:
        stream.start()
        if auto_arm: await arm()
        else: print(f'○ LOCAL STANDBY — say "{phrase}" to start. No idle audio is uploaded.',flush=True)
        pending=None
        while True:
            if failure:
                if getattr(client,'spool',None): client.spool.mark_incomplete()
                raise RuntimeError(failure[0])
            if client.failure and not (session_active and getattr(client,'spool',None)):
                if not session_active and hasattr(client,'_connect'):
                    try: await client._connect();drain()
                    except Exception as exc: client.failure=exc;await asyncio.sleep(1);drain();continue
                else: raise client.failure
            if session_active and not getattr(client,'online',True): pending=None
            if session_active and getattr(client,'online',True) and pending is None and not client.voice_events.empty(): pending=client.voice_events.get_nowait()
            if pending is not None and not gate.active and frames.empty():
                # Only play during a quiet span, and deliberately discard microphone input during playback.
                event=pending; pending=None
                turn=event['turn']; print(f"VINXA: {turn['answer']}",flush=True)
                if event.get('audio'):
                    suppress=True; started=time.monotonic()
                    try:
                        await asyncio.to_thread(playback,event['audio'],event['sample_rate'])
                        await asyncio.sleep(max(0.0, min(2.0, float(os.getenv('VINXA_PLAYBACK_GUARD_SECONDS', '.6')))))
                    except Exception as exc: print(f'Audio playback failed: {exc}',flush=True)
                    finally:
                        drain(); gate.pre.clear(); gate.recent.clear(); gate.offset+=round((time.monotonic()-started)*1000); suppress=False
                elif turn.get('action')!='mute': print('No audio returned (muted, disabled or TTS unavailable).',flush=True)
                if event.get('stop'):
                    # Pause capture during final upload so the callback queue cannot overflow.
                    stream.stop()
                    while not frames.empty():
                        for item in gate.feed(frames.get_nowait()): await client.send_event(item)
                    for item in gate.finish(): await client.send_event(item)
                    await client.stop(); session_active=False; gate=None; drain()
                    stream.start()
                    while not client.voice_events.empty(): client.voice_events.get_nowait()
                    print('✓ Session complete.',flush=True)
                    if wake is None: return
                    wake.reset(); print(f'○ LOCAL STANDBY — say "{phrase}" to start again.',flush=True)
                continue
            try: frame=await asyncio.wait_for(frames.get(),timeout=.1)
            except TimeoutError: continue
            if not session_active:
                if wake.feed(frame):
                    drain(); await arm()
                continue
            for event in gate.feed(frame): await client.send_event(event)
            if not getattr(client,'online',True) and wake and wake.feed_stop(frame):
                for event in gate.finish(): await client.send_event(event)
                stream.stop();drain()
                print('Local stop detected; attempting to finalize buffered audio.',flush=True)
                await client.stop();session_active=False;gate=None
                wake.reset();stream.start()
                print(f'○ LOCAL STANDBY — say "{phrase}" to start again.',flush=True)
    finally:
        stream.stop(); stream.close()
        if session_active and (not client.failure or getattr(client,'spool',None)) and (not getattr(client,'spool',None) or client.spool.file is not None):
            # On orderly cancellation, attempt to finalize the existing session.
            try:
                while not frames.empty():
                    for event in gate.feed(frames.get_nowait()): await client.send_event(event)
                for event in gate.finish(): await client.send_event(event)
                await client.stop()
            except Exception as exc: print(f'Finalization incomplete: {exc}',flush=True)
