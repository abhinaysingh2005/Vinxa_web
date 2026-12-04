from dataclasses import dataclass, field
from datetime import datetime, timezone
from uuid import uuid4
import asyncio


def utcnow():
    return datetime.now(timezone.utc).isoformat()

@dataclass
class Session:
    device_id: str
    provider: str
    id: str = field(default_factory=lambda: str(uuid4()))
    status: str = 'armed'
    created_at: str = field(default_factory=utcnow)
    ended_at: str | None = None
    segments: list = field(default_factory=list)
    partial: dict | None = None
    error: str | None = None
    audio_ms: int = 0
    spans: list = field(default_factory=list)
    subscribers: set = field(default_factory=set)
    seen: set = field(default_factory=set)
    revision: int = 0
    mode: str = 'auto'
    analysis_status: str = 'waiting'
    analysis_error: str | None = None
    report: dict | None = None
    voice_turns: list = field(default_factory=list)
    live_insights: list = field(default_factory=list)
    reliable_audio: bool = False
    final_audio_done: bool = False
    live_segments: list = field(default_factory=list)
    final_audio_error: str | None = None
    audio_warning: str | None = None

    def info(self):
        return dict(id=self.id, device_id=self.device_id, provider=self.provider,
            status=self.status, created_at=self.created_at, ended_at=self.ended_at,
            audio_ms=self.audio_ms, segment_count=len(self.segments), error=self.error, mode=self.mode, analysis_status=self.analysis_status, reliable_audio=self.reliable_audio, final_audio_done=self.final_audio_done, final_audio_error=self.final_audio_error, audio_warning=self.audio_warning)

    def snapshot(self):
        return dict(type='session.snapshot', session=self.info(), segments=list(self.segments),
            partial=self.partial, revision=self.revision, report=self.report, analysis_error=self.analysis_error, voice_turns=list(self.voice_turns), live_insights=list(self.live_insights), live_segments=list(self.live_segments), spans=list(self.spans))

    def publish(self, event):
        self.revision += 1
        event = dict(event, session_id=self.id, revision=self.revision)
        for queue in tuple(self.subscribers):
            if queue.full():
                # A slow viewer can recover the latest full state, not stale deltas.
                while not queue.empty():
                    queue.get_nowait()
                queue.put_nowait(self.snapshot())
            else:
                queue.put_nowait(event)

    def set_status(self, status, error=None):
        self.status = status
        self.error = error
        if status in ('complete', 'error'):
            self.ended_at = utcnow()
            self.partial = None
        elif status=='awaiting_audio': self.partial=None
        self.publish(dict(type='session.status', session=self.info()))

    def begin_span(self, start_ms):
        if not isinstance(start_ms, int) or isinstance(start_ms, bool) or start_ms < 0:
            raise ValueError('Invalid speech start timestamp')
        if self.spans:
            last = self.spans[-1]
            if start_ms < last['session_start'] + last['duration']:
                raise ValueError('Speech spans overlap')
        self.spans.append(dict(stream_start=self.audio_ms, session_start=start_ms, duration=0))

    def add_audio(self, data):
        self.audio_ms += len(data) // 32
        self.spans[-1]['duration'] += len(data) // 32

    def map_time(self, seconds, end=False):
        ms = max(0, min(self.audio_ms, round(seconds * 1000)))
        # End timestamps on a boundary belong to the preceding span.
        for span in reversed(self.spans):
            start = span['stream_start']
            if ms > start or (ms == start and not end):
                return span['session_start'] + min(span['duration'], ms - start)
        return self.spans[0]['session_start'] if self.spans else ms

    async def transcript(self, text, final, start, end, confidence, speaker=None):
        key = (round(start, 3), round(end, 3), text, speaker)
        segment = dict(text=text, start_ms=self.map_time(start), end_ms=self.map_time(end, end=True), confidence=confidence, speaker=speaker)
        segment['end_ms'] = max(segment['start_ms'], segment['end_ms'])
        if final:
            if key in self.seen:
                return
            self.seen.add(key)
            segment['id'] = str(uuid4())
            self.segments.append(segment)
            self.partial = None
        else:
            self.partial = segment
        self.publish(dict(type='transcript.final' if final else 'transcript.partial', segment=segment))

    def subscribe(self):
        queue = asyncio.Queue(maxsize=128)
        self.subscribers.add(queue)
        queue.put_nowait(self.snapshot())
        return queue
