"""Agentes proativos em segundo plano para o Topy.

Executa ciclos periódicos sem bloquear o chat:
- Memória evolutiva do usuário (gostos, hábitos, hobbies, objetivos).
- Pesquisa de novidades com base nos interesses salvos.
- Oportunidades locais somente quando há localização autorizada.
- Perguntas espontâneas para preencher lacunas do perfil (máx. 1 pendente).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

AGENT_NAMES = ("Nexo", "Dúvida", "Faísca", "Forja", "Eco")
PROFILE_CATEGORIES = ("gostos", "habitos", "hobbies", "objetivos")

STOP_NOISE = {
    "oi", "ola", "olá", "bom dia", "boa tarde", "boa noite",
    "ok", "blz", "beleza", "valeu", "obrigado", "obrigada",
    "ajuda", "disco", "briefing", "clima", "status", "limpar",
}


@dataclass
class ProactiveConfig:
    interval_seconds: int = 900  # 15 min
    cooldown_seconds: int = 3600  # 1h por tópico
    max_pending_questions: int = 1
    enabled: bool = True


class ProactiveStore:
    """Persistência SQLite dedicada para memória evolutiva, descobertas e perguntas."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = str(db_path)
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._conn() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS user_profile_memory (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    category TEXT NOT NULL,
                    value TEXT NOT NULL,
                    normalized_value TEXT NOT NULL,
                    confidence REAL NOT NULL DEFAULT 0.65,
                    source TEXT NOT NULL DEFAULT 'conversa',
                    created_at REAL NOT NULL,
                    last_confirmed_at REAL NOT NULL,
                    UNIQUE(category, normalized_value)
                );

                CREATE TABLE IF NOT EXISTS proactive_discoveries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    dedup_key TEXT NOT NULL UNIQUE,
                    agent TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    title TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    url TEXT,
                    location_label TEXT,
                    status TEXT NOT NULL DEFAULT 'nova',
                    created_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS proactive_questions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    agent TEXT NOT NULL,
                    category TEXT NOT NULL,
                    question TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pendente',
                    answer TEXT,
                    created_at REAL NOT NULL,
                    answered_at REAL
                );

                CREATE TABLE IF NOT EXISTS proactive_state (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                """
            )

    @staticmethod
    def _norm(text: str) -> str:
        return " ".join((text or "").strip().lower().split())

    def upsert_preference(
        self,
        category: str,
        value: str,
        source: str = "conversa",
        boost: float = 0.15,
    ) -> Optional[Dict[str, Any]]:
        cat = self._norm(category)
        if cat not in PROFILE_CATEGORIES:
            return None
        val = (value or "").strip()
        norm_val = self._norm(val)
        if len(norm_val) < 3 or norm_val in STOP_NOISE:
            return None

        now = time.time()
        with self._conn() as conn:
            row = conn.execute(
                "SELECT id, confidence FROM user_profile_memory WHERE category = ? AND normalized_value = ?",
                (cat, norm_val),
            ).fetchone()
            if row:
                new_conf = min(1.0, float(row["confidence"]) + boost)
                conn.execute(
                    "UPDATE user_profile_memory SET confidence = ?, source = ?, last_confirmed_at = ? WHERE id = ?",
                    (new_conf, source, now, row["id"]),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO user_profile_memory
                    (category, value, normalized_value, confidence, source, created_at, last_confirmed_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (cat, val, norm_val, 0.65, source, now, now),
                )
            saved = conn.execute(
                "SELECT * FROM user_profile_memory WHERE category = ? AND normalized_value = ?",
                (cat, norm_val),
            ).fetchone()
            return dict(saved) if saved else None

    def get_profile(self) -> Dict[str, List[Dict[str, Any]]]:
        profile: Dict[str, List[Dict[str, Any]]] = {c: [] for c in PROFILE_CATEGORIES}
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM user_profile_memory ORDER BY confidence DESC, last_confirmed_at DESC"
            ).fetchall()
        for r in rows:
            cat = r["category"]
            if cat in profile:
                profile[cat].append(dict(r))
        return profile

    def save_discovery(
        self,
        agent: str,
        kind: str,
        title: str,
        summary: str,
        url: Optional[str] = None,
        location_label: Optional[str] = None,
    ) -> bool:
        raw_key = f"{kind}|{self._norm(title)}|{(url or '').strip().lower()}"
        dedup_key = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()
        now = time.time()
        try:
            with self._conn() as conn:
                conn.execute(
                    """
                    INSERT INTO proactive_discoveries
                    (dedup_key, agent, kind, title, summary, url, location_label, status, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, 'nova', ?)
                    """,
                    (dedup_key, agent, kind, title.strip(), summary.strip(), url, location_label, now),
                )
            return True
        except sqlite3.IntegrityError:
            return False

    def list_discoveries(self, status: Optional[str] = None, limit: int = 20) -> List[Dict[str, Any]]:
        with self._conn() as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM proactive_discoveries WHERE status = ? ORDER BY created_at DESC LIMIT ?",
                    (status, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM proactive_discoveries ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [dict(r) for r in rows]

    def update_discovery_status(self, discovery_id: int, status: str) -> bool:
        if status not in ("nova", "lida", "descartada"):
            return False
        with self._conn() as conn:
            cur = conn.execute(
                "UPDATE proactive_discoveries SET status = ? WHERE id = ?",
                (status, discovery_id),
            )
            return cur.rowcount > 0

    def pending_questions(self) -> List[Dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM proactive_questions WHERE status = 'pendente' ORDER BY created_at DESC"
            ).fetchall()
        return [dict(r) for r in rows]

    def create_question_if_allowed(
        self,
        agent: str,
        category: str,
        question: str,
        max_pending: int = 1,
    ) -> Optional[Dict[str, Any]]:
        if len(self.pending_questions()) >= max_pending:
            return None
        now = time.time()
        with self._conn() as conn:
            cur = conn.execute(
                """
                INSERT INTO proactive_questions (agent, category, question, status, created_at)
                VALUES (?, ?, ?, 'pendente', ?)
                """,
                (agent, category, question.strip(), now),
            )
            row = conn.execute("SELECT * FROM proactive_questions WHERE id = ?", (cur.lastrowid,)).fetchone()
            return dict(row) if row else None

    def answer_question(self, question_id: int, answer: str) -> Optional[Dict[str, Any]]:
        now = time.time()
        with self._conn() as conn:
            q = conn.execute("SELECT * FROM proactive_questions WHERE id = ?", (question_id,)).fetchone()
            if not q:
                return None
            conn.execute(
                "UPDATE proactive_questions SET status = 'respondida', answer = ?, answered_at = ? WHERE id = ?",
                (answer.strip(), now, question_id),
            )
        self.upsert_preference(q["category"], answer, source="resposta_espontanea", boost=0.2)
        return {"id": question_id, "category": q["category"], "answer": answer.strip()}

    def dismiss_question(self, question_id: int) -> bool:
        with self._conn() as conn:
            cur = conn.execute(
                "UPDATE proactive_questions SET status = 'descartada' WHERE id = ?",
                (question_id,),
            )
            return cur.rowcount > 0

    def set_state(self, key: str, value: Any) -> None:
        with self._conn() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO proactive_state (key, value) VALUES (?, ?)",
                (key, json.dumps(value, ensure_ascii=False)),
            )

    def get_state(self, key: str, default: Any = None) -> Any:
        with self._conn() as conn:
            row = conn.execute("SELECT value FROM proactive_state WHERE key = ?", (key,)).fetchone()
        if not row:
            return default
        try:
            return json.loads(row["value"])
        except json.JSONDecodeError:
            return default


class ProactiveEngine:
    """Orquestra os 5 agentes proativos em segundo plano."""

    def __init__(
        self,
        store: ProactiveStore,
        config: Optional[ProactiveConfig] = None,
        research_fn: Optional[Callable[[str], List[Dict[str, str]]]] = None,
        location_fn: Optional[Callable[[], Optional[Dict[str, Any]]]] = None,
    ) -> None:
        self.store = store
        self.config = config or ProactiveConfig()
        self.research_fn = research_fn
        self.location_fn = location_fn
        self._task: Optional[asyncio.Task] = None
        self._stop_event = asyncio.Event()

    def _pick_profile_gap(self) -> str:
        profile = self.store.get_profile()
        return min(PROFILE_CATEGORIES, key=lambda c: len(profile.get(c, [])))

    def _build_question_for_gap(self, category: str) -> tuple[str, str]:
        templates = {
            "gostos": ("Eco", "Qual assunto, tecnologia ou tipo de conteúdo mais te prende a atenção ultimamente?"),
            "habitos": ("Nexo", "Qual é o horário do dia em que você costuma render melhor para estudar ou programar?"),
            "hobbies": ("Faísca", "Fora trabalho e estudos, qual hobby você tem curtido mais nas últimas semanas?"),
            "objetivos": ("Forja", "Qual é o principal objetivo ou projeto que você quer destravar este mês?"),
        }
        return templates.get(category, ("Dúvida", "O que você gostaria que eu acompanhasse melhor para te ajudar?"))

    def run_cycle(self) -> Dict[str, Any]:
        now = time.time()
        profile = self.store.get_profile()
        discoveries_added = 0

        top_terms = [
            item["value"]
            for cat in ("objetivos", "gostos", "hobbies")
            for item in profile.get(cat, [])[:2]
        ]

        if self.research_fn and top_terms:
            for term in top_terms[:2]:
                last_key = f"cooldown_news:{self.store._norm(term)}"
                last_ts = float(self.store.get_state(last_key, 0.0) or 0.0)
                if now - last_ts < self.config.cooldown_seconds:
                    continue
                for res in (self.research_fn(term) or [])[:2]:
                    if self.store.save_discovery(
                        agent="Nexo",
                        kind="novidade",
                        title=res.get("title", f"Novidade sobre {term}"),
                        summary=res.get("summary", ""),
                        url=res.get("url"),
                    ):
                        discoveries_added += 1
                self.store.set_state(last_key, now)

        loc = self.location_fn() if self.location_fn else None
        local_checked = False
        loc_name = (loc or {}).get("name") or (loc or {}).get("city")
        if loc and loc_name and (loc.get("authorized", True) or loc.get("source") in ("gps", "manual", "ip")):
            local_checked = True
            if self.research_fn and top_terms:
                query = f"{top_terms[0]} eventos ou oportunidades em {loc_name}"
                for res in (self.research_fn(query) or [])[:2]:
                    if self.store.save_discovery(
                        agent="Faísca",
                        kind="oportunidade_local",
                        title=res.get("title", f"Oportunidade em {loc_name}"),
                        summary=res.get("summary", ""),
                        url=res.get("url"),
                        location_label=str(loc_name),
                    ):
                        discoveries_added += 1

        gap = self._pick_profile_gap()
        agent, q_text = self._build_question_for_gap(gap)
        created_q = self.store.create_question_if_allowed(
            agent=agent,
            category=gap,
            question=q_text,
            max_pending=self.config.max_pending_questions,
        )

        self.store.set_state("last_cycle_at", now)
        return {
            "discoveries_added": discoveries_added,
            "local_checked": local_checked,
            "question_created": created_q is not None,
            "timestamp": now,
        }

    async def _loop(self) -> None:
        while not self._stop_event.is_set():
            if self.config.enabled:
                await asyncio.to_thread(self.run_cycle)
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=self.config.interval_seconds)
            except asyncio.TimeoutError:
                continue

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._stop_event.clear()
            self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        self._stop_event.set()
        if self._task:
            await self._task