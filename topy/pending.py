import json
import secrets
from datetime import timedelta

from . import config, db


def create(kind, payload, label, minutes=10):
    token = secrets.token_urlsafe(8)
    now = config.now()
    db.run("DELETE FROM pending WHERE expires_at < ?", (now.isoformat(timespec="seconds"),))
    db.run(
        "INSERT INTO pending(token,kind,payload,label,created_at,expires_at) VALUES(?,?,?,?,?,?)",
        (
            token,
            kind,
            json.dumps(payload),
            label,
            now.isoformat(timespec="seconds"),
            (now + timedelta(minutes=minutes)).isoformat(timespec="seconds"),
        ),
    )
    return token


def take(token=None):
    now = config.now().isoformat(timespec="seconds")
    if token:
        r = db.row("SELECT * FROM pending WHERE token=? AND expires_at >= ?", (token, now))
    else:
        r = db.row("SELECT * FROM pending WHERE expires_at >= ? ORDER BY created_at DESC LIMIT 1", (now,))
    if not r:
        return None
    db.run("DELETE FROM pending WHERE token=?", (r["token"],))
    return {"token": r["token"], "kind": r["kind"], "payload": json.loads(r["payload"]), "label": r["label"]}


def has_any():
    now = config.now().isoformat(timespec="seconds")
    return db.row("SELECT 1 AS x FROM pending WHERE expires_at >= ? LIMIT 1", (now,)) is not None


def latest(kind):
    """Pendência mais recente de um tipo (sem consumir); None se não houver ou se expirou."""
    now = config.now().isoformat(timespec="seconds")
    r = db.row("SELECT * FROM pending WHERE kind=? AND expires_at >= ? ORDER BY created_at DESC, rowid DESC LIMIT 1", (kind, now))
    if not r:
        return None
    return {"token": r["token"], "kind": r["kind"], "payload": json.loads(r["payload"]), "label": r["label"]}


def drop(token):
    db.run("DELETE FROM pending WHERE token=?", (token,))
