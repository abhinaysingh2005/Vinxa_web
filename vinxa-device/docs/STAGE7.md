# Stage 7 — Production backend foundation (v0.7.0)

Start from the Stage 6 Report Hotfix. All voice commands, report recovery, dashboard and memory logic remain available. No local LLM or Whisper is added.

## Local acceptance

1. Stop both processes; back up your whole project including `data`. Replace source files only. Preserve `.env`, `.venv`, `data`, `models`.
2. Run `python -m pip install -r requirements-dev.txt` and `python -m pytest -q`. Optional embedding test skips when numpy is unavailable; install `requirements-memory.txt` to run it.
3. Start `python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000` (one worker). Refresh the dashboard. `/health` should show stage 7 and version 0.7.0.
4. Use `python -m device.simulator.main --voice` as before. End a meeting, inspect a report, search stored memories, restart and verify data persists.
5. Optional admin gate: set `VINXA_ADMIN_PASSWORD` to a unique password of 16 or more characters in `.env`, restart, and visit the dashboard. Browser login is independent of the device bearer token. Sessions expire after eight hours or backend restart. Clear the cookie through POST `/api/logout` (or clear site cookies). Do not expose the local HTTP server publicly.

## Supabase migration (optional until local tests pass)

Create a dedicated Supabase project. Run `supabase/001_memory.sql` then `supabase/002_production.sql` in its SQL Editor. The second migration expects pgvector in the `extensions` schema (Supabase default). If vector is already installed in another schema, adjust the migration and cast in `memory/store.py` together before running. The tables are server-only, with RLS enabled and public/anon/authenticated access revoked. This is not multi-tenant authentication.

In the Supabase dashboard, Connect -> Session pooler (port 5432). Copy the actual PostgreSQL URI and substitute the URL-encoded database password. Set `VINXA_DB_URL` in `.env`; never put the URI in frontend code. Install `python -m pip install -r requirements-memory.txt`. Stop backend before copying the existing local history:

```
python scripts/migrate_sqlite.py
python scripts/migrate_sqlite.py --apply
```

The first command is a dry run. The second uses a transaction and inserts missing IDs only; it does not delete or overwrite existing data. Use `--source` if the SQLite path differs. Source embeddings are regenerated lazily on first search. Restart and verify `/health` reports `supabase-postgres`, the old meetings appear and memory search works. To revert locally, clear `VINXA_DB_URL` and restart; cloud-only changes will not be copied back automatically. If starting fresh, skip migration.

## Persistence and jobs

The existing records table retains the complete session snapshot, including its job state. Before scheduling report inference the backend persists `analysis_status=processing`. A single in-process asynchronous report worker lock serializes jobs. At startup pending completed sessions are recovered from the database; each validated batch checkpoint is persisted before the next batch begins. A crash may repeat the active uncommitted batch. Provider failures still use existing bounded retry logic and manual Retry analysis after exhaustion. Not a distributed worker, not an exactly-once job queue; run one server process and one replica only. No raw audio is saved at this stage.

Embeddings persist by source ID, model identity and SHA-256 of chunk ID/text. SQLite uses JSON vectors; PostgreSQL uses pgvector 384-dimensional vectors. Search lazily fills missing vectors and reuses them after restarts. The existing hybrid reranker still calculates exact semantic scores in Python; no HNSW/ANN queries are implemented. Source deletion removes associated persistent embeddings. The live ephemeral conversation is not written into the cache unless the source is already persisted. Semantic search remains optional and falls back to lexical search if the model/storage fails.

## Security scope

Local defaults are intentionally unchanged. `VINXA_PRODUCTION=true` requires explicit allowed hosts, a database URL, an admin password (16+ characters), and a random device token (32+ characters). Configure `VINXA_ALLOWED_HOSTS` with the actual deployment hostname (not a URL). HTTPS/WSS and reverse proxy configuration are mandatory for production; the admin cookie becomes Secure, HttpOnly, SameSite=Strict. Host and origin checks are retained. Login has a simple per-process attempt limit. This is a single-organization prototype, not enterprise or multi-tenant security. Existing browser WebSocket connections are authorized on connect; restart/disconnect to revoke. Database uses TLS encryption (`sslmode=require`); certificate-verifying configuration, least-privilege DB credentials, ingress limits, monitoring and production security review remain deployment work. No public deployment has been performed.

## Verification limits

Automated tests use SQLite and simulated AI/embedding responses. No live Supabase connection, pgvector SQL execution, real BGE inference, or physical hardware was available in the build environment. Verify these before cloud deployment. Audio spooling/reconnect and final ASR are Stage 8.
