import json
import math
import re
from datetime import datetime

from . import autonomy, brain, config, db, text

DIMENSIONS = ("interesse", "hobby", "objetivo", "habito", "aversao", "preferencia")
TARGETS = {"interesse": 5, "hobby": 3, "objetivo": 2, "habito": 3}
HALF_LIFE_DAYS = {"interesse": 60, "hobby": 90, "objetivo": 150, "habito": 30, "aversao": 180, "preferencia": 120}
SOURCE_RANK = {"observado": 0, "declarado": 1, "resposta": 2}
SOURCE_PRIOR = {"observado": 0.35, "declarado": 0.85, "resposta": 0.9}
SOURCE_GAIN = {"observado": 0.12, "declarado": 0.5, "resposta": 0.6}
PREFIX = {
    "interesse": "Gosta de", "hobby": "Tem como hobby", "objetivo": "Tem como objetivo",
    "habito": "Costuma", "aversao": "Não gosta de", "preferencia": "Prefere",
}
MIN_WEIGHT = 0.06
LABELS = {"interesse": "Interesses", "hobby": "Hobbies", "objetivo": "Objetivos", "habito": "Hábitos",
          "aversao": "Aversões", "preferencia": "Preferências"}

SENSITIVE = re.compile(
    r"\b(?:depress\w*|ansiedade|suicid\w*|doenca\w*|diagnostic\w*|remedio\w*|medicament\w*|terapia|psicolog\w*|"
    r"cancer|hiv|gravidez|gravida|religia\w*|igreja|deus|crente|ateu|ateia|partido|eleicao|eleicoes|votar|voto|"
    r"bolsonar\w*|lula|politic\w*|sexual\w*|sexo|gay|lesbic\w*|trans|bissexual|namor\w*|divorci\w*|"
    r"salario|divida\w*|emprestimo|raca|racial|preso|presa|crime\w*|tribunal|advogad\w*|estupro|abuso)\b"
)
SECRET = re.compile(
    r"(?:\bsk-[A-Za-z0-9_-]{12,}|\bghp_[A-Za-z0-9]{20,}|\bAKIA[0-9A-Z]{12,}|\bxox[abp]-[A-Za-z0-9-]{10,}|"
    r"[A-Za-z0-9+/_-]{32,}|[\w.+-]+@[\w-]+\.[\w.-]+|\b\d{3}\.?\d{3}\.?\d{3}-?\d{2}\b|\b(?:\d[ -]?){13,19}\b|"
    r"\b(?:senha|password|passwd|token|api[_ -]?key|secret)\s*[:=])",
    re.I,
)

_VALUE = r"(?P<v>[^,.;!?\n]{2,70})"
_ART = re.compile(r"^(?:o|a|os|as|um|uma|uns|umas|de|do|da|dos|das|em|no|na|nos|nas|por|pra|para|com|muito|demais)\s+")
_TAIL = re.compile(
    r"\s+(?:demais|muito|bastante|pra\s+caramba|mesmo|hein|ne|tambem|sempre|atualmente|ultimamente|agora|"
    r"por\s+enquanto|la\s+pelas?\s+.*|todo\s+dia|todos\s+os\s+dias|desde\s+.*|porque\s+.*|mas\s+.*|pois\s+.*)$"
)
_SPLIT = re.compile(r"\s*(?:,|;|\s+e\s+|\s+ou\s+|\s*/\s*)\s*")
_VERB_MAP = {"corro": "corrida", "nado": "natação", "pedalo": "ciclismo", "caminho": "caminhada", "surfo": "surf"}

PATTERNS = [
    ("aversao", "declarado", re.compile(
        r"\b(?:nao\s+gosto|nao\s+curto|nao\s+suporto|odeio|detesto|nao\s+tenho\s+interesse)\s+(?:muito\s+)?(?:de\s+|em\s+|por\s+)?" + _VALUE)),
    ("interesse", "declarado", re.compile(
        r"(?<!nao\s)(?<!nunca\s)\b(?:gosto|curto|adoro|amo|aprecio|sou\s+apaixonad[oa]|sou\s+fa)\s+(?:muito\s+|demais\s+)?(?:de\s+|por\s+|pelo\s+|pela\s+)?" + _VALUE)),
    ("interesse", "declarado", re.compile(
        r"\b(?:me\s+interesso|tenho\s+(?:muito\s+)?interesse|estou\s+interessad[oa]|ando\s+curtindo)\s+(?:muito\s+)?(?:em\s+|por\s+|pelo\s+|pela\s+)?" + _VALUE)),
    ("interesse", "declarado", re.compile(r"\b(?:estou|to|ando)\s+(?:estudando|aprendendo|pesquisando)\s+" + _VALUE)),
    ("hobby", "declarado", re.compile(
        r"\b(?:meu|minha)\s+(?:hobby|hobbie|passatempo)(?:\s+favorito)?\s+(?:e|eh|sao)\s+" + _VALUE)),
    ("hobby", "declarado", re.compile(
        r"\b(?:nas\s+horas\s+vagas|no\s+tempo\s+livre|nos\s+fins?\s+de\s+semana|pra\s+relaxar|para\s+relaxar)\s*,?\s+(?:eu\s+)?" + _VALUE)),
    ("hobby", "declarado", re.compile(r"\beu\s+(?:pratico|jogo|toco|treino|colecion[oa]|desenho|pinto|cozinho|fotografo)\s+"
        r"(?!de\s+(?:manha|tarde|noite|madrugada)|a\s+noite|cedo|tarde|as\s+\d)" + _VALUE)),
    ("hobby", "declarado", re.compile(r"\beu\s+(?P<v>corro|nado|pedalo|caminho|surfo)\b")),
    ("objetivo", "declarado", re.compile(
        r"\b(?:meu|minha)\s+(?:objetivo|sonho|meta|plano)(?:\s+principal)?\s+(?:e|eh)\s+" + _VALUE)),
    ("objetivo", "declarado", re.compile(
        r"\bquero\s+(?:muito\s+)?(?P<v>(?:ser|virar|aprender|dominar|conseguir|passar\s+em|trabalhar\s+(?:com|como|na|no)|"
        r"montar|criar|lancar|entrar\s+(?:em|na|no)|fazer)\s+[^,.;!?\n]{2,60})")),
    ("objetivo", "declarado", re.compile(r"\b(?:pretendo|planejo|estou\s+me\s+preparando\s+(?:para|pra))\s+" + _VALUE)),
    ("habito", "declarado", re.compile(r"\b(?:costumo|geralmente|normalmente)\s+" + _VALUE)),
    ("habito", "declarado", re.compile(
        r"\b(?P<v>(?:acordo|durmo|treino|estudo|trabalho|programo|leio|corro)\s+(?:todo\s+dia\s+|sempre\s+)?"
        r"(?:(?:as|às)\s+\d{1,2}\s*h?(?:\s*\d{2})?|de\s+manha|de\s+tarde|de\s+noite|a\s+noite|cedo|tarde|de\s+madrugada))")),
]

COMMAND_TOPICS = [
    re.compile(r"^(?:estude|estudar|estuda)\s+(?:sobre\s+)?(?P<t>.+)$"),
    re.compile(r"^(?:agende|agendar|programe)\s+(?:o\s+)?estudo\s+(?:de|sobre)\s+(?P<t>.+)$"),
    re.compile(r"^(?:pesquise|pesquisa|pesquisar|busque|buscar|procure)\s+(?:por\s+|sobre\s+)?(?P<t>.+)$"),
    re.compile(r"^(?:noticias?|manchetes?)\s*(?:sobre|de|do|da|dos|das)?\s*(?P<t>.+)$"),
    re.compile(r"^(?:treine|treinar|debate|debatam)\s+(?:os\s+agentes\s+)?(?:sobre\s+)(?P<t>.+)$"),
]


def now_():
    return config.now()


def key_of(label):
    return text.norm(label)


def sensitive(raw):
    return bool(SENSITIVE.search(text.fold(raw or "")))


def has_secret(raw):
    return bool(SECRET.search(raw or ""))


def clean_label(raw):
    s = " ".join((raw or "").split()).strip(" .,;:!?\"'")
    while True:
        low = text.fold(s)
        m = _ART.match(low)
        if not m or len(low) <= m.end():
            break
        s = s[m.end():]
    low = text.fold(s)
    m = _TAIL.search(low)
    if m:
        s = s[: m.start()]
    return s.strip(" .,;:!?\"'")


def valid_label(label):
    if not label or len(label) < 2 or len(label) > 60:
        return False
    if len(label.split()) > 6 or re.search(r"\d{4,}", label):
        return False
    if text.is_noise(label) or sensitive(label) or has_secret(label):
        return False
    return True


def split_items(raw, limit=6):
    parts = [clean_label(p) for p in _SPLIT.split(raw or "")]
    out, seen = [], set()
    for p in parts:
        if valid_label(p) and key_of(p) not in seen:
            seen.add(key_of(p))
            out.append(p)
        if len(out) >= limit:
            break
    return out


def decay_factor(dimension, last_seen, now=None):
    try:
        days = max(0.0, ((now or now_()) - datetime.fromisoformat(last_seen)).total_seconds() / 86400)
    except (TypeError, ValueError):
        return 1.0
    return 0.5 ** (days / HALF_LIFE_DAYS.get(dimension, 60))


def current_weight(row, now=None):
    return round(row["weight"] * decay_factor(row["dimension"], row["last_seen"], now), 4)


def confidence_of(source, evidence, weight):
    prior = SOURCE_PRIOR.get(source, 0.35)
    base = 1 - (1 - prior) * math.exp(-0.5 * max(0, evidence - 1))
    return round(min(0.97, base * (0.75 + 0.25 * min(1.0, weight * 2))), 3)


def _row(dimension, label):
    return db.row("SELECT * FROM profile_signals WHERE dimension=? AND key=?", (dimension, key_of(label)))


def signal(dimension, label, source="observado", strength=1.0, now=None):
    if dimension not in DIMENSIONS:
        return None
    label = clean_label(label)
    if not valid_label(label):
        return None
    now = now or now_()
    stamp = now.isoformat(timespec="seconds")
    existing = _row(dimension, label)
    gain = SOURCE_GAIN.get(source, 0.12) * strength
    if existing:
        w = existing["weight"] * decay_factor(dimension, existing["last_seen"], now)
        w = min(1.0, w + gain * (1 - w))
        evidence = existing["evidence"] + 1
        best = source if SOURCE_RANK.get(source, 0) > SOURCE_RANK.get(existing["source"], 0) else existing["source"]
        db.run(
            "UPDATE profile_signals SET weight=?, evidence=?, confidence=?, source=?, active=1, last_seen=? WHERE id=?",
            (round(w, 4), evidence, confidence_of(best, evidence, w), best, stamp, existing["id"]),
        )
        sid = existing["id"]
    else:
        w = min(1.0, 0.15 + gain)
        db.run(
            "INSERT INTO profile_signals(dimension,key,label,weight,evidence,confidence,source,active,first_seen,last_seen) "
            "VALUES(?,?,?,?,?,?,?,1,?,?)",
            (dimension, key_of(label), label, round(w, 4), 1, confidence_of(source, 1, w), source, stamp, stamp),
        )
        sid = _row(dimension, label)["id"]
    _resolve_conflicts(dimension, label, source)
    row = db.row("SELECT * FROM profile_signals WHERE id=?", (sid,))
    if source in ("declarado", "resposta"):
        sync_graph(row)
    return row


def _resolve_conflicts(dimension, label, source):
    key = key_of(label)
    if dimension == "aversao":
        for dim in ("interesse", "hobby"):
            other = db.row("SELECT * FROM profile_signals WHERE dimension=? AND key=? AND active=1", (dim, key))
            if other and SOURCE_RANK.get(other["source"], 0) <= SOURCE_RANK.get(source, 0):
                db.run("UPDATE profile_signals SET active=0 WHERE id=?", (other["id"],))
                unsync_graph(other)
    elif dimension in ("interesse", "hobby") and source != "observado":
        other = db.row("SELECT * FROM profile_signals WHERE dimension='aversao' AND key=? AND active=1", (key,))
        if other:
            db.run("UPDATE profile_signals SET active=0 WHERE id=?", (other["id"],))
            unsync_graph(other)


def graph_sentence(row):
    return text.canon(f"{PREFIX.get(row['dimension'], 'Registro:')} {row['label']}")


def sync_graph(row):
    if row["confidence"] >= 0.8 and row["active"]:
        brain.learn("usuario", "perfil", graph_sentence(row), "usuario", 1.0)
        db.run("UPDATE edges SET source='perfil' WHERE subject='usuario' AND relation='perfil' AND object=?", (graph_sentence(row),))


def unsync_graph(row):
    db.run("DELETE FROM edges WHERE subject='usuario' AND relation='perfil' AND object=?", (graph_sentence(row),))
    brain._dirty()


def adjust(label, delta, dimensions=("interesse", "hobby", "objetivo")):
    changed = 0
    key = key_of(label)
    for dim in dimensions:
        r = db.row("SELECT * FROM profile_signals WHERE dimension=? AND key=?", (dim, key))
        if not r:
            continue
        step = delta * 0.5 if delta < 0 and r["source"] in ("declarado", "resposta") else delta
        w = max(0.0, min(1.0, current_weight(r) + step))
        active = 1 if w >= MIN_WEIGHT else 0
        db.run("UPDATE profile_signals SET weight=?, active=?, last_seen=? WHERE id=?", (round(w, 4), active, db.stamp(), r["id"]))
        if not active:
            unsync_graph(r)
        changed += 1
    return changed


def get(sid):
    return db.row("SELECT * FROM profile_signals WHERE id=?", (sid,))


def deactivate(sid):
    r = get(sid)
    if not r:
        return False
    db.run("UPDATE profile_signals SET active=0 WHERE id=?", (sid,))
    unsync_graph(r)
    return True


def forget(sid):
    r = get(sid)
    if not r:
        return False
    db.run("DELETE FROM profile_signals WHERE id=?", (sid,))
    unsync_graph(r)
    return True


def forget_label(label):
    key = key_of(label)
    rows = db.rows("SELECT * FROM profile_signals WHERE key=?", (key,))
    for r in rows:
        forget(r["id"])
    return len(rows)


def active(dimension=None, min_weight=MIN_WEIGHT, now=None):
    now = now or now_()
    sql = "SELECT * FROM profile_signals WHERE active=1"
    params = ()
    if dimension:
        sql += " AND dimension=?"
        params = (dimension,)
    out = []
    for r in db.rows(sql, params):
        r["current"] = current_weight(r, now)
        r["score"] = round(r["current"] * r["confidence"], 4)
        if r["current"] >= min_weight:
            out.append(r)
    return sorted(out, key=lambda r: (-r["score"], r["label"]))


def top_labels(n=5, dimensions=("interesse", "hobby", "objetivo"), now=None):
    rows = [r for r in active(now=now) if r["dimension"] in dimensions]
    return rows[:n]


def maintain(now=None):
    now = now or now_()
    pruned = 0
    for r in db.rows("SELECT * FROM profile_signals WHERE active=1"):
        if current_weight(r, now) < MIN_WEIGHT:
            db.run("UPDATE profile_signals SET active=0 WHERE id=?", (r["id"],))
            unsync_graph(r)
            pruned += 1
    return pruned


def coverage(now=None):
    now = now or now_()
    rows = active(now=now)
    out = {}
    for dim, target in TARGETS.items():
        have = len([r for r in rows if r["dimension"] == dim and r["confidence"] >= 0.5])
        out[dim] = {"have": have, "target": target, "deficit": round(max(0, target - have) / target, 3)}
    return out


def fit(raw, now=None):
    words = set(text.keywords(raw or ""))
    if not words:
        return 0.0
    total = 0.0
    for r in active(now=now):
        if r["dimension"] == "aversao":
            if set(text.keywords(r["label"])) and set(text.keywords(r["label"])) <= words:
                return 0.0
            continue
        if r["dimension"] not in ("interesse", "hobby", "objetivo"):
            continue
        lw = set(text.keywords(r["label"]))
        if lw and lw <= words:
            total += r["score"]
        elif lw and len(lw & words) / len(lw) >= 0.5:
            total += 0.5 * r["score"]
    return round(min(1.0, total), 3)


def aversions():
    return {r["key"] for r in active("aversao")}


def _recover(original, folded, span):
    return original[span[0]:span[1]] if len(original) == len(folded) else folded[span[0]:span[1]]


def extract(message):
    raw = message or ""
    if len(raw) > 600 or has_secret(raw) or sensitive(raw):
        return []
    folded = text.fold(raw)
    found, seen = [], set()
    for dimension, source, rx in PATTERNS:
        for m in rx.finditer(folded):
            value = _recover(raw, folded, m.span("v"))
            low = text.fold(value)
            if dimension == "hobby" and low in _VERB_MAP:
                items = [_VERB_MAP[low]]
            elif dimension == "habito":
                items = [clean_label(value)]
            elif dimension == "objetivo":
                items = [clean_label(value)]
            else:
                items = split_items(value, 3)
            for item in items:
                if not valid_label(item):
                    continue
                k = (dimension, key_of(item))
                if k in seen:
                    continue
                seen.add(k)
                found.append((dimension, item, source))
    return found


def activity_hours():
    return db.get_setting("auto_activity", {}) or {}


def record_activity(now=None):
    hist = activity_hours()
    h = str((now or now_()).hour)
    hist[h] = hist.get(h, 0) + 1
    if sum(hist.values()) > 4000:
        hist = {k: v // 2 for k, v in hist.items()}
    db.set_setting("auto_activity", hist)


def active_periods(min_events=20):
    hist = activity_hours()
    total = sum(hist.values())
    if total < min_events:
        return {}
    groups = {
        "de manhã": range(5, 12), "de tarde": range(12, 18), "de noite": range(18, 24), "de madrugada": range(0, 5),
    }
    out = {}
    for name, hours in groups.items():
        share = sum(hist.get(str(h), 0) for h in hours) / total
        out[name] = round(share, 3)
    return out


def peak_period(min_events=20, min_share=0.45):
    periods = active_periods(min_events)
    if not periods:
        return None
    name, share = max(periods.items(), key=lambda kv: kv[1])
    return (name, share) if share >= min_share else None


def good_hour(now=None, min_events=30):
    hist = activity_hours()
    if sum(hist.values()) < min_events:
        return True
    h = (now or now_()).hour
    at = lambda x: hist.get(str(x % 24), 0)
    near = at(h) + 0.5 * (at(h - 1) + at(h + 1))
    return near >= 0.2 * max(hist.values())


def command_topic(folded):
    for rx in COMMAND_TOPICS:
        m = rx.match(folded)
        if m:
            t = clean_label(m.group("t"))
            return t if valid_label(t) else None
    return None


def observe(message, now=None):
    now = now or now_()
    if not autonomy.allowed("aprender", now):
        return []
    record_activity(now)
    learned = []
    for dimension, label, source in extract(message):
        row = signal(dimension, label, source, now=now)
        if row:
            learned.append({"dimension": dimension, "label": row["label"], "source": source})
    folded = re.sub(r"[^a-z0-9\s]", " ", text.fold(message or "")).strip()
    folded = " ".join(folded.split())
    topic = command_topic(folded)
    if topic and not sensitive(topic) and not has_secret(message or ""):
        row = signal("interesse", topic, "observado", now=now)
        if row:
            learned.append({"dimension": "interesse", "label": row["label"], "source": "observado"})
    if learned:
        autonomy.log("nexo", "aprendeu", ", ".join(f"{x['dimension']}: {x['label']}" for x in learned[:5]))
    return learned


def seed_history(now=None):
    done = set(db.get_setting("auto_seeded", []) or [])
    topics = []
    topics += [r["term"] for r in db.rows("SELECT term FROM knowledge WHERE kind='resumo' ORDER BY id DESC LIMIT 12")]
    topics += list(db.get_setting("study_topics", []) or [])
    added = []
    for t in topics:
        k = key_of(t)
        if k in done or not valid_label(clean_label(t)):
            continue
        done.add(k)
        if signal("interesse", t, "observado", strength=1.5, now=now):
            added.append(t)
    db.set_setting("auto_seeded", sorted(done))
    if added:
        autonomy.log("nexo", "semeou", "interesses a partir do histórico de estudo: " + ", ".join(added[:6]))
    return added


def derive_habits(now=None):
    peak = peak_period()
    if not peak:
        return None
    label = f"mais ativo {peak[0]}"
    existing = _row("habito", label)
    if existing and existing["active"]:
        signal("habito", label, "observado", strength=0.5, now=now)
        return None
    for r in db.rows("SELECT * FROM profile_signals WHERE dimension='habito' AND label LIKE 'mais ativo %' AND source='observado'"):
        db.run("DELETE FROM profile_signals WHERE id=?", (r["id"],))
    row = signal("habito", label, "observado", strength=2.0, now=now)
    return row


def level(conf):
    return "alta" if conf >= 0.75 else ("média" if conf >= 0.5 else "baixa")


def view(now=None):
    out = {}
    for r in active(now=now):
        out.setdefault(r["dimension"], []).append({
            "id": r["id"], "label": r["label"], "weight": r["current"], "confidence": r["confidence"],
            "level": level(r["confidence"]), "source": r["source"], "evidence": r["evidence"], "last_seen": r["last_seen"],
        })
    return out


def summary(now=None):
    v = view(now)
    if not v:
        return "Ainda não aprendi nada sobre você. Quando a autonomia estiver ativa, vou aprendendo pelo que você me contar e usar."
    lines = ["O que aprendi sobre você (confiança entre parênteses):"]
    for dim in DIMENSIONS:
        items = v.get(dim)
        if not items:
            continue
        lines.append(f"{LABELS[dim]}: " + ", ".join(f"{i['label']} ({i['level']})" for i in items[:8]) + ".")
    periods = active_periods()
    if periods:
        best = max(periods.items(), key=lambda kv: kv[1])
        lines.append(f"Você usa o Topy mais {best[0]} ({round(best[1] * 100)}% das interações).")
    lines.append("Dá pra corrigir: 'esqueça <algo>'. Pra apagar tudo: 'esqueça tudo'.")
    return "\n".join(lines)


def export():
    return {
        "exportado_em": db.stamp(),
        "sinais": db.rows("SELECT dimension,label,weight,evidence,confidence,source,active,first_seen,last_seen FROM profile_signals ORDER BY dimension,label"),
        "atividade_por_hora": activity_hours(),
        "perguntas": db.rows("SELECT agent,dimension,kind,question,status,answer,asked_at,answered_at FROM auto_questions ORDER BY id"),
        "descobertas": db.rows("SELECT agent,kind,topic,title,url,source,status,created_at FROM auto_feed ORDER BY id"),
        "configuracoes": autonomy.settings(),
    }


def dump_json():
    return json.dumps(export(), ensure_ascii=False, indent=2)
