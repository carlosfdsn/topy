"""Memória associativa do Topy.

Evolui o grafo de `brain` (sem duplicá-lo) com:
- confiabilidade por origem e por confirmações (fatos) ou por sucessos/falhas (experiências);
- experiências registradas com origem, resultado e conceitos associados;
- ativação espalhada (spreading activation) para recuperar conhecimento relacionado;
- recuperação por contexto e significado: TF-IDF de palavras + n-gramas de caracteres
  (morfologia: "programar" ~ "programação"), expansão pela vizinhança no grafo e
  termos recentes da conversa;
- detecção e resolução de contradições.

Tudo é determinístico e local; nenhuma API externa de LLM é usada.
"""

import difflib
import json
import math
import re
import time
from collections import deque

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from . import brain, db, oplog, text

# Confiabilidade a priori de cada origem (0..1).
ORIGIN_PRIOR = {
    "laboratorio": 0.95,
    "usuario": 0.85,
    "wikipedia": 0.75,
    "estudo": 0.65,
    "duckduckgo": 0.6,
    "raciocinio": 0.55,
    "web": 0.5,
    "debate": 0.4,
    "noticias": 0.35,
    "noticia": 0.35,
}
DEFAULT_PRIOR = 0.5
PRIOR_STRENGTH = 2.0  # quantas "observações" o prior vale na média Beta

# Relações que admitem um único valor por sujeito: dois valores diferentes = conflito.
FUNCTIONAL = {
    "criado em", "criado por", "fica em", "nasceu em", "morreu em", "fundado em",
    "fundado por", "capital", "tem capital", "pertence a", "lancado em",
}
NEGATION = re.compile(r"^(?:nao|não)\s+")
_NUM = re.compile(r"^-?\d+(?:[.,]\d+)?$")


# ---------------------------------------------------------------- confiabilidade

def prior(origin):
    return ORIGIN_PRIOR.get(text.norm(origin or ""), DEFAULT_PRIOR)


def edge_reliability(source, weight):
    """Prior da origem, reforçado pelo peso (quantas vezes o fato foi confirmado/usado)."""
    p = prior(source)
    confirm = 1 - math.exp(-max(weight or 0, 0) / 2.0)
    return round(min(0.99, p * (0.6 + 0.4 * confirm)), 3)


def beta_reliability(origin, successes, failures):
    """Média posterior Beta com o prior da origem valendo PRIOR_STRENGTH observações."""
    p = prior(origin)
    a = p * PRIOR_STRENGTH + successes
    b = (1 - p) * PRIOR_STRENGTH + failures
    return round(a / (a + b), 3)


# ---------------------------------------------------------------- grafo / associações

_adj_cache = {"key": None, "adj": {}, "names": {}}


def _graph_key():
    r = db.row("SELECT COUNT(*) AS c, MAX(id) AS m, MAX(updated_at) AS u, SUM(weight) AS w FROM edges") or {}
    return (db.generation, r.get("c"), r.get("m"), r.get("u"), r.get("w"))


def adjacency():
    """Grafo não-direcionado entre nós: {norm: {vizinho: (peso, relação)}}."""
    key = _graph_key()
    if _adj_cache["key"] == key:
        return _adj_cache["adj"], _adj_cache["names"]
    names = {r["norm"]: r["name"] for r in db.rows("SELECT norm, name FROM nodes")}
    adj = {}
    for e in db.rows("SELECT subject, relation, object, weight FROM edges LIMIT 100000"):
        a, b = e["subject"], text.norm(e["object"])
        if a == b or b not in names or a not in names:
            continue
        if e["relation"].startswith("não ") or NEGATION.match(text.norm(e["relation"])):
            continue
        for x, y in ((a, b), (b, a)):
            cur = adj.setdefault(x, {}).get(y)
            if cur is None or cur[0] < e["weight"]:
                adj[x][y] = (e["weight"], e["relation"])
    _adj_cache.update(key=key, adj=adj, names=names)
    return adj, names


def concepts_in(raw, max_ngram=4):
    """Conceitos do grafo citados num texto (n-gramas até 4 palavras + aproximação)."""
    _, names = adjacency()
    if not names:
        return []
    toks = text.norm(raw or "").replace("?", " ").replace(",", " ").replace(".", " ").split()
    found = []
    for n in range(min(max_ngram, len(toks)), 0, -1):
        for i in range(len(toks) - n + 1):
            gram = " ".join(toks[i : i + n])
            if gram in names and gram not in found and not text.is_noise(gram):
                found.append(gram)
    if not found:
        for w in text.keywords(raw or ""):
            close = difflib.get_close_matches(w, list(names), n=1, cutoff=0.88)
            if close and close[0] not in found:
                found.append(close[0])
    return found


def is_concept_name(key):
    """Nós que parecem conceitos (não frases como 'uma linguagem compilada')."""
    k = text.norm(key)
    return (bool(k) and not text.is_noise(k) and not re.match(r"^(?:um|uma|o|a|os|as|uns|umas)\s", k)
            and len(k.split()) <= 4)


def spread(seeds, depth=2, decay=0.55, limit=25):
    """Ativação espalhada: a energia de cada semente se propaga aos vizinhos,
    proporcional ao peso relativo da aresta e atenuada por `decay` a cada salto."""
    adj, _ = adjacency()
    act = {k: float(v) for k, v in seeds.items()}
    paths = {k: [k] for k in seeds}
    frontier = dict(act)
    for _ in range(depth):
        nxt = {}
        for node, energy in frontier.items():
            neigh = adj.get(node, {})
            if not neigh:
                continue
            top = max(w for w, _ in neigh.values()) or 1.0
            for other, (w, _rel) in neigh.items():
                gain = energy * decay * (w / top)
                if gain < 0.01:
                    continue
                nxt[other] = nxt.get(other, 0.0) + gain
                if other not in paths:
                    paths[other] = paths[node] + [other]
        for k, v in nxt.items():
            act[k] = act.get(k, 0.0) + v
        frontier = nxt
    ranked = sorted(act.items(), key=lambda t: t[1], reverse=True)[:limit]
    return [{"concept": k, "activation": round(v, 4), "path": paths.get(k, [k])} for k, v in ranked]


def associations(term, k=10, depth=2):
    key = brain.resolve(term) or text.norm(term)
    _, names = adjacency()
    if key not in names:
        return []
    out = []
    for item in spread({key: 1.0}, depth=depth, limit=k + 1):
        if item["concept"] == key:
            continue
        item["name"] = names.get(item["concept"], item["concept"])
        item["path_names"] = [names.get(p, p) for p in item["path"]]
        out.append(item)
    return out[:k]


def path(a, b, max_depth=5):
    """Menor caminho (BFS) entre dois conceitos, com as relações de cada salto."""
    adj, names = adjacency()
    ka, kb = brain.resolve(a) or text.norm(a), brain.resolve(b) or text.norm(b)
    if ka not in adj or kb not in adj:
        return None
    prev = {ka: None}
    q = deque([(ka, 0)])
    while q:
        node, d = q.popleft()
        if node == kb:
            break
        if d >= max_depth:
            continue
        for other in adj[node]:
            if other not in prev:
                prev[other] = node
                q.append((other, d + 1))
    if kb not in prev:
        return None
    hops, cur = [], kb
    while prev[cur] is not None:
        p = prev[cur]
        hops.append({"from": names.get(p, p), "relation": adj[p][cur][1], "to": names.get(cur, cur)})
        cur = p
    return list(reversed(hops))


def associate(a, b, relation="relaciona-se com", origin="usuario"):
    """Relaciona dois conhecimentos reutilizando o grafo do brain."""
    with oplog.timed("memoria", "associar") as op:
        eid = brain.learn(a, relation, b, origin, 1.0)
        op.summary = f"{text.canon(a)} —{relation}→ {text.canon(b)}"
        op.ref_id = eid
    return eid


# ---------------------------------------------------------------- experiências

def store_experience(kind, topic, content, origin, outcome=None, data=None, concepts=None, signature=None):
    """Grava (ou atualiza, se a assinatura já existir) uma experiência com origem e confiabilidade."""
    topic = text.canon(topic or "geral") or "geral"
    now = db.stamp()
    succ = 1 if outcome == "sucesso" else 0
    fail = 1 if outcome == "falha" else 0
    existing = db.row("SELECT * FROM experiences WHERE signature=?", (signature,)) if signature else None
    if existing:
        s, f = existing["successes"] + succ, existing["failures"] + fail
        rel = beta_reliability(existing["origin"], s, f)
        db.run(
            "UPDATE experiences SET successes=?, failures=?, reliability=?, outcome=COALESCE(?,outcome), "
            "content=?, data=COALESCE(?,data), updated_at=? WHERE id=?",
            (s, f, rel, outcome, content, json.dumps(data, ensure_ascii=False, default=str) if data else None, now, existing["id"]),
        )
        eid = existing["id"]
    else:
        rel = beta_reliability(origin, succ, fail)
        eid = db.run(
            "INSERT INTO experiences(kind,topic,content,origin,reliability,outcome,successes,failures,signature,data,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (kind, topic, content, origin, rel, outcome, succ, fail, signature,
             json.dumps(data, ensure_ascii=False, default=str) if data else None, now, now),
        ).lastrowid
    linked = set(concepts or []) | set(concepts_in(f"{topic} {content}")) | {text.norm(topic)}
    for c in linked:
        c = text.norm(c)
        if c and not text.is_noise(c):
            db.run(
                "INSERT INTO experience_links(experience_id,concept,weight) VALUES(?,?,1) "
                "ON CONFLICT(experience_id,concept) DO UPDATE SET weight=weight+0.5",
                (eid, c),
            )
    return eid


def reinforce(experience_id, success):
    r = db.row("SELECT * FROM experiences WHERE id=?", (experience_id,))
    if not r:
        return None
    s = r["successes"] + (1 if success else 0)
    f = r["failures"] + (0 if success else 1)
    rel = beta_reliability(r["origin"], s, f)
    db.run("UPDATE experiences SET successes=?, failures=?, reliability=?, updated_at=? WHERE id=?",
           (s, f, rel, db.stamp(), experience_id))
    return rel


def experiences(topic=None, limit=30):
    if topic:
        key = text.norm(topic)
        found = db.rows(
            "SELECT DISTINCT x.* FROM experiences x LEFT JOIN experience_links l ON l.experience_id=x.id "
            "WHERE lower(x.topic)=? OR l.concept=? ORDER BY x.id DESC LIMIT ?",
            (key, key, limit),
        )
    else:
        found = db.rows("SELECT * FROM experiences ORDER BY id DESC LIMIT ?", (limit,))
    for r in found:
        r["data"] = json.loads(r["data"]) if r.get("data") else None
    return found


def links_of(experience_id):
    return [r["concept"] for r in db.rows("SELECT concept FROM experience_links WHERE experience_id=?", (experience_id,))]


# ---------------------------------------------------------------- recuperação

_idx = {"key": None}


def _corpus_key():
    e = db.row("SELECT COUNT(*) AS c, MAX(updated_at) AS u, SUM(weight) AS w FROM edges") or {}
    x = db.row("SELECT COUNT(*) AS c, MAX(updated_at) AS u FROM experiences") or {}
    k = db.row("SELECT COUNT(*) AS c, MAX(id) AS m FROM knowledge WHERE kind='resumo'") or {}
    s = db.row("SELECT COUNT(*) AS c, MAX(updated_at) AS u, SUM(confidence) AS f FROM skills WHERE kind='solucao' AND status='ativa'") or {}
    return (db.generation, tuple(e.values()), tuple(x.values()), tuple(k.values()), tuple(s.values()))


def _build_index():
    key = _corpus_key()
    if _idx.get("key") == key:
        return _idx
    docs = []
    for r in db.rows(
        "SELECT e.*, COALESCE(n.name, e.subject) AS sname FROM edges e "
        "LEFT JOIN nodes n ON n.norm=e.subject LIMIT 50000"
    ):
        if r["subject"] == "usuario":
            continue
        docs.append({
            "type": "fato", "ref": f"edge:{r['id']}", "id": r["id"], "subject": r["subject"],
            "relation": r["relation"], "text": brain.fact_sentence(r), "origin": r["source"],
            "reliability": edge_reliability(r["source"], r["weight"]),
            "concepts": {r["subject"], text.norm(r["object"])},
        })
    for r in db.rows("SELECT * FROM experiences ORDER BY id DESC LIMIT 5000"):
        docs.append({
            "type": "experiencia", "ref": f"exp:{r['id']}", "id": r["id"], "subject": text.norm(r["topic"]),
            "text": f"{r['topic']}: {r['content']}", "origin": r["origin"], "reliability": r["reliability"],
            "kind": r["kind"], "outcome": r["outcome"], "concepts": set(links_of(r["id"])),
        })
    for r in db.rows("SELECT * FROM knowledge WHERE kind='resumo' ORDER BY id DESC LIMIT 2000"):
        src = text.norm(r.get("source") or "")
        origin = "wikipedia" if "wikipedia" in src else ("noticias" if "noticia" in src else "estudo")
        docs.append({
            "type": "resumo", "ref": f"kn:{r['id']}", "id": r["id"], "subject": text.norm(r["term"]),
            "text": f"{r['term']}: {r['text']}", "origin": origin, "reliability": prior(origin),
            "concepts": {text.norm(r["term"])},
        })
    # habilidades aprendidas (Skill Learning Engine): receitas de problemas já resolvidos ou que falharam
    for r in db.rows("SELECT * FROM skills WHERE kind='solucao' AND status='ativa' ORDER BY id DESC LIMIT 2000"):
        summary = (json.loads(r["solution"]) if r.get("solution") else {}).get("summary", "")
        docs.append({
            "type": "habilidade", "ref": f"skill:{r['id']}", "id": r["id"], "subject": text.norm(r["area"]),
            "text": f"{r['trigger']}. {summary}".strip(), "origin": r["origin"], "reliability": r["confidence"],
            "concepts": set(json.loads(r["concepts"]) if r.get("concepts") else []),
        })
    _idx.update(key=key, docs=docs, word=None, char=None, wm=None, cm=None)
    if docs:
        bodies = [d["text"] for d in docs]
        try:
            w = TfidfVectorizer(analyzer=text.keywords)
            _idx["wm"], _idx["word"] = w.fit_transform(bodies), w
        except ValueError:
            pass
        try:
            c = TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), preprocessor=text.norm, sublinear_tf=True)
            _idx["cm"], _idx["char"] = c.fit_transform(bodies), c
        except ValueError:
            pass
    return _idx


def conversation_context(n=6):
    """Conceitos citados nas últimas mensagens do usuário (contexto da conversa)."""
    from . import history

    out = []
    try:
        msgs = [m for m in history.messages(limit=40) if m["role"] == "user"][-n:]
    except Exception:
        return []
    for m in msgs:
        for c in concepts_in(m["text"]):
            if c not in out:
                out.append(c)
    return out


def recall(query, k=8, context=None, types=None):
    """Recupera fatos, experiências, resumos e habilidades por significado e contexto.

    score = 0,45·similaridade (palavras + n-gramas) + 0,35·ativação no grafo + 0,20·confiabilidade
    `types` (opcional) restringe o resultado a certos tipos de item ('fato', 'experiencia', 'resumo', 'habilidade').
    """
    with oplog.timed("memoria", "recuperar") as op:
        idx = _build_index()
        docs = idx.get("docs") or []
        seeds = {c: 1.0 for c in concepts_in(query)}
        ctx = context if context is not None else conversation_context()
        for c in ctx:
            seeds.setdefault(c, 0.35)
        spread_items = spread(seeds, depth=2) if seeds else []
        act = {i["concept"]: i["activation"] for i in spread_items}
        expansion = [i["concept"] for i in spread_items if i["concept"] not in seeds and is_concept_name(i["concept"])][:6]
        expanded_query = " ".join([query] + expansion)
        n = len(docs)
        sim_w = sim_c = [0.0] * n
        if n and idx.get("word") is not None:
            q = idx["word"].transform([query])
            if q.nnz:
                sim_w = cosine_similarity(q, idx["wm"]).ravel()
        if n and idx.get("char") is not None:
            sim_c = cosine_similarity(idx["char"].transform([expanded_query]), idx["cm"]).ravel()
        top_act = max(act.values()) if act else 1.0
        scored = []
        for i, d in enumerate(docs):
            if types and d["type"] not in types:
                continue
            sim = 0.6 * float(sim_w[i]) + 0.4 * float(sim_c[i])
            a = max((act.get(c, 0.0) for c in d["concepts"]), default=0.0) / (top_act or 1.0)
            if sim < 0.12 and a < 0.2:
                continue
            score = 0.45 * sim + 0.35 * a + 0.20 * d["reliability"]
            reasons = []
            if float(sim_w[i]) >= 0.15:
                reasons.append("palavras em comum")
            if float(sim_c[i]) >= 0.2:
                reasons.append("significado/forma próxima")
            if a >= 0.2:
                via = next((c for c in d["concepts"] if act.get(c, 0) / (top_act or 1) >= 0.2), "")
                reasons.append("contexto" if via in ctx and via not in concepts_in(query) else f"associação ({via})")
            scored.append((score, sim, a, d, reasons))
        scored.sort(key=lambda t: t[0], reverse=True)
        out, seen = [], set()
        for score, sim, a, d, reasons in scored:
            sig = text.norm(d["text"])[:80]
            if sig in seen:
                continue
            seen.add(sig)
            out.append({
                "type": d["type"], "ref": d["ref"], "id": d["id"], "subject": d["subject"], "text": d["text"],
                "relation": d.get("relation"),
                "origin": d["origin"], "reliability": d["reliability"], "score": round(score, 4),
                "similarity": round(sim, 4), "activation": round(a, 4), "reasons": reasons,
                **({"outcome": d.get("outcome"), "kind": d.get("kind")} if d["type"] == "experiencia" else {}),
            })
            if len(out) >= k:
                break
        exp_ids = [o["id"] for o in out if o["type"] == "experiencia"]
        for eid in exp_ids:
            db.run("UPDATE experiences SET uses=uses+1 WHERE id=?", (eid,))
        op.summary = f"'{text.clip(query, 60)}': {len(out)} item(ns), {len(expansion)} conceito(s) associados"
        op.data = {"seeds": list(seeds), "expansion": expansion}
    return {"query": query, "items": out, "seeds": list(seeds), "expansion": expansion, "context": ctx}


# ---------------------------------------------------------------- contradições

def _similar(a, b):
    na, nb = text.norm(a).strip(" ."), text.norm(b).strip(" .")
    if not na or not nb:
        return False
    if na == nb or (len(na) >= 3 and na in nb) or (len(nb) >= 3 and nb in na):
        return True
    return difflib.SequenceMatcher(None, na, nb).ratio() >= 0.82


def _polarity(subject, relation, obj):
    """(sujeito, relação positiva, objeto, negado?) — entende 'não é' e o legado 'X não' + 'é'."""
    rel = text.norm(relation)
    neg = False
    if NEGATION.match(rel):
        neg, rel = True, NEGATION.sub("", rel)
    subj = subject
    if subj.endswith(" nao"):
        neg, subj = not neg, subj[:-4]
    o = text.norm(obj)
    if NEGATION.match(o):
        neg, o = not neg, NEGATION.sub("", o)
    return subj, rel, o, neg


def register_contradiction(kind, subject, a_ref, b_ref, a_text, b_text, score=1.0):
    if a_ref > b_ref:
        a_ref, b_ref, a_text, b_text = b_ref, a_ref, b_text, a_text
    db.run(
        "INSERT OR IGNORE INTO contradictions(kind,subject,a_ref,b_ref,a_text,b_text,score,status,detected_at) "
        "VALUES(?,?,?,?,?,?,?,'aberta',?)",
        (kind, subject, a_ref, b_ref, a_text, b_text, round(score, 3), db.stamp()),
    )
    r = db.row("SELECT id FROM contradictions WHERE kind=? AND a_ref=? AND b_ref=?", (kind, a_ref, b_ref))
    return r["id"] if r else None


def detect_contradictions(subject=None, log=None):
    """Varre o grafo (ou um sujeito) e registra conflitos. Retorna os ids encontrados.

    Por padrão só entra no histórico quando encontra algo (ou numa varredura completa)."""
    start = time.perf_counter()
    op = oplog._Op("memoria", "contradicoes")
    if True:
        if subject:
            key = brain.resolve(subject) or text.norm(subject)
            edges = db.rows(
                "SELECT e.*, COALESCE(n.name, e.subject) AS sname FROM edges e LEFT JOIN nodes n ON n.norm=e.subject "
                "WHERE e.subject IN (?, ?)", (key, key + " nao"),
            )
        else:
            edges = db.rows(
                "SELECT e.*, COALESCE(n.name, e.subject) AS sname FROM edges e LEFT JOIN nodes n ON n.norm=e.subject "
                "WHERE e.relation != 'relaciona-se com' AND e.subject != 'usuario' LIMIT 50000"
            )
        groups = {}
        for e in edges:
            s, rel, o, neg = _polarity(e["subject"], e["relation"], e["object"])
            groups.setdefault((s, rel), []).append((e, o, neg))
        found = []
        for (s, rel), items in groups.items():
            for i in range(len(items)):
                for j in range(i + 1, len(items)):
                    (ea, oa, na), (eb, ob, nb) = items[i], items[j]
                    kind = None
                    if na != nb and _similar(oa, ob):
                        kind, score = "negacao", 1.0
                    elif not na and not nb and not _similar(oa, ob):
                        if _NUM.match(oa.replace(" ", "")) and _NUM.match(ob.replace(" ", "")):
                            kind, score = "numerica", 0.9
                        elif rel in FUNCTIONAL:
                            kind, score = "valor_unico", 0.8
                    if kind:
                        cid = register_contradiction(
                            kind, s, f"edge:{ea['id']}", f"edge:{eb['id']}",
                            brain.fact_sentence(ea) if not ea["subject"].endswith(" nao") else f"{ea['sname']} {ea['relation']} {ea['object']}",
                            brain.fact_sentence(eb) if not eb["subject"].endswith(" nao") else f"{eb['sname']} {eb['relation']} {eb['object']}",
                            score,
                        )
                        if cid:
                            found.append(cid)
        op.summary = f"{len(found)} contradição(ões) encontrada(s)" + (f" sobre {subject}" if subject else "")
    if log or (log is None and (found or not subject)):
        oplog.record("memoria", "contradicoes", op.summary, "ok", int((time.perf_counter() - start) * 1000))
    return found


def _ref_reliability(ref):
    kind, _, rid = ref.partition(":")
    if kind == "edge":
        r = db.row("SELECT source, weight FROM edges WHERE id=?", (int(rid),))
        return edge_reliability(r["source"], r["weight"]) if r else 0.0
    if kind == "exp":
        r = db.row("SELECT reliability FROM experiences WHERE id=?", (int(rid),))
        return r["reliability"] if r else 0.0
    return 0.0


def list_contradictions(status="aberta", limit=50):
    if status:
        found = db.rows("SELECT * FROM contradictions WHERE status=? ORDER BY id DESC LIMIT ?", (status, limit))
    else:
        found = db.rows("SELECT * FROM contradictions ORDER BY id DESC LIMIT ?", (limit,))
    for c in found:
        ra, rb = _ref_reliability(c["a_ref"]), _ref_reliability(c["b_ref"])
        c["a_reliability"], c["b_reliability"] = ra, rb
        c["suggestion"] = "a" if ra >= rb else "b"
    return found


def resolve_contradiction(cid, keep="auto"):
    """Mantém um lado (a, b ou o mais confiável) e enfraquece o outro no grafo."""
    c = db.row("SELECT * FROM contradictions WHERE id=?", (cid,))
    if not c or c["status"] != "aberta":
        return None
    with oplog.timed("memoria", "resolver_contradicao") as op:
        ra, rb = _ref_reliability(c["a_ref"]), _ref_reliability(c["b_ref"])
        if keep not in ("a", "b"):
            keep = "a" if ra >= rb else "b"
        loser = c["b_ref"] if keep == "a" else c["a_ref"]
        winner_text = c["a_text"] if keep == "a" else c["b_text"]
        kind, _, rid = loser.partition(":")
        if kind == "edge":
            brain.adjust([int(rid)], -1.0)
        elif kind == "exp":
            reinforce(int(rid), False)
        db.run(
            "UPDATE contradictions SET status='resolvida', resolution=?, resolved_at=? WHERE id=?",
            (f"mantido: {winner_text}", db.stamp(), cid),
        )
        op.summary, op.ref_id = f"#{cid}: mantido '{text.clip(winner_text, 80)}'", cid
    return {"id": cid, "kept": keep, "text": winner_text}


def stats():
    return oplog.indicators()["memoria"]
