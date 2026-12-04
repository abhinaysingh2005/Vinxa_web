"""Disk-backed gated PCM. Only delete on acknowledged final persistence."""
import json
import os
from pathlib import Path
from uuid import UUID

MAX_BYTES = 115_200_000  # one hour of 16 kHz mono PCM16

class AudioSpool:
    def __init__(self, root, sid, create=False):
        self.sid = str(UUID(sid))
        self.root = Path(root) / self.sid
        if create:
            self.root.mkdir(parents=True, exist_ok=False, mode=0o700)
        self.audio = self.root / 'audio.pcm'
        self.manifest = self.root / 'manifest.json'
        manifest={} if create else json.loads(self.manifest.read_text())
        self.spans=manifest.get('spans',[])
        self.incomplete=manifest.get('incomplete',False)
        if create:
            self.audio.touch(mode=0o600, exist_ok=False)
            self.save()
        self.size = self.audio.stat().st_size
        if self.size % 640 or self.size > MAX_BYTES:
            raise ValueError('Incomplete or oversized audio spool; retain for manual recovery')
        self.file = None
        if create: self.file = self.audio.open('ab', buffering=0)

    def save(self):
        temp = self.manifest.with_suffix('.tmp')
        with temp.open('w') as f:
            json.dump({'session_id':self.sid,'spans':self.spans,'incomplete':self.incomplete},f)
            f.flush(); os.fsync(f.fileno())
        os.replace(temp,self.manifest)

    def append(self,event):
        if event.type == 'speech.started':
            self.spans.append({'session_start':event.start_ms,'byte_start':self.size})
            self.save()
        elif event.type == 'audio':
            if not self.spans or len(event.audio)!=640 or self.size+640>MAX_BYTES:
                raise ValueError('Audio spool limit or invalid frame; recover saved audio')
            if self.file.write(event.audio)!=640: raise OSError('Short audio disk write')
            self.size += 640
        elif event.type == 'speech.ended':
            os.fsync(self.file.fileno())

    def mark_incomplete(self):
        self.incomplete=True;self.save()

    def close(self):
        if self.file:
            try: os.fsync(self.file.fileno())
            finally: self.file.close(); self.file=None

    def metadata(self):
        return {'session_id':self.sid,'size':self.size,'incomplete':self.incomplete,'spans':[s for s in self.spans if s['byte_start']<self.size]}

    def remove(self):
        self.close()
        self.audio.unlink(); self.manifest.unlink(); self.root.rmdir()
