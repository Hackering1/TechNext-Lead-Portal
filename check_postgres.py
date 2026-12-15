"""Verify the configured PostgreSQL database without sending email or retaining test rows."""
import uuid
import config
import store

class RollbackProbe(Exception):
    pass


def main():
    if store.engine() != 'postgresql' or not config.flag('DRY_RUN', True):
        raise RuntimeError('Requires DATABASE_ENGINE=postgresql and DRY_RUN=1')
    with store.conn() as c:
        print('PostgreSQL connection OK:', c.execute('SELECT current_database()').fetchone()[0])
    # Schema initialization is intentional; run only on approved target after migration.
    store.init()
    key = 'probe:' + uuid.uuid4().hex
    try:
        with store.transaction() as c:
            sid = c.execute('INSERT INTO signals(key,company,status) VALUES(?,?,?)', (key,'Internal DB probe','ignored')).lastrowid
            assert sid and c.execute('SELECT company FROM signals WHERE id=?',(sid,)).fetchone()[0] == 'Internal DB probe'
            c.execute('UPDATE signals SET score=? WHERE id=?',(5,sid))
            assert c.execute('SELECT score FROM signals WHERE id=?',(sid,)).fetchone()[0] == 5
            did = c.execute('INSERT INTO drafts(signal_id,subject,status) VALUES(?,?,?)',(sid,'DB probe','rejected')).lastrowid
            assert did
            store.audit(c,'db-probe','verify',did)
            raise RollbackProbe
    except RollbackProbe:
        pass
    assert not store.one('SELECT id FROM signals WHERE key=?',(key,))
    print('Insert, read, update, draft, audit and transaction rollback: PASS')
    for name in ('signals','drafts','suppression','kv','audit','processed_replies'):
        print(name, store.one('SELECT COUNT(*) AS count FROM '+name)['count'])
    print('No test rows retained; no external email sent.')

if __name__ == '__main__':
    try: main()
    except Exception as e:
        print('Database probe failed:', type(e).__name__)
        raise SystemExit(1) from None
