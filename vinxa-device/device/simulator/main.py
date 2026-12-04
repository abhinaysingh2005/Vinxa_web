"""Laptop simulator. Run from repository root: python -m device.simulator.main"""
import argparse
import asyncio
import os
import sys
import threading
import wave
from pathlib import Path
from dotenv import load_dotenv
from device.core.client import DeviceClient
from device.core.reliable import ReliableClient
from device.core.protocol import SAMPLE_RATE, FRAME_BYTES, FRAME_MS
from device.core.vad import SpeechGate, GateEvent

load_dotenv(Path(__file__).resolve().parents[2] / '.env')

async def run_mic(client, input_device):
    import sounddevice as sd
    loop = asyncio.get_running_loop()
    frames = asyncio.Queue(maxsize=500)
    stop = asyncio.Event()
    failure = []
    gate = SpeechGate()

    def push(data, status):
        if status or frames.full():
            if not failure:
                failure.append('Microphone buffer overflow or capture error; recording stopped to avoid silent data loss.')
            stop.set()
        else:
            frames.put_nowait(data)

    def callback(indata, frame_count, time_info, status):
        loop.call_soon_threadsafe(push, bytes(indata), bool(status))

    def wait_enter():
        try:
            input('Press Enter to STOP this session.\n')
        except EOFError:
            pass
        loop.call_soon_threadsafe(stop.set)

    # Validate capture settings before opening a server session.
    sd.check_input_settings(device=input_device, channels=1, dtype='int16', samplerate=SAMPLE_RATE)
    stream = sd.RawInputStream(device=input_device, samplerate=SAMPLE_RATE, blocksize=FRAME_BYTES // 2,
        channels=1, dtype='int16', callback=callback)
    try:
        sid = await client.arm()
        print(f'○ ARMED — session {sid}. Speak naturally.', flush=True)
        threading.Thread(target=wait_enter, daemon=True).start()
        stream.start()
        while not stop.is_set():
            if client.failure and not isinstance(client,ReliableClient):
                raise client.failure
            try:
                frame = await asyncio.wait_for(frames.get(), timeout=.2)
            except TimeoutError:
                continue
            for event in gate.feed(frame):
                await client.send_event(event)
        stream.stop()
        # Flush queued frames captured before stop.
        if failure:
            if getattr(client,'spool',None): client.spool.mark_incomplete()
            raise RuntimeError(failure[0])
        while not frames.empty():
            for event in gate.feed(frames.get_nowait()):
                await client.send_event(event)
        for event in gate.finish():
            await client.send_event(event)
        await client.stop()
        print('✓ Session complete.')
    finally:
        stream.close()

async def run_wav(client, path):
    with wave.open(str(path), 'rb') as wav:
        if (wav.getframerate(), wav.getnchannels(), wav.getsampwidth(), wav.getcomptype()) != (16000, 1, 2, 'NONE'):
            raise ValueError('WAV must be 16 kHz mono signed 16-bit PCM. See README.')
        gate = SpeechGate()
        sid = await client.arm()
        print(f'○ ARMED — WAV replay {sid}')
        while data := wav.readframes(FRAME_BYTES // 2):
            data = data.ljust(FRAME_BYTES, b'\0')
            for event in gate.feed(data):
                await client.send_event(event)
            await asyncio.sleep(FRAME_MS / 1000)
        for event in gate.finish():
            await client.send_event(event)
        await client.stop()
        print('✓ WAV session complete.')

async def run_demo(client):
    # Synthetic silent frames, intentionally bypass VAD. Mock transport only.
    sid = await client.arm()
    print(f'○ ARMED — synthetic transport test {sid} (no speech recognition)')
    for start in (0, 3000):
        await client.send_event(GateEvent('speech.started', start))
        for _ in range(50):
            await client.send_event(GateEvent('audio', audio=b'\0' * FRAME_BYTES))
            await asyncio.sleep(.02)
        await client.send_event(GateEvent('speech.ended'))
        await asyncio.sleep(2)
    await client.stop()
    print('✓ Synthetic transport test complete.')

async def run(args):
    if not (args.demo or args.wav or args.auto_arm or args.voice or args.recover_audio):
        input('Obtain consent, then press Enter to ARM the microphone.\n')
    reliable=args.recover_audio or (not args.demo and os.getenv('TRANSCRIPTION_PROVIDER','mock')=='deepgram' and os.getenv('VINXA_RELIABLE_AUDIO','true').lower()=='true')
    cls=ReliableClient if reliable else DeviceClient
    async with cls(args.url, args.device_id, os.getenv('DEVICE_TOKEN', 'local-development-token'), args.mode, args.template) as client:
        if args.recover_audio:
            await client.recover(args.recover_audio)
            print('✓ Buffered audio recovered and report job submitted.')
        elif args.voice:
            from device.core.voice import run_voice
            await run_voice(client,args.input_device,args.output_device,args.auto_arm)
        elif args.demo:
            if client.provider != 'mock':
                raise ValueError('--demo requires a mock backend')
            await run_demo(client)
        elif args.wav:
            await run_wav(client, args.wav)
        else:
            await run_mic(client, args.input_device)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', default=os.getenv('VINXA_WS_URL', 'ws://127.0.0.1:8000'))
    parser.add_argument('--device-id', default=os.getenv('VINXA_DEVICE_ID', 'simulator-01'))
    parser.add_argument('--mode', choices=['auto', 'meeting', 'field'], default='auto', help='Deprecated compatibility option; all sessions use adaptive intelligence')
    parser.add_argument('--template', help='Deprecated compatibility option; ignored')
    parser.add_argument('--input-device', type=int, help='Microphone device index')
    parser.add_argument('--output-device',type=int,help='Speaker device index')
    parser.add_argument('--list-devices', action='store_true')
    parser.add_argument('--list-buffered',action='store_true',help='List locally retained audio sessions, without connecting')
    parser.add_argument('--auto-arm', action='store_true', help='Arm immediately; obtain consent first')
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--voice',action='store_true',help='Voice-first operation; offline wake model or --auto-arm required')
    group.add_argument('--recover-audio', metavar='SESSION_ID',help='Upload saved audio and finalize interrupted session; no microphone')
    group.add_argument('--demo', action='store_true', help='Synthetic transport test (mock provider only)')
    group.add_argument('--wav', type=Path, help='Replay compatible WAV file through VAD')
    args = parser.parse_args()
    try:
        if args.list_buffered:
            from device.core.audio_spool import AudioSpool
            root=Path(os.getenv('VINXA_AUDIO_SPOOL','data/audio_spool'))
            found=False
            for folder in sorted(root.glob('*/manifest.json')):
                found=True
                try:
                    spool=AudioSpool(root,folder.parent.name)
                    print(f'{spool.sid} | {spool.size/32000:.1f} seconds of gated audio | incomplete={spool.incomplete}')
                except Exception: print(f'{folder.parent.name} | invalid spool; preserve for manual recovery')
            if not found: print('No buffered audio sessions.')
            return 0
        if args.list_devices:
            import sounddevice as sd
            print(sd.query_devices())
            return 0
        if args.demo and os.getenv('TRANSCRIPTION_PROVIDER', 'mock') != 'mock':
            raise ValueError('--demo is for mock mode only')
        asyncio.run(run(args))
        return 0
    except KeyboardInterrupt:
        print('\nInterrupted. Use Enter to finalize a normal recording.')
        return 130
    except Exception as exc:
        print(f'Error: {exc}', file=sys.stderr)
        return 1

if __name__ == '__main__':
    raise SystemExit(main())
