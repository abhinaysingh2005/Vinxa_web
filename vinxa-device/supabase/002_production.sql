-- Run 001_memory.sql first. Execute in a dedicated Vinxa Supabase project.
-- pgvector must be installed in the extensions schema (Supabase default).
create schema if not exists extensions;
create extension if not exists vector with schema extensions;
create table if not exists vinxa_private.embeddings (
  cache_key text primary key,
  source_kind text not null,
  source_id text not null,
  vector extensions.vector(384) not null,
  foreign key (source_kind, source_id) references vinxa_private.records(kind,id) on delete cascade
);
create index if not exists vinxa_embeddings_source on vinxa_private.embeddings(source_kind, source_id);
-- Persistent vectors are used by the existing exact hybrid reranker. No ANN claim.
alter table vinxa_private.embeddings enable row level security;
revoke all on table vinxa_private.embeddings from public, anon, authenticated;
