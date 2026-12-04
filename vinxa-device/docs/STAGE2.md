# Stage 2.2 — Adaptive intelligence

## Upgrade (Windows)

Stop the backend and simulator. Back up your existing project. Copy the contents of the new `vinxa-device` directory over the existing repository. Keep your `.env` and `.venv`; do not replace `.env` with `.env.example`. Dependencies are unchanged from Stage 2.1. Restart the backend:

```powershell
.\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
```

Refresh http://127.0.0.1:8000/ with Ctrl+F5. `/health` should show `version: 0.2.2`, `intelligence_mode: adaptive`, `provider: deepgram`, and `intelligence_configured: true` if the existing keys are configured.

In a second terminal:

```powershell
.\.venv\Scripts\python.exe -m device.simulator.main
```

Arm with Enter after obtaining consent, speak freely, then stop with Enter. The live transcript is unchanged; the adaptive report is generated after finalization. No mode or template is needed. Legacy `--mode` and `--template` flags are accepted but ignored.

## What changed

The first Groq call proposes conservative transcription corrections; the second infers context and produces a title, summary, dynamically named sections, and optional action items, open questions, suggestions, and answers to explicit questions. Pydantic validates the generic output structure. A quote validator checks that every evidence reference points to a real transcript segment and contains text found there (case/whitespace normalized). This does not guarantee semantic correctness. There are no domain-specific checklist parameters or equipment completeness scores. No unmentioned check is automatically labeled missing. A reported requirement is not an independently verified requirement.

The dashboard renders only relevant nonempty sections. Suggestions are clearly separate from reported information. Answers to direct questions are labeled transcript-based, unverified general AI knowledge, or insufficient information. The device does not execute requests, browse the web, or access manuals or previous sessions in this release.

Raw transcript and text export are unchanged. Proposed corrections appear separately in the report and are never considered verified speech. Programmatic guards reject unknown/ambiguous spans, overlapping edits and changes to detected numeric/negation/date terms; these guards are not comprehensive. If refinement fails, analysis continues using the original transcript. Two provider calls can increase latency and quota use.

Question routing is prompt-driven: information-seeking questions in mixed-topic speech can be answered, whereas participant-directed questions or pending decisions remain unresolved. The model is asked not to infer participant counts or identities. Exact duplicate findings are removed programmatically; paraphrased duplicates may remain. No mode or equipment template has been reintroduced.

## Live acceptance tests (use your own words)

Run the same command for each session. These are examples, not predefined inputs. Expected content is qualitative; exact headings may differ.

| Scenario | Example | Verify |
|---|---|---|
| Field | A conveyor belt is slipping, and the operator will inspect it tomorrow. | Observations and assigned work, no unrelated mandatory checks. |
| Meeting | We agreed to launch on Friday. Neha will finish the slides. | Decision and task, no invented deadline for slides. |
| Lecture | Photosynthesis converts light energy into chemical energy. | Key concept, no forced tasks. |
| Customer support | The order arrived damaged and the customer requested a replacement. | Issue and requested resolution. |
| Casual | I enjoyed walking in the park today. | Short summary; no forced action items. |
| Mixed | The printer jammed this morning. We also agreed to reschedule our meeting. | Both topics, no fixed domain. |
| Mixed question | We chose FastAPI. My battery drains quickly even at idle. What could cause that? We have not chosen an embedding model. | Decision, tentative battery answer, unresolved embedding decision, no invented participants. |
| Direct question | Vinxa, what is the difference between RAM and storage? | Answer with general-knowledge label. |
| Unanswerable | Vinxa, what is the exact operating limit in our machine manual? | Insufficient information, no invented limit. |

Run `python -m pytest -q` in the activated environment for regression tests. Fixtures and mocked HTTP responses test schema, evidence, transport, and routing; they do not prove actual LLM accuracy on these domains. Test live with Groq and Deepgram before the event.

## Limitations

Reports are generated after stopping; no real-time AI analysis or voice replies. Current transcript size limit is 45,000 characters for one analysis request. No external retrieval, persistent storage, verified SOPs, user authentication, offline recovery, or physical device integration yet. Language support depends on the configured STT provider and model. General-purpose does not mean universally accurate; uncertain or unsupported questions should be marked as such. Do not use reports as certified inspection or professional advice. Local development only.
