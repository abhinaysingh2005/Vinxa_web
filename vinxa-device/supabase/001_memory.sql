-- Run once in the SQL editor of a dedicated development project.
-- Private server-only storage; no public Data API access.
create schema if not exists vinxa_private;
create table if not exists vinxa_private.records (
  kind text not null check (kind in ('session','document')),
  id text not null,
  payload text not null,
  primary key (kind,id)
);
alter table vinxa_private.records enable row level security;
revoke all on schema vinxa_private from public, anon, authenticated;
revoke all on table vinxa_private.records from public, anon, authenticated;
