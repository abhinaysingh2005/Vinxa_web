# Device protocol v0.2.2

Local endpoint: `ws://127.0.0.1:8000/ws/device/{device_id}`. Send `Authorization: Bearer <DEVICE_TOKEN>` in handshake. Production WSS and device provisioning are later work. One connected client per device ID.

| Direction | Message | Meaning |
|---|---|---|
| server → device | `{"type":"device.connected","provider":"mock"}` | Connection accepted |
| device → server | `{"type":"session.arm"}` | Create a new session |
| server → device | `{"type":"session.armed","session_id":"UUID"}` | Ready to capture speech |
| device → server | `{"type":"speech.started","start_ms":400}` | Start a speech span; timestamp of first buffered frame relative to arm |
| device → server | binary 640-byte frame | 20 ms, mono, 16 kHz, signed 16-bit little-endian PCM |
| device → server | `{"type":"speech.ended"}` | Return to armed state |
| device → server | `{"type":"session.stop"}` | Flush/finalize session |
| server → device | `{"type":"session.complete","session_id":"UUID"}` | Completed |
| server → device | `{"type":"error","message":"..."}` | Failed session; connection closes |

Control messages and binary frames must be ordered. No binary frames outside a speech span. Speech spans must not overlap. Pre-roll is included in start_ms. Stop is accepted while recording or armed. Disconnect before completion marks the session as failed. Audio time is tracked by bytes received; speech span mapping preserves the session timeline even if silent periods are omitted. A provider result spanning multiple speech bursts may cover a gap in the session timeline. No persistent sequence numbers or retransmission are implemented yet.

Dashboard: `GET /api/sessions` discovers sessions; `GET /api/sessions/{id}` returns a snapshot; `/ws/dashboard/{id}` sends snapshot then events (`session.status`, `transcript.partial`, `transcript.final`). Events have a revision counter. Reconnecting obtains a fresh snapshot. Interim text is replaced, not persisted. Final segments have stable IDs within the session. Slow dashboard subscribers receive a fresh snapshot instead of accumulating unbounded deltas.

Stage 2.2: `session.arm` requires no mode or template. Legacy fields are ignored. All real finalized sessions use adaptive intelligence; `analysis.updated` events carry the report and analysis status.
