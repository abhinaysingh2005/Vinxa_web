import asyncio
import anyio
import hmac
import hashlib
import secrets
import time
import tempfile
from contextlib import asynccontextmanager
import json
import logging
from pathlib import Path
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, HTTPException, UploadFile, File, Request
from fastapi.responses import FileResponse, JSONResponse, HTMLResponse, RedirectResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware
from urllib.parse import urlsplit
from fastapi.staticfiles import StaticFiles
from .config import Settings
from .sessions import Session
from .transcription import make_transcriber
from .final_audio import prerecorded, validate_spans
from .intelligence.engine import GroqEngine, PartialReportError
from .intelligence.budget import Budget, BudgetUnavailable
from .memory.store import Store
from .memory.retrieval import Retriever, sources, parse_pdf
from .memory.answers import answer_question
from .live import LiveAssistant
from pydantic import BaseModel, Field

class AskRequest(BaseModel):
    question: str = Field(min_length=1,max_length=2000)
    kind: str = Field(default="all", pattern="^(all|session|document)$")
    exclude_session_id: str | None = Field(default=None,max_length=80)

log = logging.getLogger('vinxa')
STATIC = Path(__file__).parent / 'static'


def create_app(settings=None, provider_factory=make_transcriber, intelligence_engine=None, final_transcriber=prerecorded):
    settings = settings or Settings()
    production=getattr(settings,'production',False)
    password=getattr(settings,'admin_password','')
    hosts=getattr(settings,'allowed_hosts',['localhost','127.0.0.1','[::1]','testserver'])
    if production and (len(password)<16 or len(settings.device_token)<32 or settings.device_token=='local-development-token' or '*' in hosts or not getattr(settings,'db_url','')):
        raise ValueError('Production requires PostgreSQL, explicit hosts, a strong admin password and a strong device token')
    secret=secrets.token_bytes(32)
    def cookie_valid(value):
        try:
            expiry,signature=value.split('.',1)
            return int(expiry)>time.time() and hmac.compare_digest(signature,hmac.new(secret,expiry.encode(),hashlib.sha256).hexdigest())
        except (ValueError,AttributeError): return False
    @asynccontextmanager
    async def lifespan(app):
        for session in sessions.values():
            if session.status=='complete' and session.analysis_status in ('processing','queued','waiting'):
                await schedule_analysis(session)
                if session.analysis_status!='processing': await persist(session)
        try: yield
        finally:
            for task in list(jobs): task.cancel()
            await asyncio.gather(*list(jobs),return_exceptions=True)
    app = FastAPI(title='VinxaDevice — Adaptive Intelligence', version='0.8.0', lifespan=lifespan, docs_url=None if production else '/docs', redoc_url=None if production else '/redoc', openapi_url=None if production else '/openapi.json')
    app.add_middleware(TrustedHostMiddleware,allowed_hosts=hosts)
    @app.middleware('http')
    async def same_origin(request, call_next):
        origin=request.headers.get('origin')
        if origin and urlsplit(origin).netloc != request.headers.get('host'):
            return JSONResponse({'detail':'Cross-origin requests are disabled'},status_code=403)
        if password and request.url.path!='/login' and not cookie_valid(request.cookies.get('vinxa_admin','')):
            if request.url.path.startswith('/api/') or request.url.path=='/health':
                return JSONResponse({'detail':'Sign in required'},status_code=401)
            return RedirectResponse('/login',status_code=303)
        response=await call_next(request)
        if password: response.headers['Cache-Control']='no-store'
        return response
    @app.get('/login',response_class=HTMLResponse)
    async def login_page():
        return HTMLResponse('<!doctype html><html><meta charset="utf-8"><title>Vinxa sign in</title><body style="font:18px system-ui;max-width:420px;margin:12vh auto;padding:20px"><h1>Vinxa</h1><form method="post"><label>Admin password <input type="password" name="password" required autofocus></label><button>Sign in</button></form></body></html>',headers={'Cache-Control':'no-store'})
    login_failures=[]
    @app.post('/login')
    async def login(request: Request):
        now=time.monotonic(); login_failures[:]=[t for t in login_failures if now-t<60]
        if len(login_failures)>=10: raise HTTPException(429,'Too many sign-in attempts; retry later')
        form=await request.form()
        if not password or not hmac.compare_digest(str(form.get('password','')).encode(),password.encode()):
            login_failures.append(now); raise HTTPException(401,'Invalid credentials')
        expiry=str(int(time.time())+28800)
        response=RedirectResponse('/',status_code=303)
        response.set_cookie('vinxa_admin',expiry+'.'+hmac.new(secret,expiry.encode(),hashlib.sha256).hexdigest(),httponly=True,secure=production,samesite='strict',max_age=28800)
        return response
    @app.post('/api/logout')
    async def logout():
        response=JSONResponse({'ok':True});response.delete_cookie('vinxa_admin');return response
    engine = intelligence_engine or (GroqEngine(settings.groq_key, settings.groq_model, budget=Budget(getattr(settings,'groq_tpm',7000),getattr(settings,'groq_reserve',2500)), fast_model=getattr(settings,'groq_fast_model',''), fallback_model=getattr(settings,'groq_fallback_model',''), refinement_max_chars=getattr(settings,'refinement_max_chars',1500), batch_chars=getattr(settings,'report_batch_chars',4500)) if getattr(settings, 'groq_key', '') else None)
    jobs = set()
    store = Store(getattr(settings, 'db_path', ':memory:'), getattr(settings, 'db_url', ''))
    retriever = Retriever(getattr(settings, 'semantic_search', False), store=store)
    sessions = {}
    for snap in sorted(store.all('session'), key=lambda x: x['session']['created_at']):
        i=snap['session']
        session=Session(i['device_id'],i['provider'],id=i['id'],created_at=i['created_at'],ended_at=i['ended_at'],status=i['status'],audio_ms=i['audio_ms'],error=i['error'],segments=snap['segments'],report=snap.get('report'),analysis_status=i['analysis_status'],analysis_error=snap.get('analysis_error'),revision=snap.get('revision',0),voice_turns=snap.get('voice_turns',[]),live_insights=snap.get('live_insights',[]),reliable_audio=i.get('reliable_audio',False),final_audio_done=i.get('final_audio_done',False),live_segments=snap.get('live_segments',[]),final_audio_error=i.get('final_audio_error'),audio_warning=i.get('audio_warning'))
        if session.reliable_audio and not session.final_audio_done and session.status not in ('complete','error'):
            session.status='awaiting_audio'
        session.spans=snap.get('spans',[])
        sessions[session.id]=session

    persisting = set()
    deleting = set()
    async def persist(session, strict=False):
        persisting.add(session.id)
        try:
            await asyncio.to_thread(store.put,'session',session.id,session.snapshot())
        except Exception as exc:
            log.warning('Session persistence failed: %s', type(exc).__name__)
            session.analysis_error='Storage write failed; export transcript before restarting.'
            if strict: raise
            session.publish(dict(type='analysis.updated',session=session.info(),report=session.report,analysis_error=session.analysis_error))
        finally:
            persisting.discard(session.id)

    devices = set()
    app.mount('/static', StaticFiles(directory=STATIC), name='static')

    @app.get('/')
    async def index():
        return FileResponse(STATIC / 'dashboard' / 'index.html')

    @app.get('/legacy')
    async def legacy_console():
        return FileResponse(STATIC / 'index.html')

    @app.get('/health')
    async def health():
        return {'status': 'ok', 'provider': settings.provider, 'connected_devices': len(devices),
                'storage': store.kind, 'stage': 8, 'version': '0.8.0', 'semantic_search_requested': retriever.semantic, 'voice_mode_available': settings.provider!='mock', 'intelligence_mode': 'adaptive', 'intelligence_configured': engine is not None, 'audio_recovery_supported': settings.provider!='mock', 'final_asr_available': settings.provider!='mock'}

    @app.get('/api/usage')
    async def api_usage():
        budget=getattr(engine,'budget',None)
        return {'configured':budget is not None, **(budget.snapshot() if budget else {})}

    @app.get('/api/sessions')
    async def list_sessions():
        return [s.info() for s in reversed(list(sessions.values()))]

    @app.get('/api/sessions/{session_id}')
    async def session_details(session_id: str):
        if session_id not in sessions:
            raise HTTPException(404, 'Session not found')
        return sessions[session_id].snapshot()

    @app.delete('/api/sessions/{session_id}')
    async def delete_session(session_id: str):
        session=sessions.get(session_id)
        if not session: raise HTTPException(404,'Session not found')
        if session.status not in ('complete','error','awaiting_audio') or session.analysis_status=='processing' or session_id in persisting or session_id in deleting:
            raise HTTPException(409,'Stop recording and finish analysis before deleting')
        deleting.add(session_id)
        try:
            await asyncio.to_thread(store.delete,'session',session_id)
            sessions.pop(session_id,None)
        finally:
            deleting.discard(session_id)
        await asyncio.to_thread(retriever.clear)
        if hasattr(engine,'memory_answer_cache'): engine.memory_answer_cache.clear()
        return {'deleted':True}

    @app.get('/api/documents')
    async def documents():
        docs=await asyncio.to_thread(store.all,'document')
        return [{k:v for k,v in d.items() if k!='chunks'} | {'chunk_count':len(d['chunks'])} for d in docs]

    @app.post('/api/documents',status_code=201)
    async def upload_document(file: UploadFile=File(...)):
        try:
            data=await file.read(10*1024*1024+1)
            if not (file.filename or '').lower().endswith('.pdf'): raise ValueError('Upload a PDF file')
            doc=await asyncio.to_thread(parse_pdf,data,file.filename)
        except Exception as exc:
            raise HTTPException(400,str(exc) if isinstance(exc,ValueError) else 'Could not parse PDF') from None
        finally: await file.close()
        await asyncio.to_thread(store.put,'document',doc['id'],doc)
        return {'id':doc['id'],'name':doc['name'],'chunk_count':len(doc['chunks'])}

    @app.delete('/api/documents/{document_id}')
    async def delete_document(document_id: str):
        if not await asyncio.to_thread(store.delete,'document',document_id): raise HTTPException(404,'Document not found')
        await asyncio.to_thread(retriever.clear)
        if hasattr(engine,'memory_answer_cache'): engine.memory_answer_cache.clear()
        return {'deleted':True}

    @app.post('/api/memory/ask')
    async def ask_memory(req: AskRequest):
        return await search_memory(req)

    @app.post('/api/memory/search')
    async def inspect_memory(req: AskRequest):
        # Local diagnostics: no Groq request, useful when memory misses or quota is low.
        return await search_memory(req, search_only=True)

    async def search_memory(req: AskRequest, current_session_id=None, search_only=False):
        if not req.question.strip(): raise HTTPException(400,'Enter a question')
        snaps=[s.snapshot() for s in sessions.values() if s.id!=req.exclude_session_id]
        docs=await asyncio.to_thread(store.all,'document')
        chunks=[c for c in sources(snaps,docs) if req.kind=='all' or c['kind']==req.kind]
        matches,method=await asyncio.to_thread(retriever.search,req.question,chunks,8)
        historical_candidates=len(matches)
        if current_session_id and current_session_id in sessions:
            # Build temporary current-conversation excerpts without changing the stored session status.
            snapshot=sessions[current_session_id].snapshot()
            snapshot['session']=dict(snapshot['session'],status='complete')
            # A question-only live excerpt is not an answer. Do not let repeated
            # wake-word requests displace historical evidence in the payload.
            live_chunks=[dict(c,title='Current conversation') for c in sources([snapshot],[]) if not c.get('question_only')]
            current_matches,_=await asyncio.to_thread(retriever.search,req.question,live_chunks,3)
            if not current_matches: current_matches=live_chunks[-2:]
            # Interleave current and historical evidence so neither exhausts the payload budget.
            from itertools import zip_longest
            matches=[m for pair in zip_longest(current_matches,matches) for m in pair if m is not None]
        # Keep the strongest complete excerpts, rather than uploading all matches.
        selected=[]; used=0
        for match in matches:
            size=len(match['text'].encode('utf-8'))+len(match['title'].encode('utf-8'))+len(json.dumps(match.get('correction_proposals',[]),ensure_ascii=False).encode('utf-8'))+180
            if used+size<=5600:
                selected.append(match);used+=size
        matches=selected
        diagnostics={'eligible_sessions':len({c['source_id'] for c in chunks if c['kind']=='session'}),
                     'eligible_documents':len({c['source_id'] for c in chunks if c['kind']=='document'}),
                     'eligible_chunks':len(chunks),'historical_candidates':historical_candidates,
                     'selected_chunks':len(matches),'estimated_source_bytes':used,
                     'source_byte_limit':5600,'semantic_requested':retriever.semantic,
                     'semantic_used':method=='hybrid-bge',
                     'note':'Scores are retrieval ranks, not confidence that a claim is true. Correction proposals and report labels are search hints, not evidence.'}
        if search_only:
            return {'sources':matches,'retrieval_method':method,'diagnostics':diagnostics}
        try:
            result=await answer_question(engine,req.question,matches)
        except Exception as exc:
            import httpx
            log.warning('Memory answer generation failed: %s',type(exc).__name__)
            limited=isinstance(exc,BudgetUnavailable) or (isinstance(exc,httpx.HTTPStatusError) and exc.response.status_code==429)
            result={'answer':('The AI service is temporarily rate limited. Relevant sources are available; please ask again later.' if limited else 'Answer generation failed or citations were invalid. Review the retrieved excerpts below.'),'status':'insufficient_information','citations':[]}
        live_documents={d['id'] for d in await asyncio.to_thread(store.all,'document')}
        if any(c['source_id'] not in (sessions if c['kind']=='session' else live_documents) for c in matches):
            if hasattr(engine,'memory_answer_cache'): engine.memory_answer_cache.clear()
            return {'answer':'Stored sources changed during the query. Please retry.','status':'insufficient_information','citations':[],'sources':[],'retrieval_method':method}
        return dict(result,retrieval_method=method,sources=matches,diagnostics=diagnostics)

    def update_analysis(session, status, error=None, publish=True):
        session.analysis_status = status
        session.analysis_error = error
        if publish: session.publish(dict(type='analysis.updated', session=session.info(), report=session.report, analysis_error=error))

    report_lock=asyncio.Lock()
    async def analyze(session):
        try:
            async def checkpoint(report):
                session.report=report
                await persist(session, strict=True)
                session.publish(dict(type='analysis.updated',session=session.info(),report=session.report,analysis_error=None))
            async with report_lock:
                session.report = await engine.analyze(list(session.segments), checkpoint=session.report, on_checkpoint=checkpoint) if isinstance(engine,GroqEngine) else await engine.analyze(list(session.segments))
            update_analysis(session, 'ready', publish=False)
        except Exception as exc:
            from .intelligence.recovery import validation_details
            import httpx
            from pydantic import ValidationError
            log.warning('Intelligence failed: %s', type(exc).__name__)
            if isinstance(exc,PartialReportError):
                session.report=exc.report; exc=exc.cause
            if isinstance(exc,BudgetUnavailable):
                reason=f'{exc}. '+(f'Estimated retry delay: {exc.seconds}s.' if exc.seconds else 'Review the configured local token budget.')
            elif isinstance(exc, (ValidationError, ValueError)):
                log.warning('Validation details: %s', validation_details(exc))
                reason = 'AI report failed validation after recovery, or transcript exceeds the analysis limit.'
            elif isinstance(exc, httpx.HTTPStatusError):
                code = exc.response.status_code
                if code==429:
                    budget=getattr(engine,'budget',None); cooldown=budget.snapshot()['cooldown_seconds'] if budget else 0
                    reason=f'Groq HTTP 429: rate limit reached. '+(f'Provider cooldown: about {cooldown}s. ' if cooldown else '')+'Check Groq Limits / AI usage before retrying.'
                else: reason=f'Groq returned HTTP {code}. Check quota or model access.'
            elif isinstance(exc, httpx.RequestError):
                reason = 'Groq connection failed or timed out.'
            else:
                reason = 'Analysis could not complete.'
            if (session.report or {}).get('coverage',{}).get('complete') is False: reason+=' Partial notes saved; retry resumes completed batches.'
            update_analysis(session, 'error', reason + ' Transcript is preserved; retry analysis when ready.', publish=False)
        finally:
            with anyio.CancelScope(shield=True):
                await persist(session)
            session.publish(dict(type='analysis.updated',session=session.info(),report=session.report,analysis_error=session.analysis_error))

    async def schedule_analysis(session):
        if session.provider == 'mock' or not session.segments:
            update_analysis(session, 'skipped', 'Mock or empty transcript: no AI analysis performed.')
        elif engine is None:
            update_analysis(session, 'disabled', 'Configure GROQ_API_KEY and restart the backend.')
        else:
            update_analysis(session, 'processing')
            # Durable intent: persist before the worker can call the provider.
            try:
                await persist(session, strict=True)
            except Exception:
                update_analysis(session,'error','Could not save report job. Retry when storage is available.')
                return
            task = asyncio.create_task(analyze(session))
            jobs.add(task)
            task.add_done_callback(jobs.discard)

    @app.post('/api/sessions/{session_id}/analyze', status_code=202)
    async def retry_analysis(session_id: str):
        session = sessions.get(session_id)
        if not session:
            raise HTTPException(404, 'Session not found')
        if session.status != 'complete' or session.analysis_status == 'processing' or session_id in persisting or session_id in deleting:
            raise HTTPException(409, 'Session must be complete and not already analyzing')
        await schedule_analysis(session)
        if session.analysis_status != "processing": await persist(session)
        return session.info()

    @app.websocket('/ws/dashboard/{session_id}')
    async def dashboard(ws: WebSocket, session_id: str):
        if password and not cookie_valid(ws.cookies.get('vinxa_admin','')):
            await ws.close(code=4401); return
        if ws.headers.get('origin') and urlsplit(ws.headers['origin']).netloc != ws.headers.get('host'):
            await ws.close(code=4403)
            return
        session = sessions.get(session_id)
        if not session:
            await ws.close(code=4404)
            return
        await ws.accept()
        queue = session.subscribe()
        async def send_events():
            while True:
                await ws.send_json(await queue.get())
        async def receive_disconnect():
            while True:
                msg = await ws.receive()
                if msg['type'] == 'websocket.disconnect':
                    return
        tasks = [asyncio.create_task(send_events()), asyncio.create_task(receive_disconnect())]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in tasks:
                task.cancel()
            session.subscribers.discard(queue)
            with anyio.CancelScope(shield=True):
                await asyncio.gather(*tasks, return_exceptions=True)

    @app.websocket('/ws/device/{device_id}')
    async def device(ws: WebSocket, device_id: str):
        supplied = ws.headers.get('authorization', '')
        expected = 'Bearer ' + settings.device_token
        if not hmac.compare_digest(supplied.encode(), expected.encode()):
            await ws.close(code=4401)
            return
        if device_id in devices:
            await ws.close(code=4409)
            return
        await ws.accept()
        devices.add(device_id)
        session = None
        provider = None
        assistant = None
        live_tasks = []
        upload = None
        received = 0
        expected_size = 0
        final_spans = []
        stream_base = 0
        incomplete_audio=False
        send_lock = asyncio.Lock()
        async def send(event):
            async with send_lock: await ws.send_json(event)
        async def cancel_live():
            for task in live_tasks: task.cancel()
            await asyncio.gather(*live_tasks,return_exceptions=True)
            live_tasks.clear()
        async def voice_memory(question, sid, combined=False):
            return await search_memory(AskRequest(question=question,exclude_session_id=sid), sid if combined else None)
        try:
            await send({'type': 'device.connected', 'provider': settings.provider})
            while True:
                msg = await ws.receive()
                if msg['type'] == 'websocket.disconnect':
                    break
                if msg.get('bytes') is not None:
                    data = msg['bytes']
                    if upload is not None:
                        if not data or len(data)>65536 or received+len(data)>expected_size: raise ValueError('Invalid final audio chunk')
                        upload.write(data);received+=len(data);continue
                    if not session or session.status != 'recording' or not provider:
                        raise ValueError('Audio requires an active speech span')
                    if len(data) != 640:
                        raise ValueError('Audio frame must contain 640 bytes')
                    if session.audio_ms >= 3600000:
                        raise ValueError('Session audio limit reached')
                    session.add_audio(data)
                    await provider.send_audio(data)
                    continue
                event = json.loads(msg.get('text') or '{}')
                if not isinstance(event, dict):
                    raise ValueError('Control message must be an object')
                kind = event.get('type')
                if kind == 'session.arm':
                    if session and session.status not in ('complete', 'error'):
                        raise ValueError('Session already active')
                    # Legacy clients may send mode/template. Neither restricts analysis.
                    session = Session(device_id, settings.provider)
                    sessions[session.id] = session
                    provider = None
                    session.reliable_audio=event.get('reliable_audio') is True and settings.provider!='mock'
                    if session.reliable_audio: await persist(session,strict=True)
                    await send({'type': 'session.armed', 'session_id': session.id})
                    if event.get('voice') is True and settings.provider!='mock':
                        assistant=LiveAssistant(session,engine,settings,send,voice_memory)
                        live_tasks.extend([asyncio.create_task(assistant.run()),asyncio.create_task(assistant.run_insights())])
                elif kind in ('session.resume','session.final_audio'):
                    if session is not None: raise ValueError('Open a new connection for recovery')
                    candidate=sessions.get(event.get('session_id'))
                    if not candidate or candidate.device_id!=device_id or not candidate.reliable_audio or candidate.id in deleting:
                        raise ValueError('Recoverable session not found')
                    if candidate.final_audio_done:
                        if kind!='session.final_audio': raise ValueError('Session already finalized')
                        await send({'type':'audio.accepted','already_complete':True})
                        await send({'type':'session.complete','session_id':candidate.id});continue
                    if candidate.status not in ('awaiting_audio','error'):
                        raise ValueError('Session is still active')
                    session=candidate
                    if kind=='session.resume':
                        stream_base=session.audio_ms/1000
                        session.set_status('armed')
                        if event.get('voice') is True and settings.provider!='mock':
                            assistant=LiveAssistant(session,engine,settings,send,voice_memory)
                            assistant.cursor=len(session.segments);assistant.last_count=len(session.segments);assistant.insight_count=len(session.segments)
                            for turn in session.voice_turns:
                                action=turn.get('action')
                                if action in ('mute','unmute'): assistant.muted=action=='mute'
                                if action in ('proactive_on','proactive_off'): assistant.proactive=action=='proactive_on' and getattr(settings,'live_insights',True)
                            live_tasks.extend([asyncio.create_task(assistant.run()),asyncio.create_task(assistant.run_insights())])
                        await send({'type':'session.resumed','session_id':session.id})
                    else:
                        expected_size=event.get('size');final_spans=validate_spans(expected_size,event.get('spans'))
                        incomplete_audio=event.get('incomplete') is True
                        upload=tempfile.TemporaryFile();received=0
                        session.set_status('processing')
                        await send({'type':'audio.accepted'})
                elif kind=='audio.commit':
                    if upload is None or received!=expected_size: raise ValueError('Final audio upload incomplete')
                    await cancel_live()
                    try:
                        upload.seek(0)
                        segments=await final_transcriber(settings,upload,expected_size,final_spans)
                        if expected_size and not segments: raise ValueError('Final ASR returned no speech; retaining buffered audio')
                    except Exception:
                        session.final_audio_error='Final transcription unavailable; device retains audio for recovery.'
                        raise
                    finally:
                        upload.close();upload=None
                    old_audio_ms,old_spans=session.audio_ms,session.spans
                    session.live_segments=list(session.segments)
                    session.segments=segments;session.spans=final_spans;session.audio_ms=expected_size//32
                    session.final_audio_error=None;session.final_audio_done=True
                    session.audio_warning='Microphone capture reported an interruption; report covers only captured audio.' if incomplete_audio else None
                    session.set_status('complete')
                    try: await persist(session,strict=True)
                    except Exception:
                        session.final_audio_done=False;session.segments=session.live_segments;session.audio_ms=old_audio_ms;session.spans=old_spans;session.set_status('awaiting_audio');raise
                    session.publish(session.snapshot())
                    await schedule_analysis(session)
                    if session.analysis_status!='processing': await persist(session)
                    await send({'type':'session.complete','session_id':session.id})
                elif kind == 'speech.started':
                    if not session or session.status != 'armed':
                        raise ValueError('Session must be armed')
                    session.begin_span(event.get('start_ms'))
                    if provider is None:
                        async def emit(text,final,start,end,confidence,speaker=None):
                            await session.transcript(text,final,start+stream_base,end+stream_base,confidence,speaker)
                        provider = provider_factory(settings, emit)
                        await provider.open()
                    session.set_status('recording')
                elif kind == 'speech.ended':
                    if not session or session.status != 'recording':
                        raise ValueError('No active speech')
                    await provider.end_utterance()
                    session.set_status('armed')
                elif kind == 'session.stop':
                    if not session or session.status not in ('armed', 'recording'):
                        raise ValueError('No active session')
                    if session.reliable_audio: raise ValueError('Reliable session requires final audio upload')
                    await cancel_live()
                    session.set_status('processing')
                    if provider:
                        await provider.finish()
                        provider = None
                    session.set_status('complete')
                    await persist(session, strict=True)
                    await schedule_analysis(session)
                    if session.analysis_status != 'processing': await persist(session)
                    await send({'type': 'session.complete', 'session_id': session.id})
                else:
                    raise ValueError('Unknown control event')
        except WebSocketDisconnect:
            pass
        except Exception as exc:
            # Avoid exposing provider credentials, raw audio, or transcript in logs.
            log.warning('Device session failed: %s', type(exc).__name__)
            reason = str(exc) if isinstance(exc, ValueError) else 'Audio or transcription service failed. Check backend configuration and connectivity.'
            if session and session.status not in ('complete', 'error'):
                session.set_status('awaiting_audio' if session.reliable_audio else 'error', reason)
            try:
                await send({'type': 'error', 'message': reason})
                await ws.close(code=1011)
            except Exception:
                pass
        finally:
            # Finish cleanup even if ASGI cancels the connection task. Release the
            # device reservation only after saving recovery state.
            try:
                with anyio.CancelScope(shield=True):
                    await cancel_live()
                    if provider:
                        try:
                            await provider.abort()
                        except Exception:
                            log.warning('Provider cleanup failed')
                    if upload is not None: upload.close()
                    if session and session.status not in ('complete', 'error','awaiting_audio'):
                        session.set_status('awaiting_audio' if session.reliable_audio else 'error', 'Live connection ended; awaiting final buffered audio.' if session.reliable_audio else 'Device disconnected before session completed.')
                    if session and session.status in ('error','awaiting_audio'): await persist(session)
            finally:
                devices.discard(device_id)
    return app

app = create_app()
