import os
from pathlib import Path

from . import db, text


def clean(token):
    return token.strip().strip("\"'`").strip()


def set_alias(name, path):
    p = Path(os.path.expanduser(clean(path))).resolve()
    if not p.is_dir():
        return None
    db.run(
        "INSERT INTO aliases(name,path) VALUES(?,?) ON CONFLICT(name) DO UPDATE SET path=excluded.path",
        (text.norm(name), str(p)),
    )
    return p


def remove_alias(name):
    return db.run("DELETE FROM aliases WHERE name=?", (text.norm(name),)).rowcount > 0


def aliases():
    return db.rows("SELECT name,path FROM aliases ORDER BY name")


def resolve(token):
    t = clean(token)
    if not t:
        return None
    a = db.row("SELECT path FROM aliases WHERE name=?", (text.norm(t),))
    if a:
        return Path(a["path"])
    if t.startswith(("~", "/", ".")) or (len(t) > 2 and t[1] == ":"):
        p = Path(os.path.expanduser(t)).resolve()
        return p if p.exists() else None
    return None
