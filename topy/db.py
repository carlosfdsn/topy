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
-- Memória associativa: experiências com origem e confiabilidade (Beta: sucessos/falhas)
CREATE TABLE IF NOT EXISTS experiences (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL,
    topic TEXT NOT NULL,
    content TEXT NOT NULL,
    origin TEXT NOT NULL,
    reliability REAL NOT NULL DEFAULT 0.5,
    outcome TEXT,
    successes INTEGER NOT NULL DEFAULT 0,
    failures INTEGER NOT NULL DEFAULT 0,
    signature TEXT,
    data TEXT,
    uses INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_exp_topic ON experiences(topic);
CREATE INDEX IF NOT EXISTS idx_exp_sig ON experiences(signature);
CREATE TABLE IF NOT EXISTS experience_links (
    experience_id INTEGER NOT NULL,
    concept TEXT NOT NULL,
    weight REAL NOT NULL DEFAULT 1,
    PRIMARY KEY(experience_id, concept)
);
CREATE INDEX IF NOT EXISTS idx_explink_concept ON experience_links(concept);
CREATE TABLE IF NOT EXISTS contradictions (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL,
    subject TEXT NOT NULL,
    a_ref TEXT NOT NULL,
    b_ref TEXT NOT NULL,
    a_text TEXT NOT NULL,
    b_text TEXT NOT NULL,
    score REAL NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'aberta',
    resolution TEXT,
    detected_at TEXT NOT NULL,
    resolved_at TEXT,
    UNIQUE(kind, a_ref, b_ref)
);
-- Motor de raciocínio
CREATE TABLE IF NOT EXISTS reasoning_sessions (
    id INTEGER PRIMARY KEY,
    problem TEXT NOT NULL,
    kind TEXT,
    analysis TEXT,
    steps TEXT,
    hypotheses TEXT,
    turns TEXT,
    conclusion TEXT,
    confidence REAL,
    created_at TEXT NOT NULL
);
-- Laboratório de experimentação
CREATE TABLE IF NOT EXISTS experiments (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    origin TEXT NOT NULL,
    spec TEXT,
    code TEXT NOT NULL,
    tests TEXT,
    status TEXT NOT NULL,
    passed INTEGER NOT NULL DEFAULT 0,
    total INTEGER NOT NULL DEFAULT 0,
    attempts TEXT,
    final_code TEXT,
    error TEXT,
    duration_ms INTEGER,
    signature TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_experiments_sig ON experiments(signature);
CREATE TABLE IF NOT EXISTS lab_strategies (
    error_type TEXT NOT NULL,
    strategy TEXT NOT NULL,
    successes INTEGER NOT NULL DEFAULT 0,
    failures INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(error_type, strategy)
);
-- Ciclo cognitivo e histórico de operações
CREATE TABLE IF NOT EXISTS cycles (
    id INTEGER PRIMARY KEY,
    problem TEXT NOT NULL,
    phases TEXT,
    conclusion TEXT,
    confidence REAL,
    learned TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS cognitive_ops (
    id INTEGER PRIMARY KEY,
    module TEXT NOT NULL,
    action TEXT NOT NULL,
    summary TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'ok',
    duration_ms INTEGER NOT NULL DEFAULT 0,
    ref_id INTEGER,
    data TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ops_module ON cognitive_ops(module);
-- Conselho de agentes: memória individual, estatísticas e histórico de decisões
CREATE TABLE IF NOT EXISTS agent_memory (
    id INTEGER PRIMARY KEY,
    agent TEXT NOT NULL,
    topic TEXT NOT NULL,
    kind TEXT NOT NULL,
    content TEXT NOT NULL,
    stance TEXT,
    outcome TEXT,
    decision_id INTEGER,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_agent_memory ON agent_memory(agent, kind);
CREATE TABLE IF NOT EXISTS agent_stats (
    agent TEXT PRIMARY KEY,
    debates INTEGER NOT NULL DEFAULT 0,
    hits INTEGER NOT NULL DEFAULT 0,
    misses INTEGER NOT NULL DEFAULT 0,
    questions INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS council_decisions (
    id INTEGER PRIMARY KEY,
    problem TEXT NOT NULL,
    sig TEXT NOT NULL,
    kind TEXT,
    decision TEXT NOT NULL,
    justification TEXT,
    confidence REAL,
    quality REAL,
    quality_detail TEXT,
    votes TEXT,
    dissent TEXT,
    goals TEXT,
    transcript TEXT,
    rounds INTEGER,
    stop_reason TEXT,
    second_of INTEGER,
    meta TEXT,
    feedback INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_council_sig ON council_decisions(sig);
-- Sala de Conversa: cada conversa guarda a sequência de eventos (fases, pesquisas e falas) para reexibir
CREATE TABLE IF NOT EXISTS roundtable (
    id INTEGER PRIMARY KEY,
    topic TEXT NOT NULL,
    context TEXT NOT NULL DEFAULT '',
    events TEXT NOT NULL DEFAULT '[]',
    complete INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS profile_signals (
    id INTEGER PRIMARY KEY,
    dimension TEXT NOT NULL,
    key TEXT NOT NULL,
    label TEXT NOT NULL,
    weight REAL NOT NULL DEFAULT 0.3,
    evidence INTEGER NOT NULL DEFAULT 1,
    confidence REAL NOT NULL DEFAULT 0.3,
    source TEXT NOT NULL DEFAULT 'observado',
    active INTEGER NOT NULL DEFAULT 1,
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    UNIQUE(dimension, key)
);
CREATE INDEX IF NOT EXISTS idx_signals_dim ON profile_signals(dimension, active);
CREATE TABLE IF NOT EXISTS auto_questions (
    id INTEGER PRIMARY KEY,
    agent TEXT NOT NULL,
    dimension TEXT NOT NULL,
    kind TEXT NOT NULL,
    qkey TEXT NOT NULL,
    topic TEXT NOT NULL DEFAULT '',
    question TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pendente',
    answer TEXT,
    learned TEXT,
    created_at TEXT NOT NULL,
    asked_at TEXT,
    answered_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_autoq_status ON auto_questions(status);
CREATE TABLE IF NOT EXISTS auto_feed (
    id INTEGER PRIMARY KEY,
    uid TEXT NOT NULL UNIQUE,
    agent TEXT NOT NULL,
    kind TEXT NOT NULL,
    topic TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL,
    body TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    score REAL NOT NULL DEFAULT 0,
    why TEXT NOT NULL DEFAULT '',
    evidence TEXT,
    status TEXT NOT NULL DEFAULT 'novo',
    notified_at TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_feed_status ON auto_feed(status, notified_at);
CREATE TABLE IF NOT EXISTS auto_log (
    id INTEGER PRIMARY KEY,
    agent TEXT NOT NULL,
    action TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'ok',
    created_at TEXT NOT NULL
);
-- Skill Learning Engine: habilidades aprendidas com resultados reais.
-- kind 'procedimento' = estratégia que funciona numa área (tipo de tarefa);
-- kind 'solucao' = receita de um problema concreto (estratégia + referências das evidências).
CREATE TABLE IF NOT EXISTS skills (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL,
    area TEXT NOT NULL DEFAULT 'geral',
    name TEXT NOT NULL,
    signature TEXT NOT NULL UNIQUE,
    trigger TEXT NOT NULL DEFAULT '',
    concepts TEXT,
    procedure TEXT,
    solution TEXT,
    origin TEXT NOT NULL DEFAULT 'raciocinio',
    owner TEXT,
    successes INTEGER NOT NULL DEFAULT 0,
    failures INTEGER NOT NULL DEFAULT 0,
    confidence REAL NOT NULL DEFAULT 0.5,
    uses INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'ativa',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    last_used_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_skills_area ON skills(area, kind, status);
CREATE TABLE IF NOT EXISTS skill_agents (
    skill_id INTEGER NOT NULL,
    agent TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'apoio',
    successes INTEGER NOT NULL DEFAULT 0,
    failures INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(skill_id, agent, role)
);
CREATE TABLE IF NOT EXISTS skill_log (
    id INTEGER PRIMARY KEY,
    skill_id INTEGER NOT NULL,
    run_id INTEGER,
    outcome TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    before REAL,
    after REAL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_skill_log_skill ON skill_log(skill_id);
-- Agent Orchestrator: cada execução guarda plano, tarefas, tentativas, evidências e rastro de colaboração.
CREATE TABLE IF NOT EXISTS orch_runs (
    id INTEGER PRIMARY KEY,
    problem TEXT NOT NULL,
    status TEXT NOT NULL,
    plan TEXT,
    tasks TEXT,
    evidence TEXT,
    result TEXT,
    confidence REAL NOT NULL DEFAULT 0,
    attempts INTEGER NOT NULL DEFAULT 0,
    skills TEXT,
    trace TEXT,
    feedback INTEGER NOT NULL DEFAULT 0,
    duration_ms INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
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
