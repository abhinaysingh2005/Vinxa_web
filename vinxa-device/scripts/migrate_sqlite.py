"""Copy existing SQLite sessions/documents to PostgreSQL without overwriting existing IDs."""
import argparse
import json
import os
import sqlite3
from pathlib import Path
from dotenv import load_dotenv


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source',default='data/vinxa.sqlite3')
    parser.add_argument('--apply',action='store_true',help='Write to PostgreSQL; default is dry-run')
    args=parser.parse_args()
    load_dotenv(Path(__file__).resolve().parents[1]/'.env')
    path=Path(args.source).resolve()
    if not path.is_file(): raise SystemExit('SQLite source does not exist')
    with sqlite3.connect(path.as_uri()+'?mode=ro',uri=True) as db:
        rows=db.execute("SELECT kind,id,payload FROM records WHERE kind IN ('session','document')").fetchall()
    for kind,ident,payload in rows:
        value=json.loads(payload)
        if not isinstance(value,dict): raise SystemExit('Invalid source record')
    print(f'Source records: {len(rows)}. Original database will not be modified.')
    if not args.apply:
        print('Dry-run only. Use --apply after both migrations and backup.');return
    url=os.getenv('VINXA_DB_URL','')
    if not url: raise SystemExit('Configure VINXA_DB_URL first')
    import psycopg
    inserted=0
    with psycopg.connect(url,sslmode='require',connect_timeout=8) as db:
        db.execute('SELECT 1 FROM vinxa_private.embeddings LIMIT 1')
        for row in rows:
            inserted+=db.execute('INSERT INTO vinxa_private.records(kind,id,payload) VALUES (%s,%s,%s) ON CONFLICT(kind,id) DO NOTHING',row).rowcount
    print(f'Copied {inserted}; skipped {len(rows)-inserted} existing IDs. Embeddings will be built lazily.')

if __name__=='__main__': main()
