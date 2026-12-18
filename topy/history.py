"""Histórico do chat em SQLite: conversas e mensagens (a conversa atual fica em settings)."""

import json

from . import db, replies, text

KEEP = ("id", "intent", "sources", "help", "graph_file")


def _exists(cid):
    return bool(cid) and db.row("SELECT 1 AS x FROM conversations WHERE id=?", (cid,)) is not None


def _count(cid):
    return db.row("SELECT COUNT(*) AS c FROM chat_messages WHERE conversation_id=?", (cid,))["c"]


def current_id():
    cid = db.get_setting("current_conversation")
    return cid if _exists(cid) else new()


def new():
    """Começa uma conversa vazia (a atual vai pro histórico). Reaproveita a atual se já estiver vazia."""
    cid = db.get_setting("current_conversation")
    if _exists(cid) and _count(cid) == 0:
        return cid
    now = db.stamp()
    cid = db.run("INSERT INTO conversations(title,created_at,updated_at) VALUES('',?,?)", (now, now)).lastrowid
    db.set_setting("current_conversation", cid)
    return cid


def add(role, body, payload=None):
    cid = current_id()
    keep = {k: v for k, v in (payload or {}).items() if k in KEEP}
    now = db.stamp()
    db.run(
        "INSERT INTO chat_messages(conversation_id,role,text,payload,created_at) VALUES(?,?,?,?,?)",
        (cid, role, body, json.dumps(keep, ensure_ascii=False) if keep else None, now),
    )
    db.run("UPDATE conversations SET updated_at=? WHERE id=?", (now, cid))
    if role == "user":
        db.run(
            "UPDATE conversations SET title=? WHERE id=? AND title=''", (text.clip(body, 60), cid)
        )
    return cid


def record(user_text, reply):
    """Grava a troca (mensagem do usuário, se houver, e a resposta do Topy)."""
    if user_text and user_text.strip():
        add("user", user_text)
    d = reply.get("data") or {}
    add(
        "assistant",
        reply["text"],
        {
            "id": reply.get("id"),
            "intent": reply.get("intent"),
            "sources": reply.get("sources") or [],
            "help": bool(d.get("help")),
            "graph_file": d.get("graph_file"),
        },
    )


def messages(cid=None, limit=500):
    cid = cid or current_id()
    out = []
    for r in db.rows(
        "SELECT * FROM (SELECT * FROM chat_messages WHERE conversation_id=? ORDER BY id DESC LIMIT ?) ORDER BY id",
        (cid, limit),
    ):
        p = json.loads(r["payload"]) if r["payload"] else {}
        extra = {"id": p.get("id"), "sources": p.get("sources") or []}
        if p.get("help"):
            extra["data"] = {"help": replies.HELP_CATEGORIES}
        if p.get("graph_file"):
            extra.setdefault("data", {})["graph_file"] = p["graph_file"]
        out.append({"id": r["id"], "role": r["role"], "text": r["text"], "time": r["created_at"], "extra": extra})
    return out


def conversations(limit=50):
    return db.rows(
        "SELECT c.id, c.title, c.updated_at, COUNT(m.id) AS count FROM conversations c "
        "JOIN chat_messages m ON m.conversation_id=c.id GROUP BY c.id ORDER BY c.updated_at DESC, c.id DESC LIMIT ?",
        (limit,),
    )


def open_(cid):
    if not _exists(cid):
        return None
    db.set_setting("current_conversation", cid)
    return cid


def delete(cid):
    if not _exists(cid):
        return False
    db.run("DELETE FROM chat_messages WHERE conversation_id=?", (cid,))
    db.run("DELETE FROM conversations WHERE id=?", (cid,))
    if db.get_setting("current_conversation") == cid:
        db.set_setting("current_conversation", None)
    return True
