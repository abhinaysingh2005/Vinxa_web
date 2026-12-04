# Stage 5.2 — Memory retrieval

Upgrade from Stage 5.1 by stopping both processes, backing up the existing project, and overlaying the new project source. Preserve `.env`, `.venv`, `data/` and `models/`. In particular do not replace your SQLite database. No migration or new credentials required. Existing sessions are searched using the new logic automatically. This is a local single-user application; do not expose it publicly.

## Run

In the existing Python 3.11 environment, run `python -m pytest -q` (72 tests), then in terminal 1 run `python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000`. Refresh the browser with Ctrl+F5. Verify `/health` reports version 0.5.2. In terminal 2 run `python -m device.simulator.main --voice` as before. Keep the previous Vosk and provider settings.

## Retrieval improvements

- Normalize lexical search terms, match common inflections and split words, and use conservative spelling/consonant-pattern variants. These are candidates, not verified corrections.
- Use stored correction proposals and report descriptions tied to valid raw evidence as search hints only. Do not index AI answers or suggestions as historical facts. Raw audio transcript text is untouched. Proposed corrections may be supplied separately to the answer model and are not citable evidence.
- Search overlapping transcript chunks, score matching terms across the same source, rank raw evidence above title/report hints, and reduce the ranking of question-only recordings. At most one question-only excerpt is returned; this can reduce recall for searches specifically about past questions.
- Retrieve up to eight historical candidates and select complete excerpts within the existing approximate 5,600-byte source payload budget. Interleave current and historical matches for combined questions. Nearby context can be included when space remains. The existing voice router rewrites ambiguous requests using current context and can retain plausible alternative spellings; no extra Groq query-rewrite call.
- Optional BGE semantic retrieval combines cosine similarity with lexical/fuzzy scores. If model loading fails, use lexical/fuzzy fallback. This is a lightweight heuristic ranker, not a trained reranker, knowledge graph or verified cross-meeting entity resolver.
- Inspect retrieval without a Groq request: in VinxaMemory type a question and click **Inspect retrieval (no AI)**, or POST `/api/memory/search` with the same request body as `/api/memory/ask` (`question`, optional `kind`, optional `exclude_session_id`). Results show source excerpts, matching terms, tentative fuzzy matches, and eligible/selected counts. Scores are retrieval ranks, not truth probabilities. A generated answer may still be wrong even with a valid citation.

## Optional semantic retrieval

Install `python -m pip install -r requirements-memory.txt`, add or update `VINXA_SEMANTIC_SEARCH=true` in `.env`, and restart the backend. The first retrieval may download the BAAI/bge-small-en-v1.5 model (internet and disk space needed). Diagnostics should show `hybrid-bge`. If installation or model loading fails, disable semantic retrieval and use lexical/fuzzy search. The model is English-oriented and embeddings are cached in process only. Real model inference and Supabase were not exercised in this build.

## Acceptance test

1. Inspect retrieval for `Which hosting provider was selected for project Atlas?`. Check whether the original Railway decision is present. Try `Railway deployment` if not. If the speech was never transcribed or saved, retrieval cannot reconstruct it. Do not delete the old sessions.
2. Record a new meeting without any questions: `For project Meridian, we have finalized the database architecture. We will use PostgreSQL. The initial deployment will be on Fly.io. Nisha will configure backups by Friday.` End it by voice and allow it to save.
3. Inspect retrieval for `What platform are we deploying Meridan on?` (intentional spelling variant). Check the original evidence, then use Ask memory. Start a fresh meeting and ask `Hey assistant, which hosting platform did we choose for project Meridian?`. Wait for audible response.
4. Ask `Hey assistant, what exact monthly hosting budget did we approve for Meridian?`. The correct response is insufficient information, unless another stored source actually gives that budget.
5. End the meeting. Keep raw transcript and sources when reporting failures. Check `/api/usage` for quota metrics if answer generation fails; inspection uses no Groq tokens.

## Verification and limits

72 automated tests passed in the build environment; they cover 64 previous test cases (version expectation updated) and eight new retrieval regressions, including an Atlas-like recognition error with repeated distracting questions, typo/split-word matching, correction provenance, rejection of unsupported hints, neighboring context, persisted deletion, diagnostics without inference, and semantic fallback. Existing semantic tests use a fake embedder. JavaScript syntax was checked with Node. Live Deepgram/Groq/Vosk, real BGE inference, physical hardware and your own stored data remain to be tested locally. The upgrade does not guarantee retrieval of a missing or severely misrecognized recording, and it does not implement a knowledge graph, full echo cancellation, or automatic action execution. No additional per-query Groq calls were added by the retrieval layer.
