"""Skill Learning Engine do Topy (sem LLM).

Transforma resultados reais (testes que passaram, validações que falharam, 👍/👎 do usuário)
em habilidades reutilizáveis, sem duplicar o que a memória já faz:

* **Confiança**: a mesma média Beta de `memory.beta_reliability` (prior da origem + sucessos e
  falhas observados). A origem da habilidade herda o prior de `memory.ORIGIN_PRIOR`
  ('laboratorio' > 'usuario' > 'raciocinio').
* **Recuperação**: as soluções entram no índice de `memory.recall` (tipo 'habilidade'), então
  são achadas por significado, contexto e associações do grafo, e aparecem em `recupere`.
* **Compartilhamento**: a biblioteca é única; qualquer agente consulta qualquer habilidade.
  `skill_agents` registra quem participou (líder, validador, apoio) e com que resultado — é isso
  que alimenta a escolha do líder de uma tarefa (`proficiency`).

Duas espécies de habilidade:

* **procedimento** (`proc:<área>:<estratégia>`): "para tarefas deste tipo, esta estratégia
  funciona". Cada tentativa do orquestrador atualiza o seu placar.
* **solução** (`sol:<área>:<palavras-chave>`): receita de um problema concreto — estratégia que
  funcionou, estratégias a evitar (que falharam), referências das evidências e resumo.

Tudo é determinístico e local.
"""

import json

from . import db, memory, oplog, text

MIN_SIMILARITY = 0.35   # semelhança mínima para considerar uma solução de outro problema
CONFIDENT = 0.6         # a partir daqui a solução guia a estratégia inicial
DOUBTFUL = 0.4          # abaixo disso a estratégia dela passa a ser evitada
AREAS = ("codigo", "comparacao", "decisao", "verificacao", "causal", "procedimento", "definicao", "estudo", "geral")


def _dump(v):
    return json.dumps(v, ensure_ascii=False, default=str)


def _load(raw, default):
    try:
        return json.loads(raw) if raw else default
    except (TypeError, ValueError):
        return default


def _parse(r):
    if not r:
        return None
    r = dict(r)
    r["concepts"] = _load(r.get("concepts"), [])
    r["procedure"] = _load(r.get("procedure"), {})
    r["solution"] = _load(r.get("solution"), {})
    return r


# ---------------------------------------------------------------- assinaturas

def proc_signature(area, strategy):
    return f"proc:{text.norm(area)}:{text.norm(strategy)}"


def sol_signature(area, problem):
    words = sorted(set(text.keywords(problem)))[:12]
    return f"sol:{text.norm(area)}:" + (" ".join(words) or text.norm(problem)[:80])


# ---------------------------------------------------------------- leitura

def get(skill_id):
    return _parse(db.row("SELECT * FROM skills WHERE id=?", (skill_id,)))


def by_signature(signature):
    return _parse(db.row("SELECT * FROM skills WHERE signature=?", (signature,)))


def agents_of(skill_id):
    return db.rows("SELECT agent, role, successes, failures FROM skill_agents WHERE skill_id=? ORDER BY role, agent", (skill_id,))


def history(skill_id, limit=10):
    return db.rows("SELECT * FROM skill_log WHERE skill_id=? ORDER BY id DESC LIMIT ?", (skill_id, max(1, min(int(limit), 100))))


def catalog(area=None, kind=None, status="ativa", agent=None, limit=50):
    """Habilidades ordenadas por confiança; filtra por área, espécie, estado ou agente que participou."""
    where, params = [], []
    for col, val in (("k.area", area), ("k.kind", kind), ("k.status", status)):
        if val:
            where.append(f"{col}=?")
            params.append(val)
    if agent:
        where.append("EXISTS (SELECT 1 FROM skill_agents a WHERE a.skill_id=k.id AND a.agent=?)")
        params.append(agent)
    sql = "SELECT k.* FROM skills k" + (" WHERE " + " AND ".join(where) if where else "") + \
          " ORDER BY k.confidence DESC, k.successes DESC, k.id DESC LIMIT ?"
    return [_parse(r) for r in db.rows(sql, (*params, max(1, min(int(limit), 500))))]


def stats():
    return oplog.indicators()["habilidades"]


# ---------------------------------------------------------------- escrita

def _upsert(kind, area, name, signature, trigger, origin, owner=None, procedure=None, solution=None, concepts=None):
    now = db.stamp()
    cur = by_signature(signature)
    if cur is None:
        sid = db.run(
            "INSERT INTO skills(kind,area,name,signature,trigger,concepts,procedure,solution,origin,owner,confidence,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (kind, area, text.clip(name, 160), signature, text.clip(trigger, 300), _dump(sorted(concepts or [])),
             _dump(procedure or {}), _dump(solution or {}), origin, owner, memory.beta_reliability(origin, 0, 0), now, now),
        ).lastrowid
        return get(sid)
    sets, params = ["updated_at=?"], [now]
    if procedure is not None:
        sets.append("procedure=?")
        params.append(_dump(procedure))
    if solution is not None:
        sets.append("solution=?")
        params.append(_dump(solution))
    if concepts:
        sets.append("concepts=?")
        params.append(_dump(sorted(set(cur["concepts"]) | set(concepts))))
    if memory.prior(origin) > memory.prior(cur["origin"]):  # validação mais forte eleva a origem (ex.: laboratório)
        sets.append("origin=?")
        params.append(origin)
    db.run(f"UPDATE skills SET {', '.join(sets)} WHERE id=?", (*params, cur["id"]))
    return get(cur["id"])


def adjust(skill_id, success=0, failure=0, agents=None, run_id=None, note=""):
    """Soma (ou, com valores negativos, desfaz) sucessos e falhas e recalcula a confiança.

    `agents` = {agente: papel}; cada um recebe o mesmo resultado em `skill_agents`.
    Devolve {id, before, after, skill}; `None` se a habilidade não existe."""
    sk = get(skill_id)
    if not sk:
        return None
    s, f = max(0, sk["successes"] + success), max(0, sk["failures"] + failure)
    after = memory.beta_reliability(sk["origin"], s, f)
    now = db.stamp()
    db.run(
        "UPDATE skills SET successes=?, failures=?, confidence=?, updated_at=?, last_used_at=COALESCE(?,last_used_at) WHERE id=?",
        (s, f, after, now, now if (success > 0 or failure > 0) else None, skill_id),
    )
    for agent, role in (agents or {}).items():
        db.run("INSERT OR IGNORE INTO skill_agents(skill_id,agent,role) VALUES(?,?,?)", (skill_id, agent, role))
        db.run(
            "UPDATE skill_agents SET successes=MAX(0,successes+?), failures=MAX(0,failures+?) WHERE skill_id=? AND agent=? AND role=?",
            (success, failure, skill_id, agent, role),
        )
    outcome = "sucesso" if success > 0 else ("falha" if failure > 0 else "desfeito")
    db.run(
        "INSERT INTO skill_log(skill_id,run_id,outcome,note,before,after,created_at) VALUES(?,?,?,?,?,?,?)",
        (skill_id, run_id, outcome, text.clip(note, 240), sk["confidence"], after, now),
    )
    return {"id": skill_id, "before": sk["confidence"], "after": after, "skill": get(skill_id)}


def mark_used(skill_id):
    db.run("UPDATE skills SET uses=uses+1, last_used_at=? WHERE id=?", (db.stamp(), skill_id))


def share(skill_id, agents, role="apoio"):
    """Torna a habilidade conhecida por mais agentes (linha com placar zerado, sem alterar a confiança)."""
    for a in agents:
        db.run("INSERT OR IGNORE INTO skill_agents(skill_id,agent,role) VALUES(?,?,?)", (skill_id, a, role))


def archive(skill_id, archived=True):
    """Arquivar tira a habilidade da recuperação e do ranking; restaurar a devolve."""
    sk = get(skill_id)
    if not sk:
        return None
    db.run("UPDATE skills SET status=?, updated_at=? WHERE id=?", ("arquivada" if archived else "ativa", db.stamp(), skill_id))
    return get(skill_id)


# ---------------------------------------------------------------- aprendizado

def learn_procedure(area, strategy, success, agents=None, run_id=None, note="", origin="raciocinio"):
    """Uma tentativa terminou: a estratégia funcionou (ou não) para esta área."""
    sk = _upsert("procedimento", area, f"{area}: estratégia {strategy}", proc_signature(area, strategy),
                 f"tarefas do tipo {area}", origin, procedure={"area": area, "strategy": strategy})
    return adjust(sk["id"], 1 if success else 0, 0 if success else 1, agents, run_id, note)


def learn_solution(problem, area, strategy, success, summary="", refs=(), avoid=(), agents=None, run_id=None,
                   note="", origin="raciocinio", owner=None):
    """Uma tarefa terminou: guarda a receita do problema.

    Sucesso: lembra a estratégia vencedora e as evidências. Falha: lembra o que não funcionou (`avoid`)
    para que a próxima tentativa comece por outro caminho."""
    sig = sol_signature(area, problem)
    prev = by_signature(sig)
    old = (prev or {}).get("solution") or {}
    failed = set(old.get("avoid", [])) | set(avoid or [])
    if success and strategy:
        failed.discard(strategy)
    sol = {
        "summary": text.clip(summary or old.get("summary", ""), 400),
        "refs": list(dict.fromkeys(list(refs or []) + old.get("refs", [])))[:12] if success else old.get("refs", []),
        "strategy": strategy if (success and strategy) else old.get("strategy"),
        "avoid": sorted(failed),
    }
    concepts = set(memory.concepts_in(problem)) | set(text.keywords(problem)[:6])
    sk = _upsert("solucao", area, text.clip(problem, 120), sig, problem, origin, owner=owner,
                 procedure={"area": area, "strategy": sol["strategy"], "avoid": sol["avoid"]}, solution=sol, concepts=concepts)
    out = adjust(sk["id"], 1 if success else 0, 0 if success else 1, agents, run_id, note)
    oplog.record("habilidades", "aprender",
                 f"#{sk['id']} {'sucesso' if success else 'falha'} ({area}/{strategy or '—'}): "
                 f"confiança {out['before']:.2f} → {out['after']:.2f}", "ok", 0, sk["id"])
    return out


# ---------------------------------------------------------------- recuperação e uso

def suggest(problem, area=None, k=3, min_similarity=MIN_SIMILARITY, context=None):
    """Soluções aprendidas parecidas com o problema (por significado, contexto e associações do grafo)."""
    found = memory.recall(problem, k=40, context=context if context is not None else [], types=("habilidade",))
    out = []
    for it in found["items"]:
        sk = get(it["id"])
        if not sk or sk["status"] != "ativa" or (area and sk["area"] != area) or it["similarity"] < min_similarity:
            continue
        sol = sk["solution"]
        if sk["confidence"] <= DOUBTFUL or not sol.get("strategy"):
            guidance = "evitar"
        elif sk["confidence"] >= CONFIDENT:
            guidance = "seguir"
        else:
            guidance = "neutra"
        out.append({**sk, "similarity": it["similarity"], "reasons": it["reasons"], "guidance": guidance,
                    "match": round(0.6 * it["similarity"] + 0.4 * sk["confidence"], 4)})
    out.sort(key=lambda s: s["match"], reverse=True)
    return out[:k]


def procedure_confidence(area, strategy):
    sk = by_signature(proc_signature(area, strategy))
    return sk["confidence"] if sk else memory.beta_reliability("raciocinio", 0, 0)


def rank_strategies(area, candidates, preferred=None, avoid=()):
    """Ordena as estratégias candidatas: a recomendada primeiro, as a evitar por último e, no meio,
    pela confiança aprendida na área (desempate: a ordem original, que vai da mais barata à mais cara)."""
    conf = {s: procedure_confidence(area, s) for s in candidates}
    order = {s: i for i, s in enumerate(candidates)}
    return sorted(candidates, key=lambda s: (s in avoid, s != preferred, -conf[s], order[s]))


def proficiency(agent, area, role=None):
    """Taxa de acerto suavizada do agente numa área (0,5 quando ainda não há experiência)."""
    sql = ("SELECT COALESCE(SUM(a.successes),0) AS s, COALESCE(SUM(a.failures),0) AS f FROM skill_agents a "
           "JOIN skills k ON k.id=a.skill_id WHERE a.agent=? AND k.area=? AND k.kind='procedimento'")
    params = [agent, area]
    if role:
        sql += " AND a.role=?"
        params.append(role)
    r = db.row(sql, tuple(params)) or {}
    s, f = r.get("s") or 0, r.get("f") or 0
    return round((s + 1) / (s + f + 2), 3)


# ---------------------------------------------------------------- apresentação

def render(sk, detail=False):
    sol, pro = sk.get("solution") or {}, sk.get("procedure") or {}
    tag = "solução" if sk["kind"] == "solucao" else "procedimento"
    line = (f"#{sk['id']} [{tag} · {sk['area']}] {text.clip(sk['name'], 70)} — confiança {sk['confidence']:.0%} "
            f"({sk['successes']}✓/{sk['failures']}✗, origem {sk['origin']}, {sk['uses']} uso(s))"
            + ("" if sk["status"] == "ativa" else f" [{sk['status']}]"))
    if not detail:
        return line
    lines = [line]
    if pro.get("strategy"):
        lines.append(f"  estratégia que funciona: {pro['strategy']}")
    if pro.get("avoid"):
        lines.append("  a evitar: " + ", ".join(pro["avoid"]))
    if sol.get("summary"):
        lines.append("  resumo: " + text.clip(sol["summary"], 200))
    if sol.get("refs"):
        lines.append("  evidências: " + ", ".join(sol["refs"][:6]))
    ag = agents_of(sk["id"])
    if ag:
        lines.append("  agentes: " + ", ".join(f"{a['agent']} ({a['role']}, {a['successes']}✓/{a['failures']}✗)" for a in ag))
    for h in history(sk["id"], 5):
        lines.append(f"  {h['created_at'][5:16].replace('T', ' ')} {h['outcome']}: {h['before']:.2f} → {h['after']:.2f}"
                     + (f" — {text.clip(h['note'], 80)}" if h["note"] else ""))
    return "\n".join(lines)
