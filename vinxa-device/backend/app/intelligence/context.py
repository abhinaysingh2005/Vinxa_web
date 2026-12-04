"""Bound context with original evidence intact. No domain/query templates."""
import re
from collections import Counter

STOP=set('what is the a an of to for in on and or it we i our you do did does can could would should about with how tell me please hey assistant vinxa'.split())

def compact(s):
    return {k:s[k] for k in ('id','text','speaker','start_ms','end_ms') if k in s and s[k] is not None}

def words(text): return set(re.findall(r'\w+',text.casefold()))-STOP

def select_context(segments, question, max_chars=5200, recent_chars=2600):
    """Recent speech plus relevant older excerpts; preserve chronological order."""
    if not segments: return []
    cost=lambda s: len(s['text'].encode('utf-8'))+100
    chosen=set(); spent=0
    for i in range(len(segments)-1,-1,-1):
        c=cost(segments[i])
        if spent+c>recent_chars: break
        chosen.add(i); spent+=c
    q=words(question); docs=[words(s['text']) for s in segments]; df=Counter(t for doc in docs for t in doc)
    # Prioritize matches for rarer words; nearby older segments help restore context.
    ranked=sorted((i for i in range(len(segments)) if i not in chosen),key=lambda i:(sum(1/df[w] for w in q&docs[i]),i),reverse=True)
    for i in ranked:
        if not q&docs[i]: continue
        for j in (i,i-1,i+1):
            if 0<=j<len(segments) and j not in chosen and spent+cost(segments[j])<=max_chars:
                chosen.add(j); spent+=cost(segments[j])
    # If there are no matching terms, cover earlier discussion with remaining capacity.
    for i in range(len(segments)-1,-1,-1):
        if i not in chosen and spent+cost(segments[i])<=max_chars:
            chosen.add(i);spent+=cost(segments[i])
    return [compact(segments[i]) for i in sorted(chosen)]


def batches(segments, max_chars):
    """Split whole segments, preserving the original IDs and wording."""
    group=[]; size=0
    for s in segments:
        cost=len(s['text'].encode('utf-8'))+80
        if group and size+cost>max_chars:
            yield group; group=[];size=0
        group.append(s);size+=cost
    if group:yield group
