import difflib
import math

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from . import db, text

DEFINITION_RELATIONS = ("é", "definição", "significa", "são")

_index = {"gen": -1, "dirty": True, "vec": None, "mat": None, "rows": []}


def _dirty():
    _index["dirty"] = True


def node(name, force=False):
    key = text.norm(name)
    if key and (force or not text.is_noise(name)):
        db.run(
            "INSERT OR IGNORE INTO nodes(norm,name,created_at) VALUES(?,?,?)",
            (key, text.canon(name), db.stamp()),
        )
    return key


def display(key):
    r = db.row("SELECT name FROM nodes WHERE norm=?", (key,))
    return r["name"] if r else key


def learn(subject, relation, obj, source="usuario", delta=1.0):
    # O que o usuário ensina explicitamente vale sempre; o que é extraído sozinho
    # (estudo, agentes) passa pelo filtro de ruído.
    user = source == "usuario"
    rel = text.canon(relation).lower()
    target = text.canon(obj)
    if not rel or not target:
        return None
    if not user and (text.is_noise(subject) or (rel == "relaciona-se com" and text.is_noise(target))):
        return None
    subj = node(subject, force=user)
    if not subj:
        return None
    if len(target) <= 40:
        node(target, force=user)
    db.run(
        "INSERT INTO edges(subject,relation,object,weight,source,updated_at) VALUES(?,?,?,?,?,?) "
        "ON CONFLICT(subject,relation,object) DO UPDATE SET "
        "weight=weight+excluded.weight, updated_at=excluded.updated_at",
        (subj, rel, target, delta, source, db.stamp()),
    )
    _dirty()
    r = db.row(
        "SELECT id FROM edges WHERE subject=? AND relation=? AND object=?",
        (subj, rel, target),
    )
    return r["id"] if r else None


def adjust(edge_ids, delta):
    for i in edge_ids or []:
        db.run(
            "UPDATE edges SET weight=MAX(0.05, weight+?), updated_at=? WHERE id=?",
            (delta, db.stamp(), i),
        )
    _dirty()


def forget(subject, relation=None):
    key = text.norm(text.canon(subject))
    if relation:
        db.run("DELETE FROM edges WHERE subject=? AND relation=?", (key, relation))
    else:
        db.run("DELETE FROM edges WHERE subject=?", (key,))
    _dirty()


def fact_sentence(r):
    name = r.get("sname") or display(r["subject"])
    rel, obj = r["relation"], r["object"]
    if rel == "definição":
        return obj if obj.endswith((".", "!", "?")) else obj + "."
    if rel == "criado em":
        return f"{name} foi criado em {obj}."
    if rel == "criado por":
        return f"{name} foi criado por {obj}."
    if rel == "relaciona-se com":
        return f"{name} se relaciona com {obj}."
    return f"{name} {rel} {obj}" + ("" if obj.endswith((".", "!", "?")) else ".")


def facts(subject, limit=30, exclude_relations=()):
    key = text.norm(text.canon(subject))
    out = db.rows(
        "SELECT e.*, COALESCE(n.name, e.subject) AS sname FROM edges e "
        "LEFT JOIN nodes n ON n.norm=e.subject WHERE e.subject=? "
        "ORDER BY e.weight DESC, e.id DESC LIMIT ?",
        (key, limit),
    )
    return [r for r in out if r["relation"] not in exclude_relations]


def concepts(subject, limit=10):
    key = text.norm(text.canon(subject))
    out = db.rows(
        "SELECT object FROM edges WHERE subject=? AND relation='relaciona-se com' "
        "ORDER BY weight DESC LIMIT ?",
        (key, limit),
    )
    return [r["object"] for r in out if not text.is_noise(r["object"])]


def resolve(term):
    key = text.norm(text.canon(term))
    if not key:
        return None
    if db.row("SELECT 1 AS x FROM edges WHERE subject=? LIMIT 1", (key,)):
        return key
    subjects = [r["subject"] for r in db.rows("SELECT DISTINCT subject FROM edges")]
    close = difflib.get_close_matches(key, subjects, n=1, cutoff=0.86)
    return close[0] if close else None


def define(term):
    key = resolve(term)
    if not key:
        return None
    marks = ",".join("?" * len(DEFINITION_RELATIONS))
    found = db.rows(
        "SELECT e.*, COALESCE(n.name, e.subject) AS sname FROM edges e "
        "LEFT JOIN nodes n ON n.norm=e.subject "
        f"WHERE e.subject=? AND e.relation IN ({marks}) ORDER BY e.weight DESC, e.id ASC LIMIT 4",
        (key, *DEFINITION_RELATIONS),
    )
    parts, ids, seen = [], [], set()
    for r in found:
        s = fact_sentence(r)
        sig = text.norm(s)[:60]
        if sig in seen:
            continue
        seen.add(sig)
        parts.append(s)
        ids.append(r["id"])
        if len(parts) == 2:
            break
    if not parts:
        return None
    return text.clip_sentences(" ".join(parts), 380), ids


def _build():
    if _index["gen"] != db.generation:
        _index["dirty"] = True
        _index["gen"] = db.generation
    if not _index["dirty"]:
        return
    rows = db.rows(
        "SELECT e.*, COALESCE(n.name, e.subject) AS sname FROM edges e "
        "LEFT JOIN nodes n ON n.norm=e.subject LIMIT 50000"
    )
    _index["rows"] = rows
    _index["vec"] = _index["mat"] = None
    if rows:
        docs = [f"{r['sname']} {r['relation']} {r['object']}" for r in rows]
        try:
            vec = TfidfVectorizer(analyzer=text.keywords)
            _index["mat"] = vec.fit_transform(docs)
            _index["vec"] = vec
        except ValueError:
            pass
    _index["dirty"] = False


def search(query, k=3, min_score=0.3):
    _build()
    if _index["vec"] is None:
        return []
    q = _index["vec"].transform([query])
    if q.nnz == 0:
        return []
    sims = cosine_similarity(q, _index["mat"]).ravel()
    scored = []
    for i, s in enumerate(sims):
        if s <= 0:
            continue
        r = _index["rows"][i]
        scored.append((s * (1 + 0.15 * math.log1p(r["weight"])), r))
    scored.sort(key=lambda t: t[0], reverse=True)
    return [{"score": s, **r} for s, r in scored[:k] if s >= min_score]


def clean_noise():
    """Apaga nós/arestas/conhecimento de ruído (gírias, números, anos, palavras genéricas).

    Fatos ensinados pelo usuário (source='usuario') são preservados. Também remove
    arestas órfãs (cujo sujeito não tem mais nó).
    """
    protected = {
        r["subject"] for r in db.rows("SELECT DISTINCT subject FROM edges WHERE source='usuario'")
    }
    bad_nodes = [
        r["norm"]
        for r in db.rows("SELECT norm,name FROM nodes")
        if text.is_noise(r["name"]) and r["norm"] not in protected
    ]
    removed = {"nodes": 0, "edges": 0, "knowledge": 0}
    with db._lock:
        c = db.conn()
        for key in bad_nodes:
            removed["nodes"] += c.execute("DELETE FROM nodes WHERE norm=?", (key,)).rowcount
            removed["edges"] += c.execute(
                "DELETE FROM edges WHERE subject=? AND source!='usuario'", (key,)
            ).rowcount
        for r in c.execute(
            "SELECT id,object FROM edges WHERE relation='relaciona-se com' AND source!='usuario'"
        ).fetchall():
            if text.is_noise(r["object"]):
                removed["edges"] += c.execute("DELETE FROM edges WHERE id=?", (r["id"],)).rowcount
        removed["edges"] += c.execute(
            "DELETE FROM edges WHERE subject NOT IN (SELECT norm FROM nodes)"
        ).rowcount
        for r in c.execute("SELECT id,term FROM knowledge WHERE kind='conceito'").fetchall():
            if text.is_noise(r["term"]):
                removed["knowledge"] += c.execute("DELETE FROM knowledge WHERE id=?", (r["id"],)).rowcount
        removed["knowledge"] += c.execute(
            "DELETE FROM knowledge WHERE kind='giria' AND source='debate'"
        ).rowcount
        c.commit()
    _dirty()
    return removed


def stats():
    n = db.row("SELECT COUNT(*) AS c FROM nodes")["c"]
    e = db.row("SELECT COUNT(*) AS c FROM edges")["c"]
    top = db.rows(
        "SELECT e.*, COALESCE(n.name, e.subject) AS sname FROM edges e "
        "LEFT JOIN nodes n ON n.norm=e.subject ORDER BY e.weight DESC LIMIT 10"
    )
    return {"nodes": n, "edges": e, "top": [{"text": fact_sentence(r), "weight": r["weight"]} for r in top]}
