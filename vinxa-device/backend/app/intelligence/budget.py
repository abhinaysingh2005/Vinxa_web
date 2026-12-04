"""Single-process, quota-aware Groq scheduler. No prompt content is logged."""
import asyncio
import json
import math
import re
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from contextvars import ContextVar
from email.utils import parsedate_to_datetime
import httpx

purpose = ContextVar('groq_purpose', default='final')
PRIORITY = {'voice': 0, 'memory': 0, 'final': 1, 'refinement': 2, 'background': 3}
OUTPUT = {'voice': 800, 'memory': 1000, 'final': 2200, 'refinement': 900, 'background': 450}

@asynccontextmanager
async def request_purpose(name):
    token = purpose.set(name)
    try: yield
    finally: purpose.reset(token)

class BudgetUnavailable(RuntimeError):
    def __init__(self, seconds, message='AI request deferred to protect the token budget'):
        self.seconds=max(0, math.ceil(seconds)); super().__init__(message)


def duration(value):
    if not value: return None
    try:
        number=float(value)
        return max(0., number) if math.isfinite(number) else None
    except (ValueError,TypeError): pass
    parts=re.findall(r'(\d+(?:\.\d+)?)(ms|s|m|h|d)',value)
    if parts and ''.join(n+u for n,u in parts)==value:
        return sum(float(n)*{'ms':.001,'s':1,'m':60,'h':3600,'d':86400}[u] for n,u in parts)
    try: return max(0.,parsedate_to_datetime(value).timestamp()-time.time())
    except (ValueError,TypeError,OverflowError): return None


def estimate(payload):
    # Conservative heuristic, not the provider tokenizer. Include reserved completion.
    return math.ceil(len(json.dumps(payload['messages'],ensure_ascii=False).encode('utf-8'))/3.5)+payload['max_completion_tokens']+64

class Budget:
    def __init__(self, tpm=0, reserve=2500, final_wait=75, voice_wait=12, clock=time.monotonic):
        self.tpm=max(0,tpm); self.reserve=max(0,reserve); self.final_wait=final_wait; self.voice_wait=voice_wait; self.clock=clock
        self.windows=defaultdict(deque); self.headers={}; self.blocked_until=0.; self.last_429=None
        self.counts=defaultdict(lambda: defaultdict(int)); self.waiters=[]; self.sequence=0; self.active=False; self.changed=asyncio.Event()

    def wake(self):
        self.changed.set(); self.changed=asyncio.Event()

    def spent(self, model):
        now=self.clock(); window=self.windows[model]
        while window and now-window[0][0]>=60: window.popleft()
        return sum(x[1] for x in window)

    def delay(self, model, amount, kind):
        now=self.clock(); delay=max(0.,self.blocked_until-now)
        if self.tpm:
            limit=self.tpm-(self.reserve if kind in ('background','refinement') else 0)
            if amount>limit: return float('inf')
            if self.spent(model)+amount>limit:
                remaining=self.spent(model)
                for stamp,cost in self.windows[model]:
                    remaining-=cost
                    if remaining+amount<=limit:
                        delay=max(delay,stamp+60-now); break
        # Header-based daily exhaustion is authoritative while reset is known.
        hdr=self.headers.get(model,{})
        if hdr.get('remaining_requests')==0:
            delay=max(delay,hdr.get('request_reset_at',now)-now)
        if kind in ('background','refinement') and hdr.get('remaining_tokens',amount+self.reserve)<amount+self.reserve:
            delay=max(delay,hdr.get('token_reset_at',now)-now)
        return max(0.,delay)

    @asynccontextmanager
    async def slot(self, model, amount, kind):
        wait=0 if kind in ('background','refinement') else (self.voice_wait if kind in ('voice','memory') else self.final_wait)
        deadline=self.clock()+wait
        self.sequence+=1; ticket=(PRIORITY.get(kind,1),self.sequence,model,amount,kind); self.waiters.append(ticket)
        acquired=False
        try:
            while True:
                delay=self.delay(model,amount,kind)
                eligible=[t for t in self.waiters if self.delay(t[2],t[3],t[4])<=0]
                if not self.active and eligible and ticket==min(eligible):
                    self.active=True; acquired=True; self.waiters.remove(ticket); break
                if kind in ('background','refinement') or not math.isfinite(delay) or self.clock()>=deadline or delay>deadline-self.clock():
                    self.counts[model]['deferred']+=1
                    raise BudgetUnavailable(delay if math.isfinite(delay) else 0,'AI budget cannot fit this request' if not math.isfinite(delay) else 'AI temporarily rate limited or budget reserved')
                event=self.changed
                try: await asyncio.wait_for(event.wait(),timeout=min(max(.05,delay if delay else .5),max(.05,deadline-self.clock())))
                except asyncio.TimeoutError: pass
            yield
        finally:
            if ticket in self.waiters: self.waiters.remove(ticket)
            if acquired: self.active=False
            self.wake()

    def observe(self, model, response, estimated):
        now=self.clock(); stats=self.counts[model]; stats['requests']+=1
        info={}
        for key,header in [('remaining_requests','x-ratelimit-remaining-requests'),('remaining_tokens','x-ratelimit-remaining-tokens'),('limit_requests','x-ratelimit-limit-requests'),('limit_tokens','x-ratelimit-limit-tokens')]:
            try: info[key]=max(0,int(response.headers[header]))
            except (KeyError,ValueError): pass
        for key,header in [('request_reset_at','x-ratelimit-reset-requests'),('token_reset_at','x-ratelimit-reset-tokens')]:
            value=duration(response.headers.get(header))
            if value is not None: info[key]=now+value
        if info: self.headers[model]=info
        if response.status_code==429:
            stats['rate_limits']+=1
            delay=duration(response.headers.get('retry-after'))
            if delay is None: delay=60.
            self.blocked_until=max(self.blocked_until,now+max(1.,delay)); self.last_429=model
            return
        usage={}
        if response.is_success:
            try: usage=response.json().get('usage') or {}
            except ValueError: pass
        def count(k):
            v=usage.get(k); return v if isinstance(v,int) and v>=0 else 0
        actual=count('total_tokens') or count('prompt_tokens')+count('completion_tokens')
        stats['prompt_tokens']+=count('prompt_tokens'); stats['completion_tokens']+=count('completion_tokens')
        stats['reported_total_tokens']+=actual
        if not actual: stats['estimated_unreported_tokens']+=estimated
        self.windows[model].append((now,actual or estimated))

    def snapshot(self):
        now=self.clock(); result={}
        for model in sorted(set(self.counts)|set(self.headers)|set(self.windows)):
            hdr=self.headers.get(model,{})
            result[model]={**dict(self.counts[model]),'local_tokens_last_minute':self.spent(model),**{k:v for k,v in hdr.items() if not k.endswith('_at')},**{k.replace('_at','_seconds'):max(0,math.ceil(v-now)) for k,v in hdr.items() if k.endswith('_at')}}
        return {'models':result,'local_tpm_per_model':self.tpm,'background_reserve':self.reserve,'cooldown_seconds':max(0,math.ceil(self.blocked_until-now)),'last_429_model':self.last_429,'queued_requests':len(self.waiters),'in_flight':self.active,'scope':'This backend process only; provider headers are last observed, not live account totals.'}

    async def post(self, client, url, headers, payload, kind):
        model=payload['model']; amount=estimate(payload)
        for attempt in range(3):
            async with self.slot(model,amount,kind):
                try: response=await client.post(url,headers=headers,json=payload)
                except asyncio.CancelledError:
                    # A cancelled client request may already have consumed provider tokens.
                    self.counts[model]['requests']+=1;self.counts[model]['cancelled']+=1
                    self.windows[model].append((self.clock(),amount));self.counts[model]['estimated_unreported_tokens']+=amount
                    raise
                except (httpx.TimeoutException,httpx.NetworkError):
                    self.counts[model]['requests']+=1; self.counts[model]['connection_errors']+=1
                    self.windows[model].append((self.clock(),amount)); self.counts[model]['estimated_unreported_tokens']+=amount
                    if attempt==2 or kind=='background': raise
                    response=None
                else:
                    self.observe(model,response,amount)
                    if response.is_success: return response
                    if response.status_code not in (429,500,502,503,504) or attempt==2 or kind=='background': response.raise_for_status()
                    if response.status_code==429:
                        # One bounded retry, only after the provider cooldown.
                        # Long waits are surfaced to the user, never bypassed with a model switch.
                        remaining=max(0.,self.blocked_until-self.clock())
                        allowed=self.final_wait if kind=='final' else self.voice_wait if kind in ('voice','memory') else 0
                        if attempt or remaining>allowed: response.raise_for_status()
            await asyncio.sleep(.5*2**attempt)
