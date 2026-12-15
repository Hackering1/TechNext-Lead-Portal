"""SQLite storage. One short-lived connection per call keeps threads safe."""
import hashlib
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS signals(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  key TEXT UNIQUE,
  source TEXT, url TEXT, raw_text TEXT,
  found_at TEXT, status TEXT DEFAULT 'new',
  signal_type TEXT, company TEXT, domain TEXT, requirement TEXT, roles TEXT, skills TEXT,
  location TEXT, contact_name TEXT, contact_title TEXT, contact_email TEXT,
  deadline TEXT, urgency TEXT, confidence REAL,
  score INTEGER DEFAULT 0, tier TEXT DEFAULT 'D', breakdown TEXT, analysis_mode TEXT
);
CREATE TABLE IF NOT EXISTS drafts(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  signal_id INTEGER, to_email TEXT, to_name TEXT,
  subject TEXT, body TEXT, notes TEXT, status TEXT DEFAULT 'pending',
  created_at TEXT, approved_at TEXT, sent_at TEXT, error TEXT, dry_run INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS suppression(value TEXT PRIMARY KEY, reason TEXT, added_at TEXT);
CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY, actor TEXT NOT NULL, action TEXT NOT NULL,
 draft_id INTEGER, detail TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS processed_replies(id TEXT PRIMARY KEY, processed_at TEXT NOT NULL);
"""


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def conn():
    c = sqlite3.connect(config.DB_PATH, timeout=30)
    c.row_factory = sqlite3.Row
    try:
        yield c
        c.commit()
    finally:
        c.close()


def init():
    with conn() as c:
        c.executescript(SCHEMA)
        c.execute('BEGIN IMMEDIATE')
        columns = {r[1] for r in c.execute('PRAGMA table_info(drafts)')}
        for name, kind in [('approved_by','TEXT'), ('approval_mode','INTEGER'), ('company_key','TEXT'),
                           ('domain_key','TEXT'), ('claimed_at','TEXT')]:
            if name not in columns:
                c.execute(f'ALTER TABLE drafts ADD COLUMN {name} {kind}')
        # Old approvals were not bound to a user or to test/live mode. Re-review them.
        c.execute("UPDATE drafts SET status='pending', approved_at=NULL WHERE status='approved' AND approval_mode IS NULL")
        c.execute('CREATE INDEX IF NOT EXISTS draft_queue ON drafts(status,approved_at)')


def rows(sql, args=()):
    with conn() as c:
        return [dict(r) for r in c.execute(sql, args).fetchall()]


def one(sql, args=()):
    r = rows(sql, args)
    return r[0] if r else None


def run(sql, args=()):
    with conn() as c:
        return c.execute(sql, args).lastrowid


def make_key(url, text):
    base = (url or "").split("?")[0].rstrip("/").lower() or (text or "")[:300].lower()
    return hashlib.sha1(base.encode("utf-8")).hexdigest()


def kv_get(k, default=""):
    r = one("SELECT v FROM kv WHERE k=?", (k,))
    return r["v"] if r else default


def kv_set(k, v):
    run("INSERT INTO kv(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, v))


@contextmanager
def transaction():
    """Serialize queue changes across processes, not just Python threads."""
    with conn() as c:
        c.execute('BEGIN IMMEDIATE')
        yield c


def audit(c, actor, action, draft_id=None, detail=''):
    c.execute('INSERT INTO audit(actor,action,draft_id,detail,created_at) VALUES(?,?,?,?,?)',
              (actor, action, draft_id, detail, now()))
