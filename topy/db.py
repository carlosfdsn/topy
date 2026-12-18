import json
import sqlite3
import threading
from pathlib import Path

from . import config, text

SCHEMA = """
CREATE TABLE IF NOT EXISTS nodes (
    id INTEGER PRIMARY KEY,
    norm TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS edges (
    id INTEGER PRIMARY KEY,
    subject TEXT NOT NULL,
    relation TEXT NOT NULL,
    object TEXT NOT NULL COLLATE NOCASE,
    weight REAL NOT NULL DEFAULT 1,
    source TEXT NOT NULL DEFAULT 'usuario',
    updated_at TEXT NOT NULL,
    UNIQUE(subject, relation, object)
);
CREATE INDEX IF NOT EXISTS idx_edges_subject ON edges(subject);
CREATE TABLE IF NOT EXISTS intent_examples (
    id INTEGER PRIMARY KEY,
    intent TEXT NOT NULL,
    text TEXT NOT NULL UNIQUE,
    weight REAL NOT NULL DEFAULT 1,
    source TEXT NOT NULL DEFAULT 'seed'
);
CREATE TABLE IF NOT EXISTS reply_variants (
    id INTEGER PRIMARY KEY,
    intent TEXT NOT NULL,
    text TEXT NOT NULL UNIQUE,
    weight REAL NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS replies (
    id INTEGER PRIMARY KEY,
    query TEXT,
    intent TEXT,
    text TEXT,
    variant_id INTEGER,
    example_id INTEGER,
    edge_ids TEXT,
    vote INTEGER DEFAULT 0,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS knowledge (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL,
    term TEXT NOT NULL,
    text TEXT NOT NULL,
    source TEXT,
    created_at TEXT NOT NULL,
    UNIQUE(kind, term)
);
CREATE TABLE IF NOT EXISTS debates (
    id INTEGER PRIMARY KEY,
    topic TEXT,
    transcript TEXT,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS notes (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL,
    text TEXT NOT NULL,
    due_at TEXT,
    done INTEGER DEFAULT 0,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS aliases (
    name TEXT PRIMARY KEY,
    path TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS pending (
    token TEXT PRIMARY KEY,
    kind TEXT,
    payload TEXT,
    label TEXT,
    created_at TEXT,
    expires_at TEXT
);
CREATE TABLE IF NOT EXISTS conversations (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS chat_messages (
    id INTEGER PRIMARY KEY,
    conversation_id INTEGER NOT NULL,
    role TEXT NOT NULL,
    text TEXT NOT NULL,
    payload TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chat_conv ON chat_messages(conversation_id);
CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY,
    kind TEXT,
    title TEXT,
    body TEXT,
    created_at TEXT,
    delivered INTEGER DEFAULT 0
);
"""

_lock = threading.RLock()
_conn = None
generation = 0


def init(path=None):
    global _conn, generation
    with _lock:
        if _conn is not None:
            _conn.close()
            _conn = None
        if path is not None:
            config.DB_PATH = Path(path)
        config.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        _conn = sqlite3.connect(str(config.DB_PATH), check_same_thread=False)
        _conn.row_factory = sqlite3.Row
        _conn.execute("PRAGMA journal_mode=WAL")
        _conn.executescript(SCHEMA)
        _conn.commit()
        generation += 1
    return _conn


def conn():
    if _conn is None:
        init()
    return _conn


def stamp():
    return config.now().isoformat(timespec="seconds")


def run(sql, params=()):
    with _lock:
        c = conn()
        cur = c.execute(sql, params)
        c.commit()
        return cur


def rows(sql, params=()):
    with _lock:
        return [dict(r) for r in conn().execute(sql, params).fetchall()]


def row(sql, params=()):
    with _lock:
        r = conn().execute(sql, params).fetchone()
        return dict(r) if r else None


def get_setting(key, default=None):
    r = row("SELECT value FROM settings WHERE key=?", (key,))
    if not r:
        return default
    try:
        return json.loads(r["value"])
    except (TypeError, ValueError):
        return default


def set_setting(key, value):
    run(
        "INSERT INTO settings(key,value) VALUES(?,?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, json.dumps(value, ensure_ascii=False)),
    )


def save_knowledge(kind, term, body, source=""):
    if kind == "conceito" and text.is_noise(term):
        return
    run(
        "INSERT INTO knowledge(kind,term,text,source,created_at) VALUES(?,?,?,?,?) "
        "ON CONFLICT(kind,term) DO UPDATE SET text=excluded.text, source=excluded.source",
        (kind, term, body, source, stamp()),
    )


def list_knowledge(kind=None, limit=300):
    if kind:
        return rows(
            "SELECT * FROM knowledge WHERE kind=? ORDER BY id DESC LIMIT ?", (kind, limit)
        )
    return rows("SELECT * FROM knowledge ORDER BY id DESC LIMIT ?", (limit,))
