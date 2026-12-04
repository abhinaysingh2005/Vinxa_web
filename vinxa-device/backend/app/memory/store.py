"""Single-user durable storage. No raw microphone audio is stored in the database."""
import json
import hashlib
import math
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path

class Store:
    def __init__(self, path=':memory:', url=''):
        self.url = url
        self.kind = 'supabase-postgres' if url else ('memory' if path == ':memory:' else 'sqlite')
        self.lock = threading.RLock()
        self.table = 'vinxa_private.records' if url else 'records'
        if not url:
            if path != ':memory:': Path(path).parent.mkdir(parents=True, exist_ok=True)
            self.conn = sqlite3.connect(path, check_same_thread=False)
            self.conn.execute('CREATE TABLE IF NOT EXISTS records (kind TEXT NOT NULL, id TEXT NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(kind,id))')
            self.conn.execute("CREATE TABLE IF NOT EXISTS embeddings (cache_key TEXT PRIMARY KEY, source_id TEXT NOT NULL, source_kind TEXT NOT NULL, vector TEXT NOT NULL)")
            self.conn.commit()
        else:
            # Explicit migration required; never silently fall back to local storage.
            with self.connection() as c:
                c.execute(f'SELECT 1 FROM {self.table} LIMIT 1')
                c.execute('SELECT 1 FROM vinxa_private.embeddings LIMIT 1')

    @contextmanager
    def connection(self):
        with self.lock:
            if self.url:
                import psycopg
                with psycopg.connect(self.url, connect_timeout=8, sslmode='require') as conn:
                    yield conn
            else:
                with self.conn: yield self.conn

    def sql(self, query):
        return query.replace('?', '%s') if self.url else query

    def put(self, kind, ident, data):
        with self.connection() as c:
            c.execute(self.sql(f'INSERT INTO {self.table} (kind,id,payload) VALUES (?,?,?) ON CONFLICT(kind,id) DO UPDATE SET payload=excluded.payload'), (kind,ident,json.dumps(data,ensure_ascii=False)))

    def all(self, kind):
        with self.connection() as c:
            rows=c.execute(self.sql(f'SELECT payload FROM {self.table} WHERE kind=?'), (kind,)).fetchall()
        return [json.loads(row[0]) for row in rows]

    def delete(self, kind, ident):
        with self.connection() as c:
            deleted=c.execute(self.sql(f'DELETE FROM {self.table} WHERE kind=? AND id=?'),(kind,ident)).rowcount > 0
            table='vinxa_private.embeddings' if self.url else 'embeddings'
            c.execute(self.sql(f'DELETE FROM {table} WHERE source_kind=? AND source_id=?'),(kind,ident))
            return deleted

    @staticmethod
    def vector_key(chunk_id, text):
        return hashlib.sha256(('bge-small-en-v1.5:v1\0'+chunk_id+'\0'+text).encode()).hexdigest()

    def get_vectors(self, keys):
        if not keys: return {}
        table='vinxa_private.embeddings' if self.url else 'embeddings'
        out={}
        with self.connection() as c:
            for start in range(0,len(keys),200):
                batch=keys[start:start+200]
                rows=c.execute(self.sql(f"SELECT cache_key, {'vector::text' if self.url else 'vector'} FROM {table} WHERE cache_key IN ({','.join('?' for _ in batch)})"),batch).fetchall()
                for key, vector in rows:
                    values=json.loads(vector) if isinstance(vector,str) else list(vector)
                    if len(values)==384 and all(math.isfinite(float(v)) for v in values): out[key]=values
        return out

    def put_vectors(self, entries):
        if not entries: return
        table='vinxa_private.embeddings' if self.url else 'embeddings'
        with self.connection() as c:
            for key, kind, source_id, values in entries:
                values=[float(v) for v in values]
                if len(values)!=384 or not all(math.isfinite(v) for v in values): continue
                # Never persist temporary live chunks or recreate deleted sources.
                exists=c.execute(self.sql(f'SELECT 1 FROM {self.table} WHERE kind=? AND id=?'+(' FOR KEY SHARE' if self.url else '')),(kind,source_id)).fetchone()
                if not exists: continue
                placeholder='?::extensions.vector' if self.url else '?'
                c.execute(self.sql(f'INSERT INTO {table}(cache_key,source_kind,source_id,vector) VALUES (?,?,?,{placeholder}) ON CONFLICT(cache_key) DO NOTHING'),(key,kind,source_id,json.dumps(values)))
