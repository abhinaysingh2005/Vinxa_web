"""Pure frame-based speech gate. No microphone or network dependency."""
import os
import math
import struct
from collections import deque
from dataclasses import dataclass
from .protocol import FRAME_BYTES, FRAME_MS

@dataclass(frozen=True)
class GateEvent:
    type: str
    start_ms: int | None = None
    audio: bytes | None = None

class SpeechGate:
    def __init__(self, classifier=None, pre_roll_ms=400, silence_ms=1000):
        custom_classifier = classifier is not None
        if classifier is None:
            import webrtcvad
            mode = int(os.getenv('VINXA_VAD_MODE', '3'))
            vad = webrtcvad.Vad(mode)
            floor = float(os.getenv('VINXA_VAD_MIN_RMS', '100'))
            ratio = float(os.getenv('VINXA_VAD_NOISE_RATIO', '2.0'))
            noise = [0.0]
            def classifier(frame):
                samples = struct.unpack('<320h', frame)
                rms = math.sqrt(sum(v*v for v in samples) / len(samples))
                detected = vad.is_speech(frame, 16000)
                # Update ambient estimate only on non-speech, with a slow EMA.
                if not detected:
                    noise[0] = .98 * noise[0] + .02 * rms
                return detected and rms >= max(floor, ratio * noise[0])
        self.classifier = classifier
        self.start_votes = 3 if custom_classifier else max(3, min(15, int(os.getenv("VINXA_VAD_START_FRAMES", "8"))))
        self.pre = deque(maxlen=max(5, pre_roll_ms // FRAME_MS))
        self.recent = deque(maxlen=max(5, self.start_votes + (0 if custom_classifier else 2)))
        self.silence_limit = max(1, silence_ms // FRAME_MS)
        self.silent = 0
        self.active = False
        self.offset = 0

    def feed(self, frame: bytes):
        if len(frame) != FRAME_BYTES:
            raise ValueError(f'Expected {FRAME_BYTES} bytes')
        start = self.offset
        self.offset += FRAME_MS
        speech = self.classifier(frame)
        if not self.active:
            self.pre.append((start, frame))
            self.recent.append(speech)
            if sum(self.recent) >= self.start_votes:
                self.active = True
                self.silent = 0
                events = [GateEvent('speech.started', self.pre[0][0])]
                events.extend(GateEvent('audio', audio=f) for _, f in self.pre)
                self.pre.clear()
                self.recent.clear()
                return events
            return []
        self.silent = 0 if speech else self.silent + 1
        events = [GateEvent('audio', audio=frame)]
        if self.silent >= self.silence_limit:
            self.active = False
            self.silent = 0
            events.append(GateEvent('speech.ended'))
        return events

    def finish(self):
        if self.active:
            self.active = False
            return [GateEvent('speech.ended')]
        return []
