# VinxaDevice Stage 8 — Reliable audio (v0.8.0)

## Upgrade from Stage 7

Stop both terminals, back up the project, then overlay this release on the existing repository. Preserve `.env`, `.venv`, `models/`, and `data/` (including pending audio). No new dependency, SQL migration, model download, or API key is required. Keep the existing Supabase connection and Deepgram/Groq credentials. Start the backend using `python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000`, then start `python -m device.simulator.main --voice`. Run `python -m pytest -q` before the live test. Health should report stage 8, version 0.8.0, `audio_recovery_supported: true` and `final_asr_available: true` with Deepgram. Those flags advertise support, not successful provider calls.

Reliability is enabled by default for the Deepgram simulator (`TRANSCRIPTION_PROVIDER=deepgram`). Add `VINXA_RELIABLE_AUDIO=true` explicitly to the existing `.env` if desired. Setting it false returns to the legacy live-only protocol for new meetings. The mock transport remains unchanged. Restart both processes when changing this setting. Recover pending audio using the new version even if the option is disabled.

## Architecture

1. The backend creates and durably stores a session ID before acknowledging arming. Idle wake audio is not uploaded or spooled.
2. SpeechGate retains the same 16 kHz mono PCM16 format, pre-roll and silence gating. Each gated audio frame is written to a local disk spool before it is queued for live delivery. Spans retain original meeting offsets. The spool is limited to one hour of *gated* audio (115.2 MB). Audio is flushed at utterance boundaries and orderly shutdown.
3. The bounded live queue is independent of capture. If the gateway or provider fails, the client continues recording locally, discards stale live-queue entries, and reconnects with bounded exponential backoff. It resumes the original session ID and begins streaming at the next fresh speech span, not by replaying old commands. If the connection returns mid-utterance, that utterance may be absent from the live transcript but is retained in the final audio.
4. When recording ends, the client closes the live connection and uploads the complete spool in bounded chunks over the authenticated device WebSocket. The dashboard can briefly show `Awaiting buffered audio` while the connection changes; this is not a lost meeting. The server validates byte counts and span offsets. It passes the temporary file to Deepgram's prerecorded `/v1/listen` endpoint as a streamed WAV container with punctuation, smart formatting, utterances and `diarize_model=latest`. The original live stream still handles interactive commands and TTS.
5. The backend maps final word timestamps to the original speech spans, groups by speaker and timing, preserves the live transcript separately, and saves the new final transcript. Final ASR is a second recognition pass, not an LLM rewrite; it may still be wrong. Final reports and historical memory use the final transcript. Live insight evidence remains linked to original live segments. Speaker numbers may differ between the live and final passes or across live reconnections.
6. Only after durable final transcript persistence does the backend acknowledge completion. Stage 7 report scheduling is reused; report completion may occur later. The simulator removes its local spool only after the matching completion acknowledgement. Repeated final delivery after a successful commit returns the same session ID and does not schedule another report.

## Local acceptance tests (with consent)

A. Normal meeting: start the voice simulator, say `Hey assistant`, then speak a short project update. Ask a factual question, wait for the spoken answer, and say `Hey assistant, end the meeting`. Check the dashboard's `Final cloud transcription completed` indicator, expandable original live transcript, final report, and subsequent memory search. No new audio spool should remain after successful completion.

B. Simulate the failure of the local gateway (preferred first test with Supabase): arm a fresh meeting while online. State `Project Phoenix will use PostgreSQL.` Stop **Terminal 1 only** with Ctrl+C; leave the simulator running. State `During the outage, we decided to deploy on Railway. Nisha will configure backups by Friday.` Restart Terminal 1 with the usual command. Wait until the simulator prints `Live connection restored`, then speak a fresh sentence after a pause. End the meeting by voice. Verify one session ID, final transcript containing the outage statement, and the report. While offline, live AI and TTS do not work. This test requires the real cloud providers to be available after restart. A Wi-Fi test is also possible, but both Deepgram and Supabase may become unavailable at the same time; retry when connectivity returns.

C. Manual recovery: if final ASR or upload fails, the device keeps the spool. Stop the running simulator before recovery, leave the backend running, and execute:

```powershell
python -m device.simulator.main --list-buffered
python -m device.simulator.main --recover-audio YOUR_SESSION_ID
```

Use the real ID listed by the first command; keep the original `VINXA_DEVICE_ID`, server URL and token. If recording must end while offline, try the local Vosk phrase `Hey assistant, end the meeting`; it is best effort. Ctrl+C can stop the simulator; if it cannot finalize, use the recovery command after reconnection. Do not launch recovery while that device's live simulator is connected. Unfinished audio is never automatically uploaded on a future startup; manual recovery requires your intent.

## Privacy, costs and boundaries

- The spool directory is `data/audio_spool/<session-id>/` by default. Raw audio is unencrypted on the device filesystem; use a protected local disk and obtain recording consent. Temporary server audio is not written to Supabase and is closed after upload processing. Deepgram receives audio for both live and final passes, subject to its service and data-handling settings. Final ASR adds provider consumption and end-of-meeting processing latency.
- Successful uploads delete the local spool, but interrupted spools remain until successful recovery or manual deletion. The dashboard deletion operation removes the database record and embeddings, not an offline device's local spool. Stop the simulator and delete the matching spool directory separately if you want to abandon it. A deleted session cannot be recreated via the recovery endpoint.
- This is not a continuous raw meeting recorder: it saves VAD-selected audio, not idle audio, gated silence, or speech lost during half-duplex TTS playback. VAD misses, OS capture overflow, disk failures, abrupt power loss and speech during playback cannot be reconstructed. A capture error is marked in the spool and reported in the final session where possible. There is no full acoustic echo cancellation or offline LLM. Arming initially requires a reachable backend; this release does not start a new cloud session fully offline.
- The backend is still single-process/single-organization; it uses temporary server disk and a bounded upload, not a resumable chunk-offset protocol or a distributed ASR queue. An interrupted upload restarts from the beginning. Live reconnection does not retroactively deliver AI answers for missed speech. If the cloud final ASR returns an error or no speech for nonempty audio, the spool remains recoverable; no partial final report is silently substituted. Database schema stays compatible because new session metadata is stored in the existing JSON payload.
- Automated tests use simulated recognition, fake AI, SQLite and a real local WebSocket transport; they do not validate microphone acoustics, live Deepgram, Supabase network outages, or Raspberry Pi hardware. Test those on the actual device. The existing Stage 7 production security and deployment restrictions still apply.

Provider references: https://developers.deepgram.com/docs/pre-recorded-audio and https://developers.deepgram.com/docs/diarization/ .
