# Stage 5.2 voice recall hotfix — v0.5.3

This is a targeted bug fix, not a new optimization stage. It preserves the Stage 5.2 storage format, provider settings, embedding model and dashboard.

## Root cause
The live assistant's LLM router could choose `current` for a factual question about a previous discussion, producing an answer without calling the historical retriever. The manual memory endpoint did not use that router. The new prompt and scope safeguards route unscoped factual recall classified as current to combined evidence, and route explicitly historical requests to memory when misclassified as current or general. For route overrides, the original question is retained along with any rewritten search wording. Current-only questions and ordinary general knowledge questions retain their existing path. Question-only live chunks are omitted from combined evidence to avoid crowding out answers from previous meetings. Logs expose model/effective route labels without transcript content.

## Upgrade
Stop both programs. Back up the existing directory and copy the ZIP's vinxa-device contents over it. Preserve `.env`, `.venv`, `data`, and `models`. No new dependencies or keys are required. Run `python -m pytest -q` (77 tests). Start `python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000` in terminal 1 and `python -m device.simulator.main --voice` in terminal 2. Verify `/health` reports version 0.5.3. Refresh dashboard.

## Retest
Use the existing Meridian recording, activate the device, and ask the complete question: `Hey assistant, who was assigned to configure database backups for project Meridian?` Expected from the stored source: Nisha, by Friday. The live assistant should cite the recorded source in its dashboard response. Try `Hey assistant, when is her deadline?` to test contextual rewriting. Look for `Voice query routing: model=current effective=combined` in backend logging if the original wrong route occurs again. If it chooses memory or combined directly, the guard is not needed. The exact wording of responses can differ. Test with a different project too.

## Limitations
The new tests simulate provider responses, including a deliberately wrong model route, and exercise actual local persistence, retrieval, citation validation and WebSocket replies. Live Groq responses, BGE performance and playback on the user's machine are not verified here. Scope detection is heuristic and ambiguous requests may still require clarification. Fallback retrieval adds a model call when a current-only recall would previously have stopped early, so existing budget controls remain important. This hotfix does not address the separate problem of a long pause splitting a voice command; use a complete uninterrupted request for this test. No change to physical hardware or command buffering.
