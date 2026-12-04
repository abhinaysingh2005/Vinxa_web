# Architecture v0.3.0

One device, unrestricted speech. Laptop simulator uses the same binary PCM and event protocol as a future Raspberry Pi client. Stage 3 extends Stage 2.2 without changing device transport.

```mermaid
flowchart TD
  A[Microphone / simulator] --> B[Local VAD and buffer]
  B -->|WebSocket PCM| C[FastAPI gateway]
  C --> D[Deepgram streaming transcription]
  D --> E[Raw transcript and live dashboard]
  E --> F[Groq refinement and adaptive analysis]
  E --> G[(SQLite or Supabase PostgreSQL)]
  F --> G
  H[PDF upload] --> I[Page text extraction and chunking]
  I --> G
  J[Typed question or extracted spoken memory request] --> K[Memory retrieval]
  G --> K
  K --> L[Keyword or optional CPU BGE hybrid ranking]
  L --> M[Groq source-grounded answer]
  M --> N[Quote and source validation]
  N --> O[Dashboard citations and source excerpts]
```

No hardcoded equipment types. Typed and spoken memory requests share the same retrieval endpoint. Spoken memory requests are identified by the adaptive engine and can be searched via the dashboard. No automatic external actions. Storage uses complete snapshots keyed by ID and record kind; a private PostgreSQL schema can replace SQLite. In-process embeddings are cached, not persisted. See STAGE3.md for current limits, setup, and tests. Future stages: normalized schema/pgvector, user authentication, continuous intelligence, React, device hardware and deployment.
