"""Ciclo cognitivo integrado: recuperar → raciocinar → experimentar → validar → aprender.

Conecta a Memória Associativa (`memory`), o Motor de Raciocínio (`reasoning`) e o
Laboratório (`lab`). Cada fase é cronometrada, registrada no histórico de operações
e devolvida para a interface.
"""

import json
import time

from . import brain, db, memory, oplog, reasoning, text

PHASES = ("recuperar", "raciocinar", "experimentar", "validar", "aprender")


def _phase(phases, name, start, summary, data=None):
    phases.append({"phase": name, "ms": int((time.perf_counter() - start) * 1000), "summary": summary, **({"data": data} if data else {})})


def cycle(problem, run_lab=True):
    problem = (problem or "").strip()
    phases = []
    with oplog.timed("ciclo", "ciclo") as op:
        # 1. recuperar
        t = time.perf_counter()
        recalled = memory.recall(problem)
        _phase(phases, "recuperar", t, f"{len(recalled['items'])} item(ns); associados: {', '.join(recalled['expansion'][:4]) or '—'}",
               {"items": [{k: i[k] for k in ("type", "text", "origin", "reliability", "score")} for i in recalled["items"][:6]]})
        # 2. raciocinar (análise, etapas, hipóteses, TBlue/TYellow/TGray)
        t = time.perf_counter()
        board = reasoning.prepare(problem, recalled)
        reasoning.deliberate(board)
        _phase(phases, "raciocinar", t, f"tipo {board['analysis']['type']}; {len(board['steps'])} etapa(s); {len(board['hypotheses'])} hipótese(s)")
        # 3. experimentar (TGreen + laboratório)
        t = time.perf_counter()
        reasoning.tgreen(board, run_lab=run_lab)
        exps = board["experiments"]
        _phase(phases, "experimentar", t, (f"{len(exps)} experimento(s): " + ", ".join(f"#{e.get('id')} {e.get('status')}" for e in exps if e.get("id")))
               if exps else "nenhum experimento executável", {"experiments": exps})
        # 4. validar (TGray revisa + TPink compara e conclui)
        t = time.perf_counter()
        reasoning.conclude(board)
        reasoning.persist(board)
        _phase(phases, "validar", t, f"confiança {board['confidence']:.2f}", {"comparison": board.get("comparison", [])[:4]})
        # 5. aprender
        t = time.perf_counter()
        learned = learn(board)
        _phase(phases, "aprender", t, "; ".join(learned["summary"]) or "nada novo a registrar", learned)
        cid = db.run(
            "INSERT INTO cycles(problem,phases,conclusion,confidence,learned,created_at) VALUES(?,?,?,?,?,?)",
            (problem, json.dumps(phases, ensure_ascii=False, default=str), board["conclusion"], board["confidence"],
             json.dumps(learned, ensure_ascii=False, default=str), db.stamp()),
        ).lastrowid
        op.summary = f"#{cid} {text.clip(problem, 60)} → {board['confidence']:.0%}"
        op.ref_id = cid
    return {"id": cid, "problem": problem, "phases": phases, "board": board, "learned": learned,
            "conclusion": board["conclusion"], "confidence": board["confidence"]}


def learn(board):
    """Transforma o resultado do raciocínio em memória durável."""
    a = board["analysis"]
    out = {"summary": [], "experience_id": None, "reinforced": [], "weakened": [], "contradictions": []}
    hyps = {h["id"]: h for h in board["hypotheses"]}
    best = hyps.get(board.get("best"))
    if not best:
        return out
    validated = best["validation"] is True
    # reforça as arestas que sustentaram uma conclusão confiável; enfraquece as de hipóteses refutadas
    if board["confidence"] >= 0.5 or validated:
        ids = [int(e["ref"].split(":")[1]) for e in best["evidence"] if str(e.get("ref", "")).startswith("edge:")]
        if ids:
            brain.adjust(ids, 0.1)
            out["reinforced"] = ids
            out["summary"].append(f"reforcei {len(ids)} relação(ões) usada(s)")
    for h in board["hypotheses"]:
        if h["validation"] is False:
            ids = [int(e["ref"].split(":")[1]) for e in h["evidence"] if str(e.get("ref", "")).startswith("edge:")]
            if ids:
                brain.adjust(ids, -0.2)
                out["weakened"] += ids
            # se a memória dizia que funcionava e o teste agora falhou, isso é uma contradição experimental
            for e in h["evidence"]:
                if str(e.get("ref", "")).startswith(("exp:", "lab:")) and e.get("origin") == "laboratorio":
                    for x in board["experiments"]:
                        if x.get("id") and x.get("status") not in ("sucesso", "corrigido"):
                            cid = memory.register_contradiction(
                                "experimental", text.norm(h["about"]), e["ref"], f"lab:{x['id']}", e["text"],
                                f"Experimento #{x['id']} falhou ({x.get('passed')}/{x.get('total')})", 0.9)
                            out["contradictions"].append(cid)
    # a conclusão vira experiência com origem 'raciocinio' (ou 'laboratorio' se validada por teste)
    if board["confidence"] > 0:
        origin = "laboratorio" if validated else "raciocinio"
        concepts = [text.norm(c) for c in a["concepts"] + a["options"] if c]
        eid = memory.store_experience(
            "conclusao", a["subject"] or text.clip(a["problem"], 60),
            f"{board['conclusion']} (confiança {board['confidence']:.2f})", origin,
            outcome="sucesso" if validated else None,
            data={"session_id": board.get("session_id"), "type": a["type"], "problem": a["problem"]},
            concepts=concepts, signature=f"conc:{text.norm(a['problem'])[:120]}",
        )
        out["experience_id"] = eid
        out["summary"].append(f"registrei a conclusão como experiência #{eid} ({origin})")
    # associa opções/conceitos citados juntos no mesmo problema (memória associativa)
    linked = [c for c in a["options"] if brain.resolve(c)]
    if len(linked) >= 2:
        memory.associate(linked[0], linked[1], "relaciona-se com", "raciocinio")
        out["summary"].append(f"associei {linked[0]} ↔ {linked[1]}")
    return out


def render(res):
    lines = ["🔁 Ciclo cognitivo #%d" % res["id"]]
    for p in res["phases"]:
        lines.append(f"  {PHASES.index(p['phase']) + 1}. {p['phase']} ({p['ms']} ms): {p['summary']}")
    lines.append(reasoning.render(res["board"]))
    return "\n".join(lines)


def cycles(limit=20):
    out = db.rows("SELECT * FROM cycles ORDER BY id DESC LIMIT ?", (limit,))
    for r in out:
        r["phases"] = json.loads(r["phases"]) if r.get("phases") else []
        r["learned"] = json.loads(r["learned"]) if r.get("learned") else {}
    return out
