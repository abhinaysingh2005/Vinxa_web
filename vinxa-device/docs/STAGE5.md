# Stage 5 — Voice reliability (v0.5.0)

## Upgrade on Windows

1. Stop the simulator gracefully with “Hey assistant, end the meeting”, then stop Uvicorn. Back up the project. If you cannot stop by voice, interrupt the simulator, but interrupted sessions may not have a completed report.
2. Overlay the contents of the new `vinxa-device` directory onto your existing project. Preserve `.env`, `.venv`, `data/` and `models/` (and any local modifications). Do not copy `.env.example` over `.env`. The package does not contain your data, credentials, or downloaded models. Your custom VAD mode-3 change and safer validation logging are included in this release.
3. Use the existing virtual environment: `python -m pip install -r requirements-dev.txt`. For standby, keep the existing Vosk installation (`python -m pip install -r requirements-voice.txt` if needed).
4. Run `python -m pytest -q` from the repository root.
5. Terminal 1: `python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000`. `/health` should show `stage: 5`, `version: 0.5.0`.
6. Terminal 2: `python -m device.simulator.main --voice` (offline wake model configured) or `python -m device.simulator.main --voice --auto-arm` for an explicitly consented test.
7. In standby say “Hey assistant” to begin. During recording say “Hey assistant, [request]”. End with “Hey assistant, end the meeting”.

## Reliability changes

- Groq calls share a single asynchronous request lock per engine. Transient HTTP 429/500/502/503/504 and connection errors are retried at most twice with bounded backoff. Numeric Retry-After is respected up to eight seconds; longer requested waits fail without retry. This is not quota tracking or a priority scheduler. Persistent failures still require a retry after the service is available.
- Final report, voice route and memory answer validation retry once by regenerating against the original input, with only field/error types as feedback. No schema weakening and no silent acceptance of invalid quotes. If the second response is invalid, the report fails safely and the raw transcript remains available for manual retry. Field paths/error types are logged without raw input or provider secrets. HTTP errors now include status code in the dashboard.
- The gate defaults to WebRTC mode 3, RMS floor 100 (signed 16-bit units), an adaptive non-speech noise estimate, and eight positive frames within a ten-frame window (160 ms positive evidence). It retains the existing pre-roll and silence hangover. This filters low-energy noise and brief triggers; it is not waveform noise cancellation and can suppress quiet speakers. A loud nearby conversation may still trigger recording.
- Playback remains half duplex. A configurable 600 ms post-playback guard reduces residual speaker echo. Human speech during playback and guard is not captured. No real acoustic echo cancellation or barge-in is implemented. Do not rely on this prototype for verbatim capture of overlapping speech.
- Terminal VAD transitions are hidden by default to reduce logging noise. Use `VINXA_VERBOSE_VAD=true` for debugging. This does not disable capture.
- Combined voice questions can retrieve temporary excerpts from the live session as well as stored sessions and PDF excerpts. Sources are separately labeled. The current question itself is not evidence for prior decisions; answers remain constrained to retrieved evidence, and ambiguous questions may need clarification. RAG quality depends on retrieval and the model.
- Proactive spoken suggestions are off by default. Say “Hey assistant, enable proactive suggestions” or set `VINXA_PROACTIVE_VOICE=true` (requires live insights enabled). The device considers only existing evidence-linked observations; it waits for an armed quiet span, at least 2.5 seconds without new finalized text, and a 90-second cooldown. The suggestion is discarded after 60 seconds. Say “Hey assistant, only speak when asked” to turn it off, or “Hey assistant, mute yourself” to mute. Live insights can still be shown on the dashboard. These are explicit supported control phrases, not arbitrary device commands. Spoken questions still require a wake phrase, including follow-ups.

## Optional settings (append to existing .env only if needed)

```dotenv
VINXA_VAD_MODE=3
VINXA_VAD_MIN_RMS=100
VINXA_VAD_NOISE_RATIO=2.0
VINXA_VAD_START_FRAMES=8
VINXA_PLAYBACK_GUARD_SECONDS=0.6
VINXA_VERBOSE_VAD=false
VINXA_PROACTIVE_VOICE=false
VINXA_LIVE_INSIGHTS=true
```

If distant/quiet speech is lost, try `VINXA_VAD_MIN_RMS=60` and/or `VINXA_VAD_MODE=2`. If quiet noise still triggers recording, try a higher RMS floor such as 150 and inspect the actual transcript and streamed duration. Restart the simulator after changing device settings; restart the backend after changing AI settings. Do not assume any numeric threshold fits every microphone.

## Acceptance tests on your laptop

- In an active session, leave the room quiet for 30 seconds. Look at streamed audio duration and transcript, not just terminal logs. Then speak from your normal distance and confirm the start of speech is captured.
- Ask a direct question and listen to the response. Verify the assistant's own speech does not appear in the human transcript. Allow it to finish before speaking again.
- With Project Atlas memory recorded, say “For Atlas, we are considering AWS instead of Railway.” Then ask “Hey assistant, compare our current proposal with what we decided in earlier meetings.” Check current and historical citations.
- Enable proactive suggestions by voice, discuss a genuine open issue, and allow a natural pause. Suggestions are conditional, not guaranteed to occur. Disable them again by voice.
- End the meeting and check the final report. A transient validation failure should be retried automatically. If both attempts fail, the dashboard should retain the transcript and show a specific error. Do not intentionally exhaust paid API quotas to test retries; simulated regression tests cover these cases.

## Remaining work

This remains a local single-user development server, not a secure cloud deployment. Physical hardware, speaker acoustics, latency, live Groq and TTS, and actual noise rejection require testing. Full-duplex interruption, acoustic echo cancellation, wake-free follow-up windows, model quota telemetry, and the React dashboard are not implemented. Backend/voice tests use simulated providers. The existing SQLite / optional Supabase storage and dashboard remain unchanged. Obtain participant consent before recording; no audio uploaded in offline standby. The hardware button, LED, power and autonomous Pi service are still pending.
