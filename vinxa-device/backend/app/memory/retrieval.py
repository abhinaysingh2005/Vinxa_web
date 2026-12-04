"""Open-domain retrieval over raw speech and PDF text. Optional CPU semantic model."""
import math
import re
import threading
from difflib import SequenceMatcher
import unicodedata
from collections import Counter
from uuid import uuid4
from datetime import datetime, timezone
from pathlib import PurePath
from ..intelligence.refinement import build_refinement

STOP=set('a an the is are was were be been to of in on at for from with and or it its i we you they he she my our your what which who when where how why did do does have has had can could would should about me us tell please'.split())

def tokens(text):
    return [w for w in re.findall(r'\w+',text.casefold()) if w not in STOP and len(w)>1]

def split_text(text, limit=850, overlap=120):
    text=' '.join(text.split())
    if not text: return
    start=0
    while start<len(text):
        end=min(start+limit,len(text))
        if end<len(text):
            cut=text.rfind(' ',start+limit//2,end)
            if cut>start: end=cut
        yield text[start:end].strip()
        if end==len(text): break
        start=max(start+1,end-overlap)


def parse_pdf(data, filename):
    import fitz
    if len(data)>10*1024*1024: raise ValueError('PDF exceeds 10 MB')
    pages=[]
    with fitz.open(stream=data,filetype='pdf') as doc:
        if doc.needs_pass: raise ValueError('Password-protected PDFs are not supported')
        if len(doc)>100: raise ValueError('Maximum 100 pages per PDF')
        for i,p in enumerate(doc):
            text=p.get_text()[:100000]
            for j,chunk in enumerate(split_text(text)):
                pages.append({'page':i+1,'index':j,'text':chunk})
                if len(pages)>2000: raise ValueError('PDF contains too much extractable text')
    if not pages: raise ValueError('No extractable PDF text; scanned PDFs need OCR outside Vinxa')
    return {'id':str(uuid4()),'name':PurePath(filename.replace('\\','/')).name[:180], 'created_at':datetime.now(timezone.utc).isoformat(),'chunks':pages}


def _clean(text):
    return ' '.join(unicodedata.normalize('NFKC', str(text)).casefold().split())


def _stem(word):
    # Lightweight inflection normalization; never changes evidence text.
    if len(word)>5 and word.endswith('ies'): return word[:-3]+'y'
    if len(word)>5 and word.endswith('ing'): return word[:-3].rstrip('e')
    if len(word)>4 and word.endswith('ed'): return word[:-2].rstrip('e')
    if len(word)>4 and word.endswith('s') and not word.endswith('ss'): return word[:-1]
    if len(word)>4 and word.endswith('e'): return word[:-1]
    return word


def search_tokens(text):
    words=tokens(_clean(text))
    return set(words)|{_stem(w) for w in words}


def _question_only(segments):
    return bool(segments) and all(s['text'].strip().endswith('?') or re.match(r'^(?:(?:hey|okay|ok)\s+(?:assistant|vinxa|vinca)\b|(?:what|which|who|when|where|why|how)\s+(?:is|are|was|were|did|do|does|can|could|should|will|would)\b)',s['text'].strip(),re.I) for s in segments)


def _hints(snapshot, segments):
    """Index correction proposals and evidence-linked report labels as search hints only."""
    raw={s['id']:s['text'] for s in segments}
    report=snapshot.get('report') or {}
    hints={s['id']:[] for s in segments}
    corrections={}
    try:
        _, valid=build_refinement({'corrections':(report.get('refinement') or {}).get('corrections',[])},segments)
        for c in valid:
            hints[c['segment_id']].append(c['replacement'])
            corrections.setdefault(c['segment_id'],[]).append(c)
    except (ValueError,TypeError,KeyError): pass
    # Never index AI answers, recommendations, or generated questions as historical facts.
    findings=[report.get('summary') or {}]+list(report.get('action_items') or [])+list(report.get('open_questions') or [])
    for section in report.get('sections') or []:
        findings.extend(section.get('items') or [])
    for finding in findings:
        ev=finding.get('evidence') or []
        if not ev or not all(isinstance(e.get('quote'),str) and e['quote'].strip() and _clean(e['quote']) in _clean(raw.get(e.get('segment_id'),'')) for e in ev): continue
        label=' '.join(str(finding.get(k) or '') for k in ('description','assignee','deadline'))[:240]
        for e in ev: hints[e['segment_id']].append(label)
    return hints,corrections


def sources(snapshots, docs):
    for s in snapshots:
        info=s['session']
        if info['provider']=='mock' or info['status'] not in ('complete','error'): continue
        segs=[x for x in s['segments'] if x['text'].strip()]
        hints,corrections=_hints(s,segs)
        group=[]; size=0; index=0
        def make(group,index):
            first=group[0]; last=group[-1]
            ids=[x['id'] for x in group]
            hint=' '.join(dict.fromkeys(h for sid in ids for h in hints.get(sid,[])))[:600]
            edits=[c for sid in ids for c in corrections.get(sid,[])][:6]
            return {'id':f"session:{info['id']}:{first['id']}", 'kind':'session','source_id':info['id'], 'title':(s.get('report') or {}).get('title') or 'Recorded conversation','date':info['created_at'],'start_ms':first['start_ms'],'end_ms':last['end_ms'],'segment_ids':ids, 'text':' '.join(x['text'] for x in group), 'search_hint':hint,'correction_proposals':edits,'chunk_index':index,'question_only':_question_only(group)}
        for seg in segs:
            if group and size+len(seg['text'])>850:
                yield make(group,index); index+=1
                # Small overlap preserves a project name across adjacent excerpt boundaries.
                tail=[]; tail_size=0
                for prev in reversed(group[1:]):
                    if tail_size+len(prev['text'])>220: break
                    tail.insert(0,prev); tail_size+=len(prev['text'])+1
                group=tail; size=tail_size
            group.append(seg); size+=len(seg['text'])+1
        if group: yield make(group,index)
    for d in docs:
        for chunk in d['chunks']:
            yield {'id':f"document:{d['id']}:{chunk['page']}:{chunk['index']}",'kind':'document','source_id':d['id'],'title':d['name'],'date':d['created_at'],'page':chunk['page'],'chunk_index':chunk['index'],'text':chunk['text']}


def _skeleton(word):
    return re.sub(r'(.)\1+',r'\1',re.sub('[aeiouy]','',word))


def _compounds(text):
    words=re.findall(r'[^\W\d_]+',_clean(text))
    return {a+b for a,b in zip(words,words[1:]) if 5<=len(a+b)<=22 and len(a)>=2 and len(b)>=2}


def _fuzzy_terms(query, vocab):
    """Conservative typo candidates, not automatic substitution. No numeric/short-name guesses."""
    q=list(sorted(query))[:80]
    buckets={}
    for w in vocab:
        if len(w)>=4 and w.isalpha(): buckets.setdefault(len(w),[]).append(w)
    variants={}
    for term in q:
        if len(term)<4 or not term.isalpha(): continue
        candidates=[]
        for n in range(max(4,len(term)-2),len(term)+3):
            for word in buckets.get(n,[]):
                if word==term or word[0]!=term[0]: continue
                # Avoid quadratic comparisons for very large unrelated vocabularies.
                if not (set(term)&set(word)): continue
                score=SequenceMatcher(None,term,word,autojunk=False).ratio()
                if score>=(.80 if len(term)<=5 else .78): candidates.append((score,word))
                elif len(_skeleton(term))>=3 and _skeleton(term)==_skeleton(word) and score>=.60: candidates.append((.68,word))
        if candidates: variants[term]={word:score for score,word in sorted(candidates,reverse=True)[:3]}
    return variants


class Retriever:
    def __init__(self, semantic=False, store=None):
        self.semantic=semantic; self.store=store; self.model=None; self.cache={}; self.lock=threading.RLock()

    def clear(self):
        with self.lock: self.cache.clear()

    def search(self, question, chunks, k=6):
        chunks=list(chunks)
        if not chunks: return [], 'empty'
        q=search_tokens(question)
        body=[search_tokens(c['text']) for c in chunks]
        # Speech recognizers sometimes split names into two words. Match joined forms only
        # against actual query/source words, not arbitrary fuzzy word combinations.
        raw_vocab=set().union(*body)
        q |= _compounds(question)&raw_vocab
        for c,b in zip(chunks,body): b.update(_compounds(c['text'])&q)
        hints=[search_tokens(c.get('search_hint','')) for c in chunks]
        titles=[search_tokens(c.get('title','')) for c in chunks]
        vocab=set().union(*body,*hints,*titles)
        variants=_fuzzy_terms(q,vocab)
        df=Counter(t for doc in body for t in doc)
        weight={t:math.log(1+len(chunks)/(1+df[t])) for t in q}
        total=sum(weight.values()) or 1
        raw=[]; evidence=[]; direct=[]
        for b,h,t in zip(body,hints,titles):
            exact=q&b
            fuzzy={w:max((v for alias,v in variants.get(w,{}).items() if alias in b),default=0) for w in q-exact}
            fuzzy={w:v for w,v in fuzzy.items() if v}
            hint=q&h-b; title=q&t-b-h
            score=sum(weight[w] for w in exact)+sum(.50*weight[w]*v for w,v in fuzzy.items())+sum(.30*weight[w] for w in hint-fuzzy.keys())+sum(.16*weight[w] for w in title-fuzzy.keys())
            raw.append(score/total)
            direct.append((sum(weight[w] for w in exact)+sum(.50*weight[w]*v for w,v in fuzzy.items()))/total)
            evidence.append({'exact_terms':sorted(exact),'fuzzy_matches':{w:sorted(a for a in variants[w] if a in b) for w in fuzzy},'hint_terms':sorted(hint),'title_terms':sorted(title)})
        # Associate topic anchors across chunks of the same session/document. Only boost chunks with their own content match.
        source_terms={}
        for i,c in enumerate(chunks):
            group=(c.get('kind'),c.get('source_id',c['id']))
            source_terms.setdefault(group,set()).update((q&body[i])|set(evidence[i]['fuzzy_matches']))
        scores=[]
        for i,c in enumerate(chunks):
            anchor=source_terms[(c.get('kind'),c.get('source_id',c['id']))]
            extra=sum(weight[w] for w in anchor-body[i])/total
            score=raw[i]+.30*extra if direct[i]>0 else raw[i]*.55
            if c.get('question_only'): score*=.12
            scores.append(score)
        method='hybrid-lexical-fuzzy'
        if self.semantic:
            try:
                with self.lock:
                    if self.model is None:
                        from fastembed import TextEmbedding
                        self.model=TextEmbedding(model_name='BAAI/bge-small-en-v1.5', threads=2)
                    keys=[(c['id'],c['text']) for c in chunks]
                    allowed=set(keys); self.cache={key:v for key,v in self.cache.items() if key in allowed}
                    missing=list(dict.fromkeys(key for key in keys if key not in self.cache))
                    if missing and self.store:
                        import numpy as np
                        hashes={key:self.store.vector_key(*key) for key in missing}
                        saved=self.store.get_vectors(list(hashes.values()))
                        self.cache.update({key:np.asarray(saved[digest],dtype=np.float32) for key,digest in hashes.items() if digest in saved})
                        missing=[key for key in missing if key not in self.cache]
                    if missing:
                        self.cache.update(zip(missing,self.model.passage_embed([key[1] for key in missing])))
                        if self.store:
                            meta={(c['id'],c['text']):c for c in chunks}
                            self.store.put_vectors([(self.store.vector_key(*key),meta[key]['kind'],meta[key]['source_id'],self.cache[key]) for key in missing])
                    query=next(iter(self.model.query_embed(question)))
                    semantic=[float(query @ self.cache[key]) for key in keys]
                scores=[(.60*max(0,v)+.40*l if v>=.50 or l>0 else 0)*(.18 if c.get('question_only') else 1) for v,l,c in zip(semantic,scores,chunks)]
                method='hybrid-bge'
            except Exception:
                method='hybrid-lexical-fuzzy-fallback'
        ranked=sorted(range(len(chunks)),key=lambda i:(scores[i],direct[i]),reverse=True)
        # Suppress heavily overlapping chunks, but keep distinct evidence from the same session.
        selected=[]
        question_count=0
        for i in ranked:
            if scores[i]<=0: break
            if chunks[i].get('question_only') and question_count>=1: continue
            ids=set(chunks[i].get('segment_ids',[]))
            if ids and any(ids<=set(chunks[j].get('segment_ids',[])) for j in selected): continue
            selected.append(i)
            question_count+=bool(chunks[i].get('question_only'))
            if len(selected)>=k: break
        # Reserve one slot for adjacent context if a strong hit exists but its neighbor carries missing context.
        if selected and len(selected)<k:
            anchor=selected[0]; c=chunks[anchor]
            if scores[anchor]>.10 and c.get('kind')=='session':
                neighbors=[i for i,d in enumerate(chunks) if i not in selected and d.get('source_id')==c.get('source_id') and abs(d.get('chunk_index',-99)-c.get('chunk_index',0))==1 and not d.get('question_only')]
                if neighbors:
                    i=max(neighbors,key=lambda j:scores[j]); selected.append(i); evidence[i]['neighbor_context']=True
        result=[]
        for i in selected:
            c={key:value for key,value in chunks[i].items() if key not in ('search_hint','question_only')}
            result.append(dict(c,score=round(scores[i],3),match=evidence[i]))
        return result,method
