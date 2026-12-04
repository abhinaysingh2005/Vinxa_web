"""Final prerecorded ASR; audio is streamed from a temporary file, not loaded into RAM."""
import math
import struct
import httpx
from .sessions import Session

MAX_BYTES=115_200_000


def validate_spans(size, spans):
    if type(size) is not int or not 0<=size<=MAX_BYTES or size%640:
        raise ValueError('Invalid final audio size')
    if not isinstance(spans,list) or len(spans)>180000 or bool(size)!=bool(spans):
        raise ValueError('Invalid final audio spans')
    result=[]
    for i,s in enumerate(spans):
        if not isinstance(s,dict): raise ValueError('Invalid span')
        start=s.get('byte_start'); timestamp=s.get('session_start')
        if type(start) is not int or type(timestamp) is not int or start%640 or not 0<=start<size or not 0<=timestamp<=86_400_000:
            raise ValueError('Invalid audio span offset')
        if (i==0 and start!=0) or (i and start<=spans[i-1]['byte_start']): raise ValueError('Noncontiguous audio spans')
        if i and timestamp<result[-1]['session_start']+result[-1]['duration']: raise ValueError('Overlapping audio spans')
        end=spans[i+1].get('byte_start') if i+1<len(spans) and isinstance(spans[i+1],dict) else size
        if type(end) is not int or not start<end<=size or end%640: raise ValueError('Invalid span end')
        result.append(dict(stream_start=start//32,session_start=timestamp,duration=(end-start)//32))
    return result

async def prerecorded(settings, file, size, spans):
    """Return final segments with original meeting offsets and provider speaker labels."""
    temp=Session('final',settings.provider);temp.audio_ms=size//32;temp.spans=spans
    if not size: return []
    async def content():
        # Stream a standard PCM WAV container without copying the recording.
        yield struct.pack('<4sI4s4sIHHIIHH4sI',b'RIFF',36+size,b'WAVE',b'fmt ',16,1,1,16000,32000,2,16,b'data',size)
        file.seek(0)
        while chunk:=file.read(64*1024): yield chunk
    async with httpx.AsyncClient(timeout=httpx.Timeout(300,connect=10)) as client:
        response=await client.post('https://api.deepgram.com/v1/listen',params=dict(model=settings.model,language=settings.language,punctuate='true',smart_format='true',diarize_model='latest',utterances='true'),headers={'Authorization':'Token '+settings.deepgram_key,'Content-Type':'audio/wav','Content-Length':str(size+44)},content=content())
        response.raise_for_status(); payload=response.json()
    return await parse_final(payload,temp)

async def parse_final(payload,temp):
    results=payload['results']; alt=results['channels'][0]['alternatives'][0]
    # Prefer utterance boundaries; split further on speaker changes and long pauses.
    units=results.get('utterances') or [alt]
    def span_index(t):
        from bisect import bisect_right
        return bisect_right(boundaries,round(t*1000))-1
    boundaries=[s['stream_start'] for s in temp.spans]
    for unit in units:
        words=unit.get('words') or []
        if not words:
            text=unit.get('transcript','').strip()
            if text: await temp.transcript(text,True,float(unit.get('start',0)),float(unit.get('end',temp.audio_ms/1000)),unit.get('confidence'),unit.get('speaker'))
            continue
        group=[]
        async def flush():
            if group:
                phrase=' '.join(w.get('punctuated_word') or w['word'] for w in group).strip()
                if phrase: await temp.transcript(phrase,True,float(group[0]['start']),float(group[-1]['end']),unit.get('confidence'),group[0].get('speaker',unit.get('speaker')))
        for word in words:
            start=float(word['start']);end=float(word['end'])
            if not math.isfinite(start) or not math.isfinite(end) or not 0<=start<=end<=temp.audio_ms/1000+1: raise ValueError('Invalid final word timestamp')
            if group and (word.get('speaker',unit.get('speaker'))!=group[-1].get('speaker',unit.get('speaker')) or span_index(start)!=span_index(float(group[-1]['start'])) or start-float(group[-1]['end'])>.8 or start-float(group[0]['start'])>20):
                await flush();group=[]
            group.append(word)
        await flush()
    if alt.get('transcript','').strip() and not temp.segments: raise ValueError('Final transcript parsing failed')
    return temp.segments
