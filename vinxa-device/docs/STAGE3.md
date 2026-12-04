# Stage 3: VinxaMemory (v0.3.0)

This is an incremental upgrade to Stage 2.2. Audio capture, the device protocol, Deepgram and the open-domain intelligence pipeline are retained. There are no equipment templates or fixed domains.

## 1. Upgrade existing installation (Windows)

1. Stop the backend and simulator. Back up your current project. Export any old transcripts you need **before stopping**: Stage 2.2 stored sessions only in RAM, so this release cannot recover prior sessions lost on restart.
2. Extract the ZIP to a temporary folder. Copy the contents of `vinxa-device` into your existing project folder, replacing source files. Keep `.env`, `.venv`, and any existing `data/` directory. Do not copy `.env.example` over `.env`.
3. Open a PowerShell terminal at the project root and run:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000/ and press Ctrl+F5. Open http://127.0.0.1:8000/health and confirm `"storage":"sqlite"`, `"stage":3`, `"version":"0.3.0"`, and `"provider":"deepgram"` if you already configured it. Existing Deepgram and Groq keys continue working.

4. In Terminal 2, run the same simulator as before:

```powershell
.\.venv\Scripts\python.exe -m device.simulator.main
```

Local storage is created automatically under `data/vinxa.sqlite3`. Completed recordings and final reports survive restarts. No raw microphone audio is saved. In-progress sessions are not checkpointed continuously; a crash during capture can lose that session. If analysis is interrupted after a completed capture, you can retry it.

## 2. Acceptance tests using real speech

Record two separate sessions using normal start/stop controls, waiting for each analysis to finish. Example session A: “For project Atlas we chose FastAPI and PostgreSQL. Meera will finish the API tests by Friday.” Session B: “For project Atlas, Meera completed the API tests. We selected Railway for hosting.” These are arbitrary test inputs, not coded examples.

Stop and restart the backend. Both sessions should appear with dates in the history. Select either session to see its original transcript and saved analysis.

Scroll to **VinxaMemory → Ask your stored knowledge** and enter “What technologies and hosting did we select for project Atlas?” Choose Conversations, click Ask memory. Check that retrieved quotes match the actual spoken text and open a cited session. Try an unrelated invented name (e.g. “What is the launch date of project ZQ-491?”): the answer should report insufficient evidence if none is stored. Keyword search may miss paraphrases; enable optional semantic search below.

Spoken memory requests: record “What did we decide earlier about Atlas hosting?” The adaptive analysis should identify it as a question for stored memory when the context supports that interpretation. Click **Search memory** next to the extracted question. The search excludes the current question session. This uses another Groq call and is on-demand, not continuously running; intent extraction can miss a request, so the manual memory search is always available.

Upload a text-based PDF containing a fact not in your recordings. Ask a specific question about that fact with the PDF documents filter. Confirm the quote and page number. Delete the PDF; repeat the query and confirm that the deleted document no longer appears. Delete a completed session when you no longer need it; restart and confirm it remains absent.

## 3. Optional CPU semantic search

Default retrieval uses keyword relevance over raw transcript chunks and page text. For paraphrase and similarity search, install the optional requirements and enable BGE:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-memory.txt
```

Append to your existing `.env`:

```dotenv
VINXA_SEMANTIC_SEARCH=true
```

Restart the backend. The first memory query downloads the BAAI/bge-small-en-v1.5 ONNX model and generates embeddings using CPU (no CUDA required). Internet access and disk space are required for the initial model download. The dashboard reports `hybrid-bge` when enabled and working, `keyword-fallback` if the optional model cannot load, `keyword` when semantic search is disabled, or `empty` if nothing is stored. The model is English-focused. The retrieval implementation uses small-corpus in-process hybrid ranking and an in-memory embedding cache, not a persistent vector index. It does not use pgvector yet. Model accuracy and latency need real local testing.

Reference: https://qdrant.github.io/fastembed/Getting%20Started/

## 4. Optional Supabase PostgreSQL (use only after testing SQLite)

Use a dedicated Supabase project. This release uses a direct server-side PostgreSQL connection, not the public Data API, and is not multi-tenant. Never expose the database password to the frontend or put it in a Git commit.

1. In Supabase SQL Editor, execute the contents of `supabase/001_memory.sql`. This creates a private schema with RLS enabled and no public/anon/authenticated access. It uses a single JSON payload table, not the fully normalized enterprise data model yet.
2. Install the optional `requirements-memory.txt` (includes psycopg binary). In the Supabase project's Connect panel choose **Session pooler** and copy the PostgreSQL URI. Insert your actual database password, URL-encoding special characters in the password, and add `VINXA_DB_URL` to `.env` (see `.env.example`). Example with placeholders only:

```dotenv
VINXA_DB_URL=postgresql://postgres.PROJECT_REF:ENCODED_PASSWORD@POOLER_HOST:5432/postgres
```

The adapter requires TLS (`sslmode=require`); verify-full with a trusted CA is a production hardening task. If connection or migration fails, startup fails visibly; it does not silently switch databases. Restart and confirm `/health` shows `supabase-postgres`. Record a new session, restart, and verify it exists. SQL Editor can verify row counts without displaying private transcript text:

```sql
select kind, count(*) from vinxa_private.records group by kind;
```

Switching between SQLite and Supabase does **not** migrate existing records. SQLite data remains local until you deliberately migrate or delete it. Removing `VINXA_DB_URL` switches back to SQLite. Cloud data remains in Supabase. No Supabase connection has been exercised in the build environment; test it with your own credentials.

Reference: https://supabase.com/docs/guides/database/connecting-to-postgres

## 5. Architecture and limits

- Session snapshots save after capture completion/error and after report processing. History is restored at startup. Original transcript text is unchanged. Document upload stores extracted text and page metadata; original PDF bytes are discarded after processing. Upload limits are 10 MB, 100 pages and 2,000 chunks. Scanned or encrypted PDFs are not supported; no OCR. PDF extraction can be imperfect, especially on tables.
- `Retriever` ranks session chunks and page excerpts by keyword score and optionally BGE similarity. At most six excerpts are sent to Groq with the memory question. This is retrieval-augmented generation, not model training. Query and selected text leave your machine via Groq. Deepgram already receives recorded audio. Get participant consent and only upload authorized documents. Supabase mode sends saved transcripts/reports/document text to your database.
- `answer_question` requests a structured answer with source chunk IDs and verbatim quotes. Unknown citations or fabricated quotes are rejected. A valid quote alone does not prove the answer follows from it; model reasoning still requires review. No general-knowledge fallback is passed off as a memory answer. No live web access is part of the application.
- Memory search can compare reported historical facts and commitments when asked, but automatic task lifecycle reconciliation and automatic cross-session contradiction detection are not implemented. The same-evidence deduplication check removes some repeated tasks; it is not full semantic deduplication. The existing single-session report engine does not automatically ingest every prior conversation. Explicit spoken memory questions offer a search button. Continuous analysis, React redesign, pgvector indexing, account authentication and hardware integration remain future work.
- This is a local single-user prototype. Bind to `127.0.0.1` and do not expose it publicly. Trusted host and origin checks are enabled, not a replacement for authentication. Backend database credentials are privileged and server-only. SQL schema RLS does not enforce individual user identity. Configure proper authentication and tenant isolation before remote/mobile deployment.
- Delete removes a session or PDF from app storage and future retrieval, and clears the embedding cache. A deletion cannot recall text previously exported, sent to a provider, or retained in backups/database recovery files. No automatic deletion of provider logs or backups. Memory Q&A results are displayed, not saved as separate records. Recordings from the mock provider may appear in history but are excluded from memory retrieval.
- Store operations are synchronized in one backend process; run one Uvicorn worker. Server restart retains completed sessions but cancels in-flight work. SQLite is not encrypted by the app. A dedicated database and local file access controls are recommended.

## 6. Tests

`python -m pytest -q` runs 40 tests: 31 existing audio/intelligence regressions plus nine tests for persistence and retrieval, PDF parsing and citations, invalid-citation refusal, mock exclusion, current-session exclusion, invalid upload/origin checks, simulated vector ranking, spoken memory query schema/task deduplication, and report restoration. Test providers and vector embeddings are simulated. Real Deepgram/Groq, model download, browser behavior and Supabase credentials require local acceptance testing. `node --check backend/app/static/app.js` checks JavaScript syntax if Node is available; Node is not required to run the application.
