# Stage 4 — Voice-first Vinxa v0.4.0

Upgrade Stage 3 files without replacing `.env`, `.venv`, `data/` or local `models/`. Keep a backup. Use Python 3.11 and the existing Deepgram and Groq keys. Stop the old server before upgrading. No new external account is necessary if your Deepgram API key has TTS access and available quota.

## First test: active voice mode (no model download)

In terminal 1: `python -m pip install -r requirements-dev.txt`, then `python -m pytest -q`, then `python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000`.
In terminal 2: `python -m device.simulator.main --voice --auto-arm`.
Obtain consent before enabling recording. The client arms immediately; no Enter is needed. The dashboard may be closed. Talk naturally, then after a pause say **Hey assistant, summarize what we have discussed so far.** Alternatively say **Hey Vinxa** (recognition of the coined name is less reliable). Wait for the audible response and do not speak while it plays. After a response, say a new wake-prefixed question. Ordinary questions between participants do not trigger spoken responses.

Try a historical question: **Hey assistant, what did we decide about hosting for project Atlas?** Record relevant history first. It will call the same RAG retrieval path as the manual dashboard, excluding the current session. For no stored evidence, it should admit that. Try **Hey assistant, what are we overlooking?** and **Hey assistant, end the meeting.** The voice stop command finalizes the recording and triggers the existing final report. Without an offline model, the auto-arm process exits after the first meeting.

Optional dashboard: http://127.0.0.1:8000 shows numbered anonymous speaker labels and the new Live Assistant section. The assistant's audio is produced by the backend and played by the device client, not the browser. Text replies remain visible if TTS fails. `VINXA_TTS_ENABLED=false` disables audio for debugging. `VINXA_LIVE_INSIGHTS=false` disables periodic silent observations. The TTS model can be overridden via `VINXA_TTS_MODEL`.

## Second test: offline standby and voice start/stop

1. Install `python -m pip install -r requirements-voice.txt`.
2. Download the small US English model from the official Vosk model list: https://alphacephei.com/vosk/models (vosk-model-small-en-us-0.15, about 40 MB). Direct link: https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip
3. Extract it under `models/` so the path `models/vosk-model-small-en-us-0.15` contains the model folders (`am`, `conf`, etc.), not another nested folder of the same name.
4. Add to `.env`:
   ```dotenv
   VINXA_WAKE_MODEL=models/vosk-model-small-en-us-0.15
   VINXA_IDLE_WAKE_PHRASE=hey assistant
   ```
5. Run `python -m device.simulator.main --voice` from the project root. The device enters local standby. After consent, say **Hey assistant** and pause. It starts a session. Idle microphone audio is processed locally by Vosk; no idle audio is sent to the backend. Active meeting audio is sent to the cloud for transcription. The start phrase is deliberately not included in the meeting transcript. Say **Hey assistant, end the meeting** to return to local standby. Say the wake phrase again to begin a new meeting. The default phrase is deliberately composed of common English words. Custom idle phrases are experimental; the active command prefix currently accepts Hey/Okay/OK Vinxa or assistant and a few recognition variants.

The initial setup and starting the simulator are manual on the laptop. A future Raspberry Pi system service will start the same runtime at boot. The real hardware must have a microphone, speaker, LED and physical stop/privacy control. A microphone is listening locally even in standby; do not enable standby without consent. Turn off/exit the simulator to disable the microphone completely.

## Supported device commands

- Wake-prefixed general questions, summaries, requests for analysis, comparisons and current-meeting concerns are dynamically routed by Groq.
- Wake-prefixed prior-conversation or document questions automatically invoke VinxaMemory. Recent Q&A is passed to the routing model for follow-ups.
- Stop/end meeting, mute, unmute: deliberately narrow allowlist for safe device control. Example `Hey assistant, mute yourself` and `Hey assistant, unmute yourself`. Mute affects audio replies, not recording. There is no external action execution or voice deletion. These controls require explicit wake prefix. Questions are not constrained by these patterns.
- Periodic silent live suggestions are generated every 30 seconds when at least three new final segments are available. They appear in the dashboard and are stored at session completion. The assistant speaks only when addressed. Ask for its views by voice. Proactive spoken interruptions are not implemented.

## Limitations and failure modes

- Half-duplex audio: playback waits for a quiet span and deliberately suppresses the microphone while TTS is playing (plus a short tail), avoiding self-triggering but missing human speech in that interval. Full echo cancellation, barge-in and interrupting speech with another voice command are not yet implemented. `stop speaking` currently mutes subsequent responses rather than interrupting audio already playing. Ctrl+C stops the simulator; physical stop remains to be implemented.
- Deepgram speaker IDs are inferred and session-local, not actual identities; overlap, noise and speaker misclassification can cause errors. The offline wake word is an ASR heuristic, not a trained custom Vinxa wake word; verify false positives and missed activations.
- A command is processed from finalized speech after a quiet period. There may be delays due to network, LLM, RAG and TTS. Use short requests and pause. The backend supports text fallback if TTS is unavailable. The first release does not stream TTS in chunks.
- The spoken command path does not change arbitrary system settings or perform external actions. Mixed current-and-history requests currently return the stored evidence portion; full combined synthesis is planned. No web access; general answers are unverified model knowledge. Recent context is bounded to 80 finalized segments and 6 prior turns for live questions; the final report still processes the complete transcript within its existing length limit.
- Existing local storage and account restrictions remain. Reports and live replies are saved at session completion, not continuously during crashes. A deleted source may still be quoted in a separate saved session's answer; delete derived sessions as appropriate. The backend is local-development only, not authenticated for public deployment. No physical hardware, live provider credentials, speaker playback, or actual Vosk recognition have been tested in the build environment. Automated tests use provider doubles.
- Use `python -m device.simulator.main --list-devices` to find audio device indices. `--input-device N --output-device N` selects them. USB speakers/headsets may be needed if the laptop driver cannot open simultaneous input and output streams. Speaker audio is 24 kHz mono PCM.

## Primary references
- https://developers.deepgram.com/docs/diarization/
- https://developers.deepgram.com/docs/tts-container
- https://alphacephei.com/vosk/models
