# VinxaDevice — Stage 8 (v0.8.0)

**Latest upgrade:** [Stage 8 reliable audio, automatic reconnection and final cloud ASR](docs/STAGE8.md). Preserve `.env`, `.venv`, `data/`, and `models/`. Supabase schema and existing credentials are unchanged. The earlier release notes below are historical.

# VinxaDevice — Stage 6 (v0.6.0)

**Latest upgrade:** [Stage 6 React companion workspace guide](docs/STAGE6.md). Preserve your existing `.env`, `.venv`, `data/` and `models/`. Open the new dashboard at http://127.0.0.1:8000/; the old console is available at `/legacy`. The sections below document previous stages for reference.

# VinxaDevice — Stage 5 (v0.5.0)

**Latest upgrade:** [Stage 5 reliability and voice participation guide](docs/STAGE5.md). Preserve existing `.env`, `.venv`, `data/` and `models/`. Start with the guide above; the earlier documentation below is retained for reference.

# VinxaDevice — Stage 3 (v0.3.0) | VinxaMemory

**Voice to Action.** This release adds persistent sessions and source-grounded memory search over conversations and PDFs to the open-domain adaptive engine. It is a local development prototype, not the finished hackathon product.

## Stage 3 upgrade and testing

See [docs/STAGE3.md](docs/STAGE3.md) first for upgrade steps, persistence, RAG, optional semantic search and optional Supabase. Preserve your existing `.env` and `.venv` when upgrading. Prior notes are in [docs/STAGE2.md](docs/STAGE2.md).

## What is implemented

- Laptop microphone capture (16 kHz mono PCM), WebRTC VAD, 400 ms pre-roll, 1 s silence hangover.
- Explicit arming and stopping from the simulator terminal; speech automatically starts audio streaming after arming. Silence pauses streaming, not the session.
- FastAPI device gateway with token authentication, session state, audio validation and browser event WebSockets.
- Deepgram live transcription adapter (interim/final text, keepalive, graceful finalization). External service integration is implemented but not live-tested in the build environment.
- Mock provider for deterministic transport tests. It does not recognize speech.
- Responsive browser console: status, interim/final transcript, timestamped history and text export.
- Completed sessions and reports are stored in SQLite by default, or optional Supabase PostgreSQL. No raw audio files are retained by the server.
- Memory query API and UI, text-based PDF upload, source excerpts with timestamps/page numbers, deletion, optional CPU BGE hybrid retrieval.
- WAV replay through real VAD, synthetic mock transport demo and automated tests.

## Quick start (Windows PowerShell)

Install Python 3.11 or 3.12 from python.org if needed. Open the extracted `vinxa-device` folder in VS Code, then open a PowerShell terminal there. The folder containing this README is the repository root.

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
Copy-Item .env.example .env
```

You do not need to activate the virtual environment; these commands avoid PowerShell execution-policy issues. On macOS/Linux use `python3 -m venv .venv`, `.venv/bin/python` in place of `.\.venv\Scripts\python.exe`, and `cp .env.example .env`. Linux may require the PortAudio runtime package (`libportaudio2` on Debian/Ubuntu).

### Terminal 1 — start backend

```powershell
.\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000/ in your browser. `/health` reports provider and connection status. The backend serves the console directly; no Node/npm install is required for this release.

### Terminal 2 — test transport first (no API key or microphone needed)

Open a second terminal in the same folder.

```powershell
.\.venv\Scripts\python.exe -m device.simulator.main --demo
```

Expected: two synthetic speech bursts; the dashboard displays two clearly marked `[MOCK]` finalized segments, at 00:00 and 00:03, and ends in Complete. This tests real local WebSocket transport, not speech recognition or microphone capture.

### Terminal 2 — test your actual microphone (still mock mode)

```powershell
.\.venv\Scripts\python.exe -m device.simulator.main --list-devices
.\.venv\Scripts\python.exe -m device.simulator.main
```

Press Enter to arm after obtaining consent. Speak, pause, and speak again. The console should alternate between Armed and Recording. Press Enter again to stop and finalize. Mock text will not match your speech. If needed, select an input index with `--input-device 1` (replace 1 with your actual index). `--auto-arm` skips the first Enter prompt, but consent is still required.

### Enable real speech recognition

1. Create a Deepgram account at https://console.deepgram.com/ and obtain an API key. Verify quota and model access.
2. Edit `.env` (never share or commit the key):

```dotenv
TRANSCRIPTION_PROVIDER=deepgram
DEEPGRAM_API_KEY=your_actual_key_here
DEEPGRAM_MODEL=nova-3
DEEPGRAM_LANGUAGE=en
```

3. Stop the backend with Ctrl+C and restart it using the same Terminal 1 command.
4. Run the normal microphone simulator (not `--demo`). Arm, speak, pause, speak again, then press Enter to stop. Real interim and final text should appear. If your account/model/language combination is unsupported, adjust `.env` based on Deepgram's documentation.

Provider reference: https://developers.deepgram.com/reference/speech-to-text/listen-streaming . Real provider credentials and microphone hardware are not available in the build environment, so this is the required next acceptance test.

## Optional: replay a recording

Use a consented recording in mono, 16 kHz, signed 16-bit PCM WAV. With FFmpeg installed, convert using `ffmpeg -i input.wav -ar 16000 -ac 1 -c:a pcm_s16le input16.wav`. Then run:

```powershell
.\.venv\Scripts\python.exe -m device.simulator.main --wav input16.wav
```

## Run tests

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

## Troubleshooting

| Symptom | What to check |
|---|---|
| `py` not found | Install Python or use `python -m venv .venv`. |
| No microphone or PortAudio error | Enable Windows Settings > Privacy & security > Microphone access for desktop apps; use `--list-devices`. |
| Invalid sample rate | Select another input device or configure its Windows audio format. This release requires a 16 kHz-capable input; automatic resampling is not yet implemented. |
| Dashboard offline | Verify Terminal 1 is running and http://127.0.0.1:8000/health responds. |
| Only mock text | Set `TRANSCRIPTION_PROVIDER=deepgram` in `.env` and restart backend. |
| No speech detected | Check mic selection, speak close to the microphone, and verify input level. VAD sensitivity may need tuning for your room. |
| Provider fails | Verify key, account quota, model/language and network access. No live provider fallback is enabled. |
| Stop before final transcript | Use Enter, not Ctrl+C, for graceful finalization. |

## Repository map

```text
backend/app/          FastAPI, session state, transcription, intelligence, memory and browser console
supabase/             Optional private-schema SQL migration
device/core/          Shared protocol, speech gate, WebSocket client
device/simulator/     Microphone, WAV and synthetic demo CLI
tests/                Automated unit and gateway tests
docs/                 Protocol, architecture and next acceptance tests
```

## Scope and limitations

- Local-only prototype: bind to `127.0.0.1`. Browser APIs are unauthenticated and completed sessions are persisted. **Do not expose this server to the internet or use sensitive recordings.** Device token is a shared development secret, not production device provisioning.
- Real transcription sends audio to a third-party service; obtain consent and review provider data policies. Local server does not persist raw audio.
- Network interruption marks the session as failed; reconnect/resume and durable offline audio recovery are not implemented. The microphone queue is bounded and fails explicitly on overflow.
- This release uses a lightweight HTML/CSS/JS console to remove frontend build dependencies during the audio milestone. React/TypeScript migration and the full UI belong to Stage 4.
- Adaptive Groq intelligence is implemented; configure `GROQ_API_KEY` and `GROQ_MODEL` in `.env` and see [Stage 2.2](docs/STAGE2.md). Reports are generated after stopping. SQLite persistence and memory RAG are implemented, with optional Supabase PostgreSQL and BGE integration. Multi-user authentication, pgvector indexing, Raspberry Pi GPIO, ESP32 firmware, deployment and hardware validation remain future stages.
- Confirm pre-hackathon development is allowed before using this code in the event. Confirm the hardware kit before wiring or writing board-specific integration.

## Stage 4 update (voice-first)

See [docs/STAGE4.md](docs/STAGE4.md). Run `python -m device.simulator.main --voice --auto-arm` for audible, wake-prefixed meeting questions and automatic memory lookup. Install the optional offline wake model for `--voice` standby/start/stop. The original manual simulator remains available. The dashboard is optional.

## Stage 5.1 — Quota-aware operation
See [docs/STAGE5.1.md](docs/STAGE5.1.md) for upgrade, usage monitoring, limits and tests.

## Stage 5.2 — Memory retrieval

See [docs/STAGE5.2.md](docs/STAGE5.2.md) for upgrade steps, retrieval diagnostics, optional semantic search and acceptance tests. Existing data is reused without a database migration. Keep your `.env`, `.venv`, `data/` and `models/` when upgrading.

## Stage 7 (v0.7.0)
See [docs/STAGE7.md](docs/STAGE7.md) for persistent embeddings, restart-aware report jobs, local admin authentication and the optional Supabase migration. Start with SQLite; do not expose the local development server publicly.
