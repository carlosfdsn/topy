import copy
import re
import threading
from datetime import datetime, timedelta

from . import config, db, text

PERMISSIONS = {
    "pesquisar": "pesquisar novidades na web sobre os seus interesses",
    "aprender": "aprender seus gostos, hábitos e objetivos a partir do uso",
    "perguntar": "fazer perguntas espontâneas para te conhecer melhor",
    "notificar": "enviar notificações e recomendações",
    "localizacao": "usar a localização autorizada para achar oportunidades próximas",
}

PERMISSION_ALIASES = {
    "pesquisar": "pesquisar", "pesquisa": "pesquisar", "web": "pesquisar", "internet": "pesquisar",
    "novidades": "pesquisar", "buscar": "pesquisar",
    "aprender": "aprender", "aprendizado": "aprender", "memoria": "aprender", "perfil": "aprender",
    "observar": "aprender",
    "perguntar": "perguntar", "perguntas": "perguntar", "curiosidade": "perguntar",
    "notificar": "notificar", "notificacoes": "notificar", "notificacao": "notificar", "avisos": "notificar",
    "alertas": "notificar",
    "localizacao": "localizacao", "local": "localizacao", "gps": "localizacao", "proximidade": "localizacao",
    "perto": "localizacao", "localizacao autorizada": "localizacao",
}

TASKS = ("manutencao", "pesquisa", "proximidade", "pergunta", "estudo")

DEFAULTS = {
    "enabled": False,
    "paused_until": None,
    "permissions": {name: False for name in PERMISSIONS},
    "quiet_start": "22:00",
    "quiet_end": "08:00",
    "max_notifications_day": 4,
    "max_questions_day": 2,
    "min_gap_minutes": 90,
    "question_gap_hours": 6,
    "radius_m": 3000,
    "intervals": {"manutencao": 1440, "pesquisa": 180, "proximidade": 240, "pergunta": 480, "estudo": 1440},
}

_HHMM = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")
LOC_SOURCES = ("gps", "ip", "manual")
_lock = threading.RLock()


def _merge(base, patch):
    out = copy.deepcopy(base)
    for k, v in (patch or {}).items():
        if k in out and isinstance(out[k], dict) and isinstance(v, dict):
            out[k] = _merge(out[k], v)
        elif k in out:
            out[k] = v
    return out


def settings():
    return _merge(DEFAULTS, db.get_setting("autonomy", {}) or {})


def save(s):
    db.set_setting("autonomy", s)
    return s


def resolve_permission(name):
    return PERMISSION_ALIASES.get(text.norm(name or ""))


def _parse_time(value):
    m = _HHMM.match(str(value or "").strip())
    return f"{int(m.group(1)):02d}:{m.group(2)}" if m else None


def update(patch):
    s = settings()
    errors = []
    for key in ("quiet_start", "quiet_end"):
        if key in patch:
            v = _parse_time(patch[key])
            if v:
                s[key] = v
            else:
                errors.append(f"{key} deve ser HH:MM")
    limits = {
        "max_notifications_day": (0, 20), "max_questions_day": (0, 10), "min_gap_minutes": (0, 720),
        "question_gap_hours": (0, 72), "radius_m": (500, 20000),
    }
    for key, (lo, hi) in limits.items():
        if key in patch:
            try:
                s[key] = max(lo, min(hi, int(patch[key])))
            except (TypeError, ValueError):
                errors.append(f"{key} deve ser um número")
    for task, minutes in (patch.get("intervals") or {}).items():
        if task in TASKS:
            try:
                s["intervals"][task] = max(15, min(10080, int(minutes)))
            except (TypeError, ValueError):
                errors.append(f"intervalo de {task} inválido")
    for name, value in (patch.get("permissions") or {}).items():
        if name in PERMISSIONS:
            s["permissions"][name] = bool(value)
    if "enabled" in patch:
        s["enabled"] = bool(patch["enabled"])
        if s["enabled"]:
            s["paused_until"] = None
    save(s)
    if not s["permissions"]["localizacao"]:
        clear_location()
    return s, errors


def now_():
    return config.now()


def paused(now=None):
    until = settings().get("paused_until")
    if not until:
        return False
    try:
        return (now or now_()) < datetime.fromisoformat(until)
    except ValueError:
        return False


def enabled(now=None):
    return bool(settings()["enabled"]) and not paused(now)


def allowed(permission, now=None):
    s = settings()
    return bool(s["enabled"]) and not paused(now) and bool(s["permissions"].get(permission))


def enable(grant_defaults=True):
    s = settings()
    s["enabled"] = True
    s["paused_until"] = None
    if grant_defaults:
        for name in ("pesquisar", "aprender", "perguntar", "notificar"):
            s["permissions"][name] = True
    save(s)
    log("sistema", "ativou", "autonomia ligada")
    return s


def disable():
    s = settings()
    s["enabled"] = False
    s["paused_until"] = None
    save(s)
    log("sistema", "desativou", "autonomia desligada")
    return s


def pause(minutes=240):
    s = settings()
    s["paused_until"] = (now_() + timedelta(minutes=max(1, int(minutes)))).isoformat(timespec="seconds")
    save(s)
    log("sistema", "pausou", f"pausada por {int(minutes)} min")
    return s


def resume():
    s = settings()
    s["paused_until"] = None
    save(s)
    log("sistema", "retomou", "autonomia retomada")
    return s


def grant(permission, value=True):
    if permission not in PERMISSIONS:
        raise KeyError(permission)
    s = settings()
    s["permissions"][permission] = bool(value)
    save(s)
    log("sistema", "permissao", f"{permission}: {'concedida' if value else 'revogada'}")
    if permission == "localizacao":
        if value:
            snapshot_location()
        else:
            clear_location()
    return s


def minutes_of(hhmm):
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def in_quiet_hours(now=None):
    s = settings()
    now = now or now_()
    cur = now.hour * 60 + now.minute
    a, b = minutes_of(s["quiet_start"]), minutes_of(s["quiet_end"])
    if a == b:
        return False
    return (a <= cur < b) if a < b else (cur >= a or cur < b)


def log(agent, action, detail="", status="ok"):
    db.run(
        "INSERT INTO auto_log(agent,action,detail,status,created_at) VALUES(?,?,?,?,?)",
        (agent, action, text.clip(detail, 400), status, db.stamp()),
    )
    db.run("DELETE FROM auto_log WHERE id <= (SELECT MAX(id) FROM auto_log) - 500")


def recent_log(limit=60):
    return db.rows("SELECT * FROM auto_log ORDER BY id DESC LIMIT ?", (limit,))


def _day_start(now=None):
    return (now or now_()).replace(hour=0, minute=0, second=0, microsecond=0).isoformat(timespec="seconds")


def notified_today(now=None):
    return (db.row("SELECT COUNT(*) AS c FROM auto_feed WHERE notified_at >= ?", (_day_start(now),)) or {}).get("c", 0)


def questions_today(now=None):
    return (db.row("SELECT COUNT(*) AS c FROM auto_questions WHERE asked_at >= ?", (_day_start(now),)) or {}).get("c", 0)


def last_notification(now=None):
    r = db.row("SELECT MAX(notified_at) AS t FROM auto_feed")
    return datetime.fromisoformat(r["t"]) if r and r["t"] else None


def last_question():
    r = db.row("SELECT MAX(asked_at) AS t FROM auto_questions")
    return datetime.fromisoformat(r["t"]) if r and r["t"] else None


def runs():
    return db.get_setting("autonomy_runs", {}) or {}


def mark_run(task, now=None):
    r = runs()
    r[task] = (now or now_()).isoformat(timespec="seconds")
    db.set_setting("autonomy_runs", r)


def due(task, now=None):
    last = runs().get(task)
    if not last:
        return True
    try:
        elapsed = ((now or now_()) - datetime.fromisoformat(last)).total_seconds() / 60
    except ValueError:
        return True
    return elapsed >= settings()["intervals"].get(task, 180)


def next_runs(now=None):
    now = now or now_()
    out = {}
    iv = settings()["intervals"]
    for task in TASKS:
        last = runs().get(task)
        if not last:
            out[task] = None
            continue
        try:
            out[task] = (datetime.fromisoformat(last) + timedelta(minutes=iv.get(task, 180))).isoformat(timespec="minutes")
        except ValueError:
            out[task] = None
    return out


def snapshot_location(loc=None):
    if not (settings()["enabled"] and settings()["permissions"]["localizacao"]):
        return None
    from . import context

    loc = loc or context.get_location()
    if not loc or loc.get("source") not in LOC_SOURCES:
        return None
    snap = {
        "name": loc.get("name", ""),
        "lat": round(float(loc["lat"]), 2),
        "lon": round(float(loc["lon"]), 2),
        "source": loc["source"],
        "at": db.stamp(),
    }
    db.set_setting("autonomy_location", snap)
    return snap


def clear_location():
    if db.get_setting("autonomy_location"):
        db.set_setting("autonomy_location", None)


def location():
    if not allowed("localizacao"):
        return None
    snap = db.get_setting("autonomy_location")
    if snap:
        return snap
    return snapshot_location()


def wipe():
    for table in ("profile_signals", "auto_questions", "auto_feed", "auto_log"):
        db.run(f"DELETE FROM {table}")
    for key in ("autonomy_runs", "autonomy_location", "auto_activity", "auto_seeded", "auto_topic_runs",
                "auto_blocked", "auto_planned"):
        db.set_setting(key, None)
    db.run("DELETE FROM edges WHERE subject='usuario' AND source='perfil'")
    from . import brain

    brain._dirty()
    log("sistema", "apagou", "perfil, perguntas, descobertas e registros apagados")


def status(now=None):
    s = settings()
    now = now or now_()
    loc = db.get_setting("autonomy_location")
    return {
        "enabled": s["enabled"],
        "active": enabled(now),
        "paused_until": s["paused_until"] if paused(now) else None,
        "permissions": s["permissions"],
        "descriptions": PERMISSIONS,
        "quiet_hours": {"start": s["quiet_start"], "end": s["quiet_end"], "now": in_quiet_hours(now)},
        "limits": {
            "max_notifications_day": s["max_notifications_day"],
            "max_questions_day": s["max_questions_day"],
            "min_gap_minutes": s["min_gap_minutes"],
            "question_gap_hours": s["question_gap_hours"],
            "radius_m": s["radius_m"],
        },
        "intervals": s["intervals"],
        "today": {"notificacoes": notified_today(now), "perguntas": questions_today(now)},
        "location": ({"name": loc["name"], "source": loc["source"], "precision": "~1 km"} if loc and s["permissions"]["localizacao"] else None),
        "next_runs": next_runs(now),
    }
