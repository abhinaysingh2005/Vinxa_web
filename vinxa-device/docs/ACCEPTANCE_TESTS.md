# Stage 1 acceptance checklist

## Verified in the build environment

- Unit tests for VAD pre-roll, silence hangover, stop and invalid frame length; real WebRTC VAD rejects silent frames.
- FastAPI WebSocket tests for authorization, device/session state, interim/final transcript events, silence timestamp mapping, reconnect snapshot, no-speech session and invalid frame handling.
- HTTP dashboard asset availability.

## Must verify on your laptop

- [ ] Install dependencies successfully in your Windows Python environment.
- [ ] Open browser console and run `--demo`: two mock finalized segments, complete status.
- [ ] List microphones; run actual mic simulator in mock mode; observe VAD transitions and stop.
- [ ] Configure Deepgram; speak a known sentence and confirm real partial/final transcript.
- [ ] Pause for 5 seconds, then speak again; verify timestamps include the gap.
- [ ] Stop mid-utterance and verify final words appear.
- [ ] Export transcript and inspect it.
- [ ] Try a 10–30 minute consented session; measure latency and reliability.

## Hardware day (later stage)

- [ ] Confirm kit, microphone driver and compatible power supply.
- [ ] Integrate physical button and LED; validate consent/arming behavior.
- [ ] Connect to deployed backend over Wi-Fi and WSS.
- [ ] Test from phone browser with laptop disconnected from device.

Do not claim actual recognition accuracy, latency, hardware operation or production readiness until measured.

Additional build checks: 10 automated tests passed, including a fake-socket test of the Deepgram adapter's interim/final result parsing and close-stream behavior. A separate real local Uvicorn + simulator WebSocket smoke test passed: two mock segments at 0 and 3 seconds, 2 seconds of streamed audio, completed session. JavaScript syntax and Python compilation checks passed. No live Deepgram API, physical microphone, or rendered browser UI was tested in this environment.
