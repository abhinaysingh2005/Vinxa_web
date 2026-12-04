# Stage 6 — Companion workspace (v0.6.0)

The React dashboard replaces the default browser console. The device still starts, records, responds, and ends meetings through its own voice controls. The voice routing fix in v0.5.3 and the existing data format, memory engine, provider settings, quota controls and device protocol are unchanged.

## Upgrade from v0.5.3 on Windows

1. Finish any current meeting, then stop the simulator and backend with Ctrl+C.
2. Back up your existing project. Extract the Stage 6 ZIP into a temporary folder, then copy the contents of its `vinxa-device` folder into your existing project root, replacing matching source files. Do not delete or overwrite `.env`, `.venv`, `data/`, or `models/`. These contain your configuration, environment, saved meetings and downloaded models. Do not copy `.env.example` over your real `.env`.
3. In the existing activated virtual environment, run `python -m pytest -q`. The included suite has 77 tests.
4. Start the backend in terminal 1:
   ```powershell
   python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
   ```
5. Open http://127.0.0.1:8000/ and hard-refresh (`Ctrl+F5`). The version at http://127.0.0.1:8000/health should be `0.6.0`. The previous dashboard remains at http://127.0.0.1:8000/legacy.
6. In terminal 2, start the simulator as before:
   ```powershell
   python -m device.simulator.main --voice
   ```
   Use your configured wake phrase. No new API key, npm, Node.js build, package install or model download is required for the dashboard upgrade itself. Keep your existing Python dependencies and provider/model configuration.

## Dashboard pages

| Page | Function |
| --- | --- |
| Overview | Backend/device connectivity, saved meetings, extracted tasks, indexed documents, recent sessions. |
| Live meeting | Session selection, live WebSocket transcript, speaker labels, interim text, AI replies, tentative observations, adaptive report, retry, text export and deletion. |
| Meeting history | Search loaded transcript text, titles and summaries; filter by session state; reopen meetings. |
| VinxaMemory | Ask questions using existing RAG, inspect retrieval without an LLM call, open cited conversations, upload/delete text-based PDFs. |
| Action center | Read-only report-derived action items, owners, deadlines, open questions and decision-labelled sections; inspect source evidence. |
| Device management | Connection count, configured speech provider, voice control instructions and local setup reference. |
| System monitoring | Backend health, Groq scheduler/cooldown, reported token usage and last-observed provider limits. |

## Acceptance check on your machine

- Confirm your existing meetings appear without re-recording them. Search for an earlier project and open it.
- Say the configured wake phrase in the simulator, speak, and check the Live meeting page for transcript updates. Ask a question about an earlier meeting, e.g. who was assigned the backups in Project Meridian. Compare the answer to the original stored evidence.
- End the meeting through voice. Confirm the new report appears; review extracted items in Action center and export a report.
- In VinxaMemory, ask a question and open its source meeting. Inspect retrieval separately. If desired, upload a permitted small, text-based PDF and ask a question about its contents. Remove only a disposable test document/session if checking deletion.
- Open System monitoring after an AI request. Numbers reflect actual local backend observations; no fake data is included in the running application.
- Resize to a phone-sized browser viewport. Verify that navigation remains accessible.

## Implementation and verification

- React and ReactDOM are bundled locally in `backend/app/static/dashboard/vendor/` (MIT license included). This is a no-build React frontend using native browser APIs and CSS; the installed runtime was React 16.0, chosen because external package downloads were unavailable in the build environment. It is not a Vite/TypeScript app. Modernize the runtime before a public deployment.
- FastAPI serves the assets at the same origin; the existing console is preserved at `/legacy`. No changes to the actual device, audio, LLM routing, retrieval, persistence or quota-management logic.
- The full 77-test Python regression suite passed. JavaScript syntax validation and headless Chromium rendering checks passed for all seven pages, mobile navigation and a populated fixture with transcript, report, assistant reply, history search, action items, memory answer, retrieval diagnostics and usage. Browser tests used local injected test responses because the build environment blocks navigation to local HTTP URLs; actual browser-to-backend interaction on your laptop is still an acceptance step. Python tests exercise real local API and WebSocket behavior with simulated providers.
- The action center is not a task management system: items are report-derived, not editable or synchronized. Device configuration remains in `.env`, not remote settings. No real hardware/battery telemetry is invented. The connection indicator is backend connectivity, not a guarantee of device readiness. Voice operation is independent of the dashboard.
- Saved sessions are still subject to the existing storage semantics. The existing voice command pause/buffering limitation is unchanged. No new cloud deployment, authentication, multi-tenant isolation, or physical hardware support is introduced. Keep the service bound to loopback for now; it is not safe to expose publicly until the security/deployment stage.
