"""Offline checks of PostgreSQL adapter and migration preview (not live PostgreSQL)."""
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch
import store
from migrate_sqlite_to_postgres import read_source, copy_data

class AdapterTests(unittest.TestCase):
    def test_returning_id_and_parameters(self):
        raw = Mock()
        raw.execute.return_value.fetchone.return_value = {'id': 42}
        result = store.PGConnection(raw).execute('INSERT INTO signals(company) VALUES(?)', ('test',))
        self.assertEqual(result.lastrowid, 42)
        raw.execute.assert_called_once_with('INSERT INTO signals(company) VALUES(%s) RETURNING id', ('test',))

    def test_duplicate_insert_returns_none(self):
        raw = Mock()
        raw.execute.return_value.fetchone.return_value = None
        result = store.PGConnection(raw).execute('INSERT INTO signals(key) VALUES(?) ON CONFLICT(key) DO NOTHING', ('key',))
        self.assertIsNone(result.lastrowid)

    def test_row_supports_both_lookup_types(self):
        r = store.Row(['id', 'name'], [1, 'test'])
        self.assertEqual((r[0], r['name'], dict(r)), (1, 'test', {'id': 1, 'name': 'test'}))

    def test_migration_preview_does_not_copy_secret(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/'test.db'
            with closing(sqlite3.connect(path)) as c, c:
                c.executescript(store.SCHEMA)
                c.execute("INSERT INTO kv VALUES('secret','fake')")
                c.execute("INSERT INTO kv VALUES('check:ai','{}')")
            data = read_source(path)
            self.assertEqual(data['kv'][1], [('check:ai','{}')])
            # Windows refuses rename when a SQLite connection still owns the file.
            renamed = path.with_name('verified.db')
            path.rename(renamed)
            with closing(sqlite3.connect(renamed)) as c, c:
                self.assertEqual(c.execute('SELECT COUNT(*) FROM kv').fetchone()[0],2)
            renamed.unlink()

    def test_migration_refuses_nonempty_target(self):
        c=Mock()
        c.execute.return_value.fetchone.return_value=(1,)
        with self.assertRaisesRegex(RuntimeError,'refusing overwrite'):
            copy_data(c,{})
        self.assertEqual(c.execute.call_count,1)

    def test_unknown_engine_fails(self):
        with patch.dict(os.environ,{'DATABASE_ENGINE':'unknown'}):
            with self.assertRaises(RuntimeError): store.engine()

if __name__ == '__main__': unittest.main()
