"""Copy a stopped portal's SQLite backup into an empty PostgreSQL database.
Never deletes or changes the SQLite source. The session secret is not copied.
"""
import argparse
import sqlite3
from contextlib import closing
from pathlib import Path

import config
import store

TABLES = ('signals', 'drafts', 'suppression', 'kv', 'audit', 'processed_replies')
IDENTITIES = ('signals', 'drafts', 'audit')


def read_source(path):
    path = Path(path).resolve(strict=True)
    data = {}
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as src, src:
        src.execute('BEGIN')
        if src.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
            raise RuntimeError('SQLite integrity check failed')
        for table in TABLES:
            cur = src.execute('SELECT * FROM ' + table)
            columns = tuple(c[0] for c in cur.description)
            records = cur.fetchall()
            if table == 'kv':
                records = [r for r in records if r[columns.index('k')] != 'secret']
            data[table] = (columns, records)
    return data


def copy_data(c, data):
    # Caller owns a single transaction and holds the global portal lock.
    for table in TABLES:
        if c.execute('SELECT COUNT(*) FROM ' + table).fetchone()[0]:
            raise RuntimeError('Target contains data in ' + table + '; refusing overwrite')
    for table in TABLES:
        columns, records = data[table]
        expected = tuple(r['column_name'] for r in c.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_schema=current_schema() AND table_name=? ORDER BY ordinal_position", (table,)))
        if set(columns) != set(expected):
            raise RuntimeError('Schema mismatch for ' + table + '; source must be initialized with current portal version')
        # Identifiers are verified against the destination schema and quoted.
        names = ','.join('"' + n.replace('"', '""') + '"' for n in columns)
        marks = ','.join('?' for _ in columns)
        for record in records:
            c.execute(f'INSERT INTO {table} ({names}) VALUES ({marks})', record)
        fetched = c.execute(f'SELECT {names} FROM {table}').fetchall()
        from collections import Counter
        if Counter(tuple(r[i] for i in range(len(columns))) for r in fetched) != Counter(records):
            raise RuntimeError('Record verification failed for ' + table)
        if table in IDENTITIES:
            next_id = c.execute(f'SELECT COALESCE(MAX(id),0)+1 FROM {table}').fetchone()[0]
            c.execute(f'ALTER TABLE {table} ALTER COLUMN id RESTART WITH {int(next_id)}')
    return {t: len(data[t][1]) for t in TABLES}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', required=True, help='SQLite backup path')
    parser.add_argument('--apply', action='store_true', help='Explicitly authorize import into empty destination')
    args = parser.parse_args()
    data = read_source(args.source)
    print('Source rows (excluding old session secret):')
    for table, (_, records) in data.items():
        print(f'{table}: {len(records)}')
    if not args.apply:
        print('Preview only; no cloud database changes.')
        return
    if store.engine() != 'postgresql' or not config.flag('DRY_RUN', True) or config.flag('LIVE_SEND_ENABLED') or config.flag('AUTO_SEND') or config.flag('EXTERNAL_OUTREACH_ENABLED') or config.flag('REPLY_SYNC_ENABLED'):
        raise RuntimeError('Require PostgreSQL, DRY_RUN=1 and all sending/reply automation disabled.')
    if len(config.get('SECRET_KEY')) < 32:
        raise RuntimeError('Set a freshly rotated SECRET_KEY before importing.')
    with store.transaction() as c:
        # Creating schema and copying data in one transaction: rollback on error.
        for statement in store.PG_SCHEMA.split(';'):
            if statement.strip(): c.execute(statement)
        for name, kind in store.DRAFT_COLUMNS:
            c.execute(f'ALTER TABLE drafts ADD COLUMN IF NOT EXISTS {name} {kind}')
        c.execute('CREATE INDEX IF NOT EXISTS draft_queue ON drafts(status,approved_at)')
        counts = copy_data(c, data)
    print('Migration committed; exact record comparisons passed:', counts)
    print('Keep the SQLite backup. Reconcile any interrupted sends before enabling live mode.')


if __name__ == '__main__':
    try:
        main()
    except Exception as e:
        # Driver errors can contain SQL values or credentials. Avoid logging them.
        print('Migration stopped:', str(e) if isinstance(e, RuntimeError) else type(e).__name__)
        raise SystemExit(1) from None
