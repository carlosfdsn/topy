"""Agent Orchestrator do Topy (sem LLM).

Coordena os cinco agentes que já existem — não cria agentes novos nem repete a lógica deles:

* **Plano**: divide o pedido em tarefas (`reasoning` já separa cláusulas; aqui também se separam
  verbos de ação) e classifica cada uma com `reasoning.analyze`.
* **Delegação**: cada tipo de tarefa tem um líder e uma equipe por especialidade. O líder pode ser
  trocado por um colega quando o histórico real (`skills.proficiency` + confiança do conselho) mostra
  que ele rende bem mais na área. O validador é sempre outro agente.
* **Execução**: os agentes trabalham no quadro-negro do motor de raciocínio (Nexo → `tblue`,
  Faísca → `tyellow`, Dúvida → `tgray`, Forja → `tgreen`, Eco → `conclude`).
* **Validação**: o validador confere conhecimento, confiança, evidência direta, coerência e testes.
* **Retentativa com estratégia diferente**: `direta` → `ampliar` (recuperação ampliada) →
  `pesquisar` (só se autorizado) → `debater` (o conselho de agentes discute e vota). A ordem vem da
  confiança aprendida (`skills.rank_strategies`) e de soluções parecidas já registradas.
* **Evidências**: o resultado traz as referências reais (`edge:`, `exp:`, `lab:`) com origem e
  confiabilidade, o rastro de quem fez o quê e as habilidades aplicadas/aprendidas.
* **Aprendizado**: cada tentativa atualiza a confiança da estratégia; cada tarefa grava (ou reforça) uma
  solução; 👍/👎 do usuário ajustam a confiança de novo (`feedback`).

As tarefas são só cognitivas: o orquestrador não executa ações no sistema (git, arquivos, processos);
essas continuam exigindo os comandos próprios, com confirmação. Pesquisa externa só ocorre numa tarefa
em que o usuário pediu para estudar/pesquisar, ou se `allow_research=True`.
"""

import json
import re
import time
from contextlib import contextmanager

from . import agents, cognition, council, db, memory, oplog, reasoning, skills, study, text

MIN_CONFIDENCE = 0.4    # confiança mínima para a validação aceitar um resultado
MAX_ATTEMPTS = 3        # tentativas por tarefa (cada uma com estratégia diferente)
MAX_TASKS = 8
STRATEGIES = ("direta", "ampliar", "pesquisar", "debater")  # da mais barata à mais cara

# Especialidade por tipo de tarefa: líder (responsável pela entrega) e equipe que trabalha no quadro-negro.
SPECIALTY = {
    "codigo": ("forja", ("nexo", "duvida", "forja", "eco")),
    "verificacao": ("duvida", ("nexo", "duvida", "forja", "eco")),
    "comparacao": ("eco", ("nexo", "faisca", "duvida", "forja", "eco")),
    "decisao": ("eco", ("nexo", "faisca", "duvida", "forja", "eco")),
    "causal": ("faisca", ("nexo", "faisca", "duvida", "eco")),
    "procedimento": ("forja", ("nexo", "faisca", "duvida", "forja", "eco")),
    "definicao": ("nexo", ("nexo", "faisca", "duvida", "eco")),
    "estudo": ("nexo", ("nexo", "faisca", "duvida", "eco")),
    "geral": ("nexo", ("nexo", "faisca", "duvida", "eco")),
}
# Operários do quadro-negro; Forja (tgreen) e Eco (conclude) rodam em etapas próprias.
WORKERS = (("nexo", reasoning.tblue), ("faisca", reasoning.tyellow), ("duvida", reasoning.tgray))

_ACTION = (r"pesquise|pesquisar|estude|estudar|aprenda|compare|comparar|verifique|confirme|analise|explique|defina|decida|"
           r"escolha|resolva|raciocine|investigue|descubra|relacione|recupere")
_CODE_ACTION = (r"(?:crie|criar|gere|gerar|implemente|implementar|escreva|programe)\s+(?:uma?\s+|a\s+|o\s+)?"
                r"(?:fun[cç][aã]o|c[oó]digo|programa|algoritmo|script|rotina)")
_SPLIT = re.compile(r"\s*(?:,|\be\b|\btamb[eé]m\b)\s+(?=(?:" + _ACTION + r")\b|" + _CODE_ACTION + r"\b)", re.I)
_STUDY = re.compile(r"^(?:estude|estudar|pesquise|pesquisar|aprenda)\s+(?!que\b)(?:sobre\s+|a\s+respeito\s+d[eoa]s?\s+)?(?P<t>.+)$", re.I)
_BACKREF = re.compile(r"\b(?:isso|disso|nisso|esse\s+resultado|essa\s+conclusao|os\s+resultados|com\s+base\s+(?:nisso|nele|nela))\b")


# ---------------------------------------------------------------- plano

def split_tasks(problem):
    """Cláusulas do pedido: separadores do motor de raciocínio + verbos de ação encadeados por vírgula/'e'."""
    out = []
    for clause in reasoning._clauses(problem):
        out += [p.strip(" ,.") for p in _SPLIT.split(clause) if p and len(p.strip(" ,.")) > 3]
    return out or [problem.strip()]


def classify(clause):
    """Tipo e assunto da tarefa: 'estudo' (pedido explícito de pesquisa) ou o tipo do motor de raciocínio."""
    m = _STUDY.match(clause.strip())
    if m:
        return "estudo", m.group("t").strip(" ?!.")
    a = reasoning.analyze(clause)
    return a["type"], a["subject"]


def assign(area):
    """(líder, validador, equipe). O líder é o da especialidade, salvo se um colega da equipe tiver histórico
    real bem melhor na área (placar das habilidades + confiança que o conselho ganhou com o usuário)."""
    default, team = SPECIALTY.get(area, SPECIALTY["geral"])

    def fit(agent):
        skill = skills.proficiency(agent, area, "lead")
        return (1.0 if agent == default else 0.8) * (0.6 + 0.4 * (0.7 * skill + 0.3 * council.trust(agent)))

    lead = max(dict.fromkeys((default, *team)), key=fit)
    validator = "duvida" if lead != "duvida" else "nexo"
    return lead, validator, list(dict.fromkeys((*team, lead, validator)))


def _ordered_strategies(task, allow_research):
    """Estratégias a tentar, nesta ordem: a que solução parecida recomenda, o que já falhou por último,
    e o resto pela confiança aprendida na área."""
    area = task["type"]
    if area == "codigo":  # o laboratório é determinístico: repetir não muda nada
        cands = ["direta"]
    else:
        cands = [s for s in STRATEGIES if s != "pesquisar" or (allow_research and area != "estudo")]
    best = task["skills"][0] if task["skills"] else None
    preferred, avoid = None, set()
    if best:
        strategy = best["solution"].get("strategy")
        avoid |= set(best["solution"].get("avoid", []))
        if best["guidance"] == "seguir" and strategy in cands:
            preferred = strategy
        elif best["guidance"] == "evitar" and strategy:
            avoid.add(strategy)
    return skills.rank_strategies(area, cands, preferred, avoid)


def plan(problem, allow_research=False):
    """Plano: tarefas com tipo, líder, validador, equipe, dependências, habilidades úteis e estratégias."""
    tasks = []
    for clause in split_tasks(problem)[:MAX_TASKS]:
        area, subject = classify(clause)
        lead, validator, team = assign(area)
        prev = [tasks[-1]["id"]] if tasks and _BACKREF.search(text.norm(clause)) else []
        t = {"id": len(tasks) + 1, "text": clause, "type": area, "subject": subject, "lead": lead,
             "validator": validator, "team": team, "depends_on": prev, "skills": [], "strategies": []}
        t["skills"] = skills.suggest(clause, area)
        t["strategies"] = _ordered_strategies(t, allow_research)
        best = t["skills"][0] if t["skills"] else None
        t["applied"] = [best] if best and (best["guidance"] != "neutra" or best["solution"].get("avoid")) else []
        tasks.append(t)
    return tasks


# ---------------------------------------------------------------- execução de uma tentativa

def _derived(item):
    """Conclusão que o próprio Topy tirou antes (sem teste) não é evidência independente."""
    ref = str(item.get("ref") or "")
    if not ref.startswith("exp:"):
        return False
    kind, origin = item.get("kind"), item.get("origin")
    if kind is None:  # a evidência das hipóteses não carrega o tipo da experiência
        row = db.row("SELECT kind, origin FROM experiences WHERE id=?", (int(ref[4:]),)) or {}
        kind, origin = row.get("kind"), row.get("origin")
    return kind == "conclusao" and origin == "raciocinio"


def _recall(query, wide, ctx):
    if wide:
        base = memory.recall(query, k=16, context=ctx)
        extra = " ".join(base.get("expansion", [])[:3])
        recalled = memory.recall(f"{query} {extra}".strip(), k=16, context=ctx) if extra else base
    else:
        recalled = memory.recall(query, context=ctx)
    recalled["items"] = [i for i in recalled["items"] if not _derived(i)]
    return recalled


def _ev(e, task_id):
    return {"ref": e.get("ref"), "text": text.clip(e.get("text") or "", 160), "origin": e.get("origin"),
            "reliability": round(e.get("reliability") or 0, 2), "task": task_id, "indirect": bool(e.get("indirect"))}


def _from_board(board, task):
    """Resume o quadro-negro no formato comum a todas as estratégias."""
    hyps = {h["id"]: h for h in board["hypotheses"]}
    best = hyps.get(board.get("best"))
    pool = board["hypotheses"] if task["type"] in ("comparacao", "decisao") else ([best] if best else [])
    ranked = lambda h: sorted(h["evidence"], key=lambda e: (bool(e.get("indirect")), -(e.get("reliability") or 0)))  # noqa: E731
    # o `tblue` também busca experiências sozinho: ecos de conclusões antigas ficam fora da evidência entregue
    ev = [e for h in pool for e in [x for x in ranked(h) if not _derived(x)][: 3 if len(pool) > 1 else 6]]
    return {
        "conclusion": board["conclusion"] or "", "confidence": board["confidence"],
        "evidence": [_ev(e, task["id"]) for e in ev],
        "objections": list(best["objections"]) if best else [], "contradictions": best["contradictions"] if best else 0,
        "validation": best["validation"] if best else None,
        "has_best": best is not None,
        "experiments": [x for x in board["experiments"] if x.get("id")],
        "turns": [{"agent": t["agent"], "nome": t["nome"], "text": t["text"]} for t in board["turns"]],
        "concepts": list(board["analysis"]["concepts"]), "board": board,
    }


def _from_council(d, task):
    ev, seen = [], set()
    for turn in d.get("transcript", []):
        for e in turn.get("evidence", []):
            if e.get("ref") and e["ref"] not in seen:
                seen.add(e["ref"])
                ev.append(_ev(e, task["id"]))
    leader_ok = d["confidence"] > 0
    return {
        "conclusion": d["decision"], "confidence": d["confidence"], "evidence": ev,
        "objections": [x["motivo"] for x in d.get("dissent", []) if x.get("motivo")] if leader_ok else [],
        "contradictions": 0, "validation": None, "has_best": leader_ok, "experiments": [],
        "turns": [{"agent": t["agent"], "nome": t["nome"], "text": t["text"]} for t in d.get("transcript", [])
                  if t["kind"] in ("posicao", "conclusao", "reacao")][:10],
        "concepts": [], "board": None, "decision_id": d["id"], "quality": d["quality"]["score"],
    }


def _run_board(task, query, wide, ctx, run_lab):
    team = set(task["team"])
    board = reasoning.prepare(query, _recall(query, wide, ctx))
    for agent, worker in WORKERS:
        if agent in team:
            worker(board)
    if "forja" in team:
        reasoning.tgreen(board, run_lab=run_lab)
    reasoning.conclude(board)
    return _from_board(board, task)


def _run_strategy(task, strategy, query, ctx, run_lab):
    if strategy == "debater":
        return _from_council(council.convene(query, force=True, run_lab=run_lab), task)
    return _run_board(task, query, strategy in ("ampliar", "pesquisar"), ctx, run_lab)


# ---------------------------------------------------------------- validação

def validate(task, res):
    """O validador confere o resultado por critérios objetivos. Bloqueantes reprovam; os demais viram avisos."""
    area = task["type"]
    direct = [e for e in res["evidence"] if e.get("ref") and not e.get("indirect")]
    origins = {e["origin"] for e in direct}
    blocking_obj = sorted({council._okey(o) for o in res["objections"]} & council.BLOCKING)
    unknown = (not res["has_best"]) or res["confidence"] <= 0 or res["conclusion"].lower().startswith("não tenho conhecimento")
    checks = [
        {"name": "conhecimento", "ok": not unknown, "blocking": True,
         "detail": "há conclusão fundamentada" if not unknown else "a memória não sustenta nenhuma conclusão"},
        {"name": "confianca", "ok": res["confidence"] >= MIN_CONFIDENCE, "blocking": True,
         "detail": f"confiança {res['confidence']:.2f} (mínimo {MIN_CONFIDENCE:.2f})"},
        {"name": "evidencia", "ok": bool(direct), "blocking": True, "detail": f"{len(direct)} evidência(s) direta(s)"},
        {"name": "coerencia", "ok": not res["contradictions"] and not (set(blocking_obj) & {"contradicao"}), "blocking": True,
         "detail": "sem contradição aberta" if not res["contradictions"] else f"{res['contradictions']} contradição(ões) aberta(s)"},
        {"name": "independencia", "ok": len(origins) >= 2 or bool(origins & {"laboratorio", "usuario"}), "blocking": False,
         "detail": "origens: " + (", ".join(sorted(origins)) or "nenhuma")},
    ]
    if area == "codigo":
        checks.append({"name": "teste", "ok": res["validation"] is True, "blocking": True,
                       "detail": "passou nos testes do laboratório" if res["validation"] is True else "sem teste válido no laboratório"})
    elif res["validation"] is False or "teste" in blocking_obj:
        checks.append({"name": "teste", "ok": False, "blocking": True, "detail": "falhou em experimento anterior"})
    ok = all(c["ok"] for c in checks if c["blocking"])
    return {"validator": task["validator"], "ok": ok, "score": round(sum(c["ok"] for c in checks) / len(checks), 3),
            "checks": checks, "issues": [c["name"] for c in checks if not c["ok"] and c["blocking"]],
            "warnings": [c["name"] for c in checks if not c["ok"] and not c["blocking"]]}


def _suggestions(task, issues):
    sub = task["subject"] or text.clip(task["text"], 40)
    out = []
    if {"conhecimento", "evidencia"} & set(issues):
        out.append(f"estude sobre {sub}  (ou: aprenda que <fato sobre {sub}>)")
    if "coerencia" in issues:
        out.append("contradicoes  (e depois: resolva contradicao <n> mantendo a|b)")
    if "teste" in issues:
        out.append("revise a especificação e use: experimente <código>")
    if "confianca" in issues and not out:
        out.append(f"ensine mais fatos sobre {sub}")
    return out


# ---------------------------------------------------------------- tarefa

def _say(trace, task, agent, action, summary, attempt=0):
    trace.append({"task": task["id"] if task else 0, "attempt": attempt, "agent": agent, "action": action, "summary": text.clip(summary, 300)})


def _research(task, researcher, trace):
    """Etapa de pesquisa pedida pelo usuário numa tarefa 'estudo'. Só aqui (ou em `pesquisar`) há rede."""
    topic = task["subject"] or task["text"]
    try:
        info = (researcher or (lambda t: study.study(t, include_news=False)))(topic)
    except Exception as e:  # sem rede, fonte indisponível etc.: a tarefa segue só com a memória
        info = {"ok": False, "error": f"{type(e).__name__}: {e}"}
    ok = bool(info and info.get("ok"))
    _say(trace, task, "nexo", "pesquisar", f"pesquisei '{topic}': " + ("ok" if ok else f"falhou ({(info or {}).get('error', 'sem retorno')})"))
    return {"topic": topic, "ok": ok, "links": ((info or {}).get("links") or [])[:5]}


def _execute(task, ctx, trace, run_lab, researcher, allow_research, max_attempts):
    query = task["text"]
    task["research"] = None
    if task["type"] == "estudo":
        task["research"] = _research(task, researcher, trace)
        query = f"o que é {task['subject']}"
    _say(trace, task, "orquestrador", "delegar",
         f"{agents.AGENT_AVATARS[task['lead']]['name']} lidera ({task['type']}); equipe: "
         + ", ".join(agents.AGENT_AVATARS[a]["name"] for a in task["team"])
         + f"; validador: {agents.AGENT_AVATARS[task['validator']]['name']}; estratégias: {' → '.join(task['strategies'][:max_attempts])}")
    attempts, final = [], None
    for n, strategy in enumerate(task["strategies"][:max_attempts], 1):
        start = time.perf_counter()
        res, err = None, None
        try:
            if strategy == "pesquisar":
                task["research"] = _research(task, researcher, trace)
            res = _run_strategy(task, strategy, query, ctx, run_lab)
        except Exception as e:  # um agente falhou: vira falha da tentativa, não do pedido inteiro
            err = f"{type(e).__name__}: {e}"
        verdict = validate(task, res) if res else {"validator": task["validator"], "ok": False, "score": 0.0, "checks": [],
                                                    "issues": ["erro"], "warnings": []}
        att = {"n": n, "strategy": strategy, "ok": verdict["ok"], "confidence": res["confidence"] if res else 0.0,
               "issues": verdict["issues"], "warnings": verdict["warnings"], "error": err,
               "duration_ms": int((time.perf_counter() - start) * 1000), "validation": verdict}
        attempts.append(att)
        if res:
            for t in res["turns"]:
                _say(trace, task, t["agent"], "trabalho", t["text"], n)
        _say(trace, task, task["validator"], "validar",
             ("aprovado" if verdict["ok"] else "reprovado: " + (", ".join(verdict["issues"]) or "erro")) + f" ({strategy}, score {verdict['score']:.2f})", n)
        better = final is None or verdict["ok"] or (res and not final[1]["ok"] and res["confidence"] > final[0]["confidence"])
        if res and better:
            final = (res, verdict, att)
        if verdict["ok"]:
            break
        if n < max_attempts and n < len(task["strategies"]):
            _say(trace, task, "orquestrador", "repetir", f"'{strategy}' não passou; tento '{task['strategies'][n]}'", n)
    res, verdict, att = final if final else (None, None, attempts[-1])
    ok = bool(res and verdict["ok"])
    status = "ok" if ok else ("parcial" if res and res["has_best"] and res["confidence"] > 0 else "falhou")
    issues = [] if ok else sorted({i for a in attempts for i in a["issues"]})
    return {
        "id": task["id"], "text": task["text"], "type": task["type"], "subject": task["subject"], "lead": task["lead"],
        "validator": task["validator"], "team": task["team"], "depends_on": task["depends_on"], "status": status,
        "strategy": att["strategy"], "conclusion": res["conclusion"] if res else "",
        "confidence": res["confidence"] if res else 0.0, "evidence": res["evidence"] if res else [],
        "experiments": res["experiments"] if res else [], "validation": verdict, "attempts": attempts,
        "issues": issues, "suggestions": _suggestions(task, issues), "research": task["research"],
        "decision_id": (res or {}).get("decision_id"), "_res": res,
    }


# ---------------------------------------------------------------- aprendizado

def _roles(task):
    roles = {a: "apoio" for a in task["team"]}
    roles[task["lead"]], roles[task["validator"]] = "lead", "validador"
    return roles


def _remember(task, skill_id, ok, strategy):
    """Compartilha a lição com os cinco agentes (memória individual do conselho): quem participou registra
    acerto/erro; os demais ficam sabendo que a habilidade existe."""
    name = agents.AGENT_AVATARS
    for a in council.AGENT_ORDER:
        took = a in task["team"]
        council.remember(a, "habilidade", task["text"],
                         f"habilidade #{skill_id} ({task['type']}): estratégia '{strategy}' " + ("funcionou" if ok else "falhou")
                         + ("" if took else f" — aprendida por {name[task['lead']]['name']}"),
                         decision_id=None, outcome=("acerto" if ok else "erro") if took else None)


def _learn(run_id, out, trace):
    """Atualiza confiança das estratégias e grava a solução; devolve o que ajustou (para o feedback do usuário)."""
    roles, ok = _roles(out), out["status"] == "ok"
    res = out["_res"]
    lab_validated = bool(res and res.get("validation") is True and out["experiments"])
    origin = "laboratorio" if lab_validated else "raciocinio"
    credit = {"task": out["id"], "area": out["type"], "agents": roles, "skills": []}
    failed = []
    for att in out["attempts"]:
        note = f"tarefa {out['id']}: " + ("aprovada" if att["ok"] else "reprovada (" + (att["error"] or ", ".join(att["issues"])) + ")")
        skills.learn_procedure(out["type"], att["strategy"], att["ok"], roles, run_id, note, origin if att["ok"] else "raciocinio")
        if not att["ok"]:
            failed.append(att["strategy"])
    win = out["strategy"] if ok else None
    if win:
        credit["skills"].append(skills.by_signature(skills.proc_signature(out["type"], win))["id"])
    refs = [e["ref"] for e in out["evidence"] if e.get("ref")]
    summary = out["conclusion"] if ok else (f"Não consegui: {', '.join(out['issues']) or 'sem resultado'}. " + (out["conclusion"] or ""))
    sol = skills.learn_solution(out["text"], out["type"], win, ok, summary, refs, failed, roles, run_id,
                                f"tarefa {out['id']}", origin, owner=out["lead"])
    credit["skills"].append(sol["id"])
    # habilidade sugerida (de um problema parecido) que guiou esta execução ganha ou perde confiança
    used = []
    for sk in out["_applied"]:
        if sk["id"] == sol["id"]:
            continue
        strategy = sk["solution"].get("strategy")
        followed_ok = ok and strategy == out["strategy"]
        followed_bad = strategy and not ok and out["attempts"][0]["strategy"] == strategy
        if followed_ok or followed_bad:
            skills.adjust(sk["id"], 1 if followed_ok else 0, 0 if followed_ok else 1, roles, run_id, f"aplicada na tarefa {out['id']}")
            credit["skills"].append(sk["id"])
        skills.mark_used(sk["id"])
        used.append(sk["id"])
    _remember(out, sol["id"], ok, win or out["attempts"][-1]["strategy"])
    _say(trace, out, "orquestrador", "aprender",
         f"habilidade #{sol['id']} {'reforçada' if ok else 'penalizada'} ({sol['before']:.2f} → {sol['after']:.2f})"
         + (f"; aplicadas: {', '.join('#' + str(i) for i in used)}" if used else ""))
    credit["learned"], credit["applied"] = sol["id"], used
    return credit


def _vote(credit, vote, sign):
    """Aplica (sign=+1) ou desfaz (sign=-1) o efeito de um 👍/👎 sobre as habilidades da tarefa."""
    for c in credit:
        for sid in c["skills"]:
            skills.adjust(sid, sign if vote > 0 else 0, sign if vote < 0 else 0, c["agents"], note=f"feedback do usuário ({'+' if vote > 0 else '-'})")


def feedback(run_id, vote):
    """👍/👎 do usuário sobre uma orquestração: ajusta a confiança das habilidades que a produziram."""
    row = db.row("SELECT * FROM orch_runs WHERE id=?", (run_id,))
    if not row or vote not in (-1, 0, 1):
        return None
    credit = json.loads(row["skills"] or "{}").get("credit", [])
    if row["feedback"]:
        _vote(credit, row["feedback"], -1)
    if vote:
        _vote(credit, vote, 1)
    db.run("UPDATE orch_runs SET feedback=? WHERE id=?", (vote, run_id))
    oplog.record("orquestrador", "feedback", f"#{run_id}: {'👍' if vote > 0 else '👎' if vote < 0 else 'removido'}", "ok", 0, run_id)
    return get(run_id)


# ---------------------------------------------------------------- execução completa

def _dump(v):
    return json.dumps(v, ensure_ascii=False, default=str)


@contextmanager
def _guard(run_id):
    """Se algo inesperado estourar, a execução fica marcada como 'erro' (e não presa em 'em andamento')."""
    try:
        yield
    except Exception:
        db.run("UPDATE orch_runs SET status='erro' WHERE id=?", (run_id,))
        raise


def run(problem, run_lab=True, allow_research=False, researcher=None, max_attempts=MAX_ATTEMPTS):
    """Orquestra o pedido: planeja, delega, valida, repete com outra estratégia, entrega evidências e aprende."""
    problem = re.sub(r"\s+", " ", (problem or "").strip())
    if not problem:
        raise ValueError("problema vazio")
    max_attempts = max(1, min(int(max_attempts), len(STRATEGIES)))
    started = time.perf_counter()
    rid = db.run("INSERT INTO orch_runs(problem,status,created_at) VALUES(?,?,?)", (problem, "em andamento", db.stamp())).lastrowid
    with oplog.timed("orquestrador", "orquestrar") as op, _guard(rid):
        trace, outs, credit, ctx = [], [], [], []
        tasks = plan(problem, allow_research)
        _say(trace, None, "orquestrador", "planejar", f"{len(tasks)} tarefa(s): " + "; ".join(f"{t['id']}) {t['type']}" for t in tasks))
        for t in tasks:
            for sk in t["applied"]:
                _say(trace, t, "orquestrador", "habilidade",
                     f"habilidade #{sk['id']} ({sk['guidance']}, confiança {sk['confidence']:.0%}, semelhança {sk['similarity']:.2f}) orienta a ordem das estratégias")
            out = _execute(t, ctx if t["depends_on"] else None, trace, run_lab, researcher, allow_research, max_attempts)
            out["_applied"] = t["applied"]
            outs.append(out)
            ctx = list(dict.fromkeys(ctx + ((out["_res"] or {}).get("concepts") or []) + ([text.norm(t["subject"])] if t["subject"] else [])))
        for out in outs:
            if out["_res"] and out["_res"].get("board") and (out["status"] == "ok" or out["_res"]["has_best"]):
                reasoning.persist(out["_res"]["board"])  # sessão de raciocínio do resultado escolhido
                out["session_id"] = out["_res"]["board"].get("session_id")
                if out["status"] == "ok":
                    cognition.learn(out["_res"]["board"])  # reforça relações usadas e registra a conclusão
            try:
                credit.append(_learn(rid, out, trace))
            except Exception as e:  # aprender nunca pode derrubar a entrega do resultado
                _say(trace, out, "orquestrador", "aprender", f"falha ao registrar aprendizado: {type(e).__name__}: {e}")
        ok_tasks = [o for o in outs if o["status"] == "ok"]
        status = "ok" if len(ok_tasks) == len(outs) else ("falhou" if not ok_tasks and not any(o["status"] == "parcial" for o in outs) else "parcial")
        confidence = round(sum(o["confidence"] for o in ok_tasks) / len(outs), 3)
        evidence = {}
        for o in outs:
            for e in o["evidence"]:
                cur = evidence.setdefault(e["ref"], {**e, "tasks": []})
                cur["tasks"].append(o["id"])
        flat = sorted(evidence.values(), key=lambda e: -e["reliability"])
        tasks_out = [{k: v for k, v in o.items() if not k.startswith("_")} for o in outs]
        answer = _answer(tasks_out)
        applied = [{"task": t["id"], "id": s["id"], "guidance": s["guidance"], "strategy": s["solution"].get("strategy"),
                    "confidence": s["confidence"], "similarity": s["similarity"]}
                   for t in tasks for s in t["applied"]]
        attempts = sum(len(o["attempts"]) for o in outs)
        plan_out = [{k: t[k] for k in ("id", "text", "type", "subject", "lead", "validator", "team", "depends_on", "strategies")} for t in tasks]
        ms = int((time.perf_counter() - started) * 1000)
        db.run(
            "UPDATE orch_runs SET status=?, plan=?, tasks=?, evidence=?, result=?, confidence=?, attempts=?, skills=?, trace=?, duration_ms=? WHERE id=?",
            (status, _dump(plan_out), _dump(tasks_out), _dump(flat), answer, confidence, attempts,
             _dump({"applied": applied, "credit": credit}), _dump(trace), ms, rid),
        )
        op.summary = f"#{rid} {text.clip(problem, 50)} → {status}, {len(ok_tasks)}/{len(outs)} tarefa(s), {attempts} tentativa(s)"
        op.ref_id = rid
    return get(rid)


def _answer(tasks):
    if len(tasks) == 1:
        t = tasks[0]
        return t["conclusion"] if t["status"] == "ok" else _unverified(t)
    return "\n".join(f"{t['id']}) {text.clip(t['text'], 60)}: " + (t["conclusion"] if t["status"] == "ok" else _unverified(t)) for t in tasks)


def _unverified(t):
    why = ", ".join(t["issues"]) or "sem resultado"
    return (f"Não consegui validar ({why})." + (f" Melhor tentativa: {t['conclusion']}" if t["conclusion"] and t["status"] == "parcial" else ""))


# ---------------------------------------------------------------- consulta e apresentação

def get(run_id):
    r = db.row("SELECT * FROM orch_runs WHERE id=?", (run_id,))
    if not r:
        return None
    for k in ("plan", "tasks", "evidence", "skills", "trace"):
        r[k] = json.loads(r[k]) if r.get(k) else ([] if k != "skills" else {})
    r["text"] = render(r)
    return r


def runs(limit=20):
    return db.rows("SELECT id, problem, status, confidence, attempts, feedback, duration_ms, created_at FROM orch_runs "
                   "ORDER BY id DESC LIMIT ?", (max(1, min(int(limit), 200)),))


def render(r, trace=False):
    name = lambda a: agents.AGENT_AVATARS[a]["name"]  # noqa: E731
    mark = {"ok": "✔", "parcial": "◐", "falhou": "✖"}
    lines = [f"🎼 Orquestração #{r['id']} — {r['status']} · confiança {r['confidence']:.0%} · {len(r['tasks'])} tarefa(s) · {r['attempts']} tentativa(s)"]
    for t in r["tasks"]:
        lines.append(f"{t['id']}. {mark[t['status']]} [{t['type']}] {text.clip(t['text'], 80)}")
        lines.append(f"   líder {name(t['lead'])} · validador {name(t['validator'])} · equipe: {', '.join(name(a) for a in t['team'])}")
        lines.append("   tentativas: " + " → ".join(f"{a['strategy']} {'✓' if a['ok'] else '✗'}" + ("" if a["ok"] else f" ({a['error'] or ', '.join(a['issues'])})")
                                                    for a in t["attempts"]))
        lines.append("   " + (t["conclusion"] if t["status"] == "ok" else _unverified(t)))
        for e in t["evidence"][:4]:
            lines.append(f"     • [{e['ref']}] {text.clip(e['text'], 110)} (origem {e['origin']}, confiab. {e['reliability']:.2f}"
                         + (", indireta)" if e.get("indirect") else ")"))
        for sug in t["suggestions"]:
            lines.append(f"     → tente: {sug}")
    applied = (r.get("skills") or {}).get("applied", [])
    if applied:
        lines.append("Habilidades aplicadas: " + "; ".join(f"#{a['id']} ({a['guidance']}, {a['confidence']:.0%})" for a in applied))
    if trace:
        lines.append("Colaboração:")
        lines += [f"  t{x['task']}.{x['attempt']} {x['agent']} · {x['action']}: {x['summary']}" for x in r["trace"]]
    return "\n".join(lines)
