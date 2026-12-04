# Stage 5.1 — Quota-aware voice intelligence (v0.5.1)

## Upgrade (Windows)

Stop the device simulator and backend. Back up your project, including `.env`, `data`, and `models`. Extract the archive and overwrite source files in the existing project directory. Preserve `.venv`, `.env`, `data`, and `models`. No new packages or API keys are needed if Stage 5 already runs. Keep your working Deepgram and Groq keys. Use the virtual environment and run `python -m pytest -q`, then start the backend with `python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000`. Hard-refresh the dashboard. Check `/health` for version 0.5.1. Start the simulator in the second terminal using `python -m device.simulator.main --voice`.

## What changed

- A shared, single-process Groq scheduler prioritizes voice/memory questions, then final reports, then optional work. Background/refinement requests are deferred when the service is busy or the configured budget is insufficient. It cannot interrupt a request already in flight.
- Records actual provider-reported token usage where available; estimates usage for requests that lack token metrics. Reads rate-limit headers and respects `Retry-After` on 429. A 429 imposes a conservative service-wide local cooldown. At most one 429 retry within the bounded wait allowance (75 s for a final report, 12 s for voice/memory); long cooldowns fail safely and allow manual retry. No switching models to bypass quota. Transport/5xx retries are bounded.
- Default local token budget is 7000 estimated/reported tokens per rolling minute **per model**. Optional work reserves 2500 tokens within each model's local budget. Actual organization limits may be lower or shared, other programs may use the same quota, and this scheduler cannot guarantee avoidance of 429. Metrics and cooldown state reset on backend restart; restart does not reset provider limits. Inspect your actual account at https://console.groq.com/settings/limits.
- Direct questions and final reports use the existing GROQ_MODEL. Optional short transcript refinement and background observations use the configurable GROQ_FAST_MODEL (default GPT-OSS 20B). Set it to your existing model if unavailable. Fallback is blank by default and only used for 404/503 (not 429). GPT-OSS uses low reasoning effort and per-task completion caps. These are quality/latency tradeoffs that require live testing.
- Background observations are off unless proactive speech is enabled or `VINXA_BACKGROUND_VISUAL=true`. `VINXA_LIVE_INSIGHTS=true` is required for both. Analysis checks for new speech, uses bounded excerpts of new finalized segments, and runs no more often than every 90 seconds by default. Existing voice controls are unchanged. Proactive speech also has its existing quiet-period and 90-second speech cooldown. Suggestions are optional, not guaranteed.
- Live question context selects recent and keyword-relevant older raw excerpts, plus a small window of previous Q&A. Memory retrieval limits the number and total size of retrieved passages. Exact supported memory answers are cached in process for up to 120 seconds, keyed by question and retrieved content; session/document deletion clears the cache. No extra LLM rolling-summary calls.
- Final reports process transcript batches (default 4500 approximate UTF-8 bytes including segment overhead). Short single-batch recordings can receive optional correction; longer recordings skip that extra call. Long reports merge chronological evidence-validated batches locally. If a later batch fails, completed batches are stored in a partial report and Retry analysis resumes from matching, revalidated checkpoints. On successful completion checkpoints are removed. If the first batch fails, transcript remains available. Original audio-to-text pipeline and raw transcript remain unchanged. Chronological batching does not fully reconcile changed decisions across batches, and a single unusually huge segment can still exceed the request budget.
- `/api/usage` and the dashboard show requests, 429s, deferrals, actual reported tokens, estimated unreported tokens, remaining provider headers, and cooldown. No API keys or transcript text are shown in usage metrics. This is not account-wide billing/usage monitoring; the provider's own console is authoritative.

## Optional .env settings

Existing .env files do not need replacement. Defaults apply when variables are absent:

```dotenv
GROQ_FAST_MODEL=openai/gpt-oss-20b
GROQ_FALLBACK_MODEL=
VINXA_GROQ_TPM=7000
VINXA_GROQ_RESERVE=2500
VINXA_REFINEMENT_MAX_CHARS=1500
VINXA_REPORT_BATCH_CHARS=4500
VINXA_LIVE_INSIGHTS=true
VINXA_BACKGROUND_VISUAL=false
VINXA_INSIGHT_INTERVAL=90
```

Adjust TPM/reserve only to fit actual account limits. Set refinement max chars to 0 to disable optional refinement. Reducing report batch chars limits individual request size, but increases number of calls. Increasing it can create oversized requests. Do not repeatedly click retry during cooldown or change API keys to bypass limits.

## Local acceptance checks

1. Open http://127.0.0.1:8000/api/usage and dashboard. Start a meeting; say a few sentences without addressing the assistant. With background visual and proactive off, verify no periodic Groq requests. Audio continues.
2. Ask: "Hey assistant, what do you think of our plan?" Listen for a response. Usage should update. For historical questions, routing and RAG can still require two calls; a repeated identical retrieval may use the cache.
3. Say "Hey assistant, enable proactive suggestions" and provide several sentences with an unresolved issue. Allow at least 90 seconds between analyses, and natural pauses. If quota is low optional work can be deferred. Say "Hey assistant, only speak when asked" to disable proactive speech.
4. Say "Hey assistant, end the meeting". Watch the final report and usage. Long meetings may take longer while the scheduler waits for quota; do not manually repeat the request while processing.
5. If a previous report failed, select it and click Retry analysis after cooldown ends. No re-recording. If a long report partially succeeded, coverage shows completed/total batches; retry resumes from stored validated checkpoints.
6. If real 429s persist, compare provider headers and your actual limits. A day-level quota may require waiting for the reset; this app cannot create additional quota. Do not intentionally exhaust live API credits to test errors; the automated suite simulates 429s.

## Limitations

Local-only single-user console; no changes to actual hardware, TTS, VAD or wakeword pipeline. Real Groq requests, model permissions, token use and response quality still need verification on the user's laptop. Bounded context may omit relevant speech; raw recording and final transcript remain available. Full semantic rolling summary and cross-batch global decision reconciliation are deferred, as is true acoustic echo cancellation. No guarantee of quota-free operation.

Official reference: https://console.groq.com/docs/rate-limits ; https://console.groq.com/docs/reasoning
