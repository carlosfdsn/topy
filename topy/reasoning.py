"""Motor de Raciocínio do Topy (arquitetura de quadro-negro, sem LLM).

Fluxo:
1. `prepare`: analisa o problema (tipo, conceitos, opções, restrições, subquestões),
   divide em etapas e formula hipóteses a partir do que a memória recuperou.
2. `deliberate`: os agentes trabalham sobre o quadro-negro compartilhado:
   - TBlue (Nexo): anexa evidências a cada hipótese, com origem e confiabilidade;
   - TYellow (Faísca): procura associações no grafo (ativação espalhada) e propõe alternativas;
   - TGray (Dúvida): procura contradições, evidência fraca ou de fonte única e aplica penalidades.
3. `experiment`: TGreen (Forja) valida no Laboratório o que é testável (código) e usa
   experiências anteriores registradas na memória para o restante.
4. `conclude`: TPink (Eco) compara as hipóteses por critérios ponderados e escreve a
   conclusão, com confiança e justificativa rastreável.

Todas as pontuações vêm de dados reais do banco (pesos, origens, contradições,
resultados de testes); nada é sorteado.
"""

import json
import math
import re

from . import agents, brain, db, lab, memory, oplog, synth, text

WEIGHTS = {"evidencia": 0.25, "confiabilidade": 0.20, "relevancia": 0.15, "coerencia": 0.15, "validacao": 0.15, "associacao": 0.10}
DEFINITION_RELATIONS = set(brain.DEFINITION_RELATIONS)
CODE_VERBS = re.compile(r"\b(?:crie|criar|implemente|implementar|escreva|programe|gere|gerar|codigo|funcao|algoritmo|script)\b")
CLAIM = re.compile(r"\s(nao e|não é|nao sao|não são|é|e|são|sao|tem|têm|fica em|foi criado por|foi criado em|usa|serve para)\s", re.I)


# ---------------------------------------------------------------- análise

def _clauses(problem):
    parts = re.split(r"\s*(?:;|\n|\be depois\b|\bem seguida\b|\bdepois\b|\b\d+[.)]\s)\s*", problem)
    return [p.strip(" ,.") for p in parts if p and len(p.strip(" ,.")) > 3]


def analyze(problem):
    raw = (problem or "").strip()
    f = text.norm(raw).rstrip(" ?!.")
    a = {"problem": raw, "type": "geral", "subject": "", "options": [], "goal": "", "claim": None,
         "concepts": memory.concepts_in(raw), "keywords": text.keywords(raw)[:8], "constraints": [],
         "subquestions": _clauses(raw)}
    a["constraints"] = [m.group(0) for m in re.finditer(r"\b(?:sem|com no maximo|no maximo|deve|nao pode|precisa)\s+[^,;.]+", f)]
    _, examples = synth.parse_examples(raw)
    if examples or (CODE_VERBS.search(f) and (lab.find_template(raw) or "funcao" in f or "codigo" in f)):
        a["type"] = "codigo"
        a["subject"] = (lab.find_template(raw) or {}).get("id", "") or (synth.parse_examples(raw)[0] or "função")
        return a
    m = re.search(r"diferenca entre (.+?) e (.+)$", f) or re.search(r"compar\w* (.+?) (?:com|e|vs|versus) (.+)$", f) \
        or re.search(r"^(.+?) (?:vs|versus) (.+)$", f)
    if m:
        a["type"], a["options"] = "comparacao", [m.group(1).strip(), _cut_goal(m.group(2).strip(), a)]
        a["subject"] = a["options"][0]
        return a
    if re.search(r"\b(?:devo|deveria|vale a pena|qual (?:e )?(?:o |a )?melhor|qual escolher|escolher entre|qual usar)\b", f) or " ou " in f:
        opts = re.search(r"(?:entre|usar|escolher|melhor)\s+(.+?)\s+(?:ou|e)\s+(.+)$", f) or re.search(r"(\S+(?:\s\S+)?)\s+ou\s+(.+)$", f)
        if opts:
            a["type"] = "decisao"
            a["options"] = [_strip_lead(opts.group(1)), _cut_goal(opts.group(2).strip(), a)]
            a["subject"] = a["options"][0]
            return a
    m = re.search(r"^(?:e verdade que|sera que|confirme que|verifique (?:se|que)|confere que)\s+(.+)$", f)
    if m:
        claim = m.group(1)
        c = CLAIM.search(" " + claim + " ")
        if c:
            subj = brain_strip(claim[: c.start()])
            obj = claim[c.end() - 1 :].strip()
            rel = text.norm(c.group(1))
            rel = {"e": "é", "sao": "são", "nao e": "não é", "nao sao": "não são"}.get(rel, rel)
            a["type"], a["claim"], a["subject"] = "verificacao", {"subject": subj, "relation": rel, "object": obj}, subj
            return a
    m = re.search(r"^(?:por que|porque|por qual motivo)\s+(.+)$", f)
    if m:
        a["type"], a["subject"] = "causal", _main_subject(m.group(1), a)
        return a
    m = re.search(r"^(?:como (?:fazer|faco|posso|funciona)?\s*)(.+)$", f)
    if m and f.startswith("como"):
        a["type"], a["subject"] = "procedimento", _main_subject(m.group(1), a)
        return a
    m = re.search(r"^(?:o que (?:e|sao)|defina|explique|quem (?:e|foi))\s+(.+)$", f)
    if m:
        a["type"], a["subject"] = "definicao", _main_subject(m.group(1), a)
        return a
    a["subject"] = _main_subject(f, a)
    return a


def brain_strip(s):
    return re.sub(r"^(?:o|a|os|as|um|uma)\s+", "", s.strip())


def _strip_lead(s):
    return re.sub(r"^(?:usar|aprender|escolher|o|a|os|as)\s+", "", s.strip())


def _cut_goal(s, a):
    m = re.search(r"\s+(?:para|pra|no|na|em)\s+(.+)$", s)
    if m:
        a["goal"] = m.group(1).strip()
        return s[: m.start()].strip()
    return s


def _main_subject(rest, a):
    found = memory.concepts_in(rest)
    if found:
        return found[0]
    kws = text.keywords(rest)
    return brain_strip(rest) if len(rest.split()) <= 4 else (kws[0] if kws else rest)


def decompose(a):
    steps = []

    def add(kind, desc, agent=None):
        steps.append({"id": len(steps) + 1, "kind": kind, "description": desc, "agent": agent,
                      "status": "pendente", "result": None})

    t = a["type"]
    if t == "codigo":
        add("analisar", "Extrair a especificação (exemplos de entrada/saída ou modelo conhecido)", "nexo")
        add("recuperar", "Procurar na memória código já validado para essa especificação", "nexo")
        add("hipoteses", "Formular implementações candidatas", "faisca")
        add("experimentar", "Executar no laboratório isolado e rodar os testes", "forja")
        add("criticar", "Verificar falhas, erros e correções aplicadas", "duvida")
        add("concluir", "Escolher a implementação validada e registrar o aprendizado", "eco")
    elif t in ("comparacao", "decisao"):
        for o in a["options"]:
            add("recuperar", f"Recuperar o que sei sobre {o}", "nexo")
        add("associar", "Buscar associações de cada opção" + (f" com o objetivo '{a['goal']}'" if a["goal"] else ""), "faisca")
        add("hipoteses", "Formular hipóteses (diferenças / opção mais adequada)", "faisca")
        add("criticar", "Checar contradições e confiabilidade das fontes", "duvida")
        add("experimentar", "Procurar experimentos anteriores sobre as opções", "forja")
        add("concluir", "Comparar por critérios ponderados e concluir", "eco")
    elif t == "verificacao":
        add("recuperar", f"Localizar na memória fatos sobre {a['subject']}", "nexo")
        add("hipoteses", "Hipóteses: verdadeira, falsa ou indeterminada", "faisca")
        add("criticar", "Procurar contradições e avaliar confiabilidade", "duvida")
        add("experimentar", "Usar experimentos anteriores, se houver", "forja")
        add("concluir", "Emitir veredito com grau de confiança", "eco")
    else:
        add("recuperar", f"Recuperar conhecimento sobre {a['subject'] or 'o problema'} (significado e contexto)", "nexo")
        add("associar", "Expandir por associações no grafo", "faisca")
        add("hipoteses", "Formular respostas candidatas", "faisca")
        add("criticar", "Checar contradições, fonte única e baixa confiabilidade", "duvida")
        add("experimentar", "Procurar experiências práticas registradas", "forja")
        add("concluir", "Sintetizar a resposta fundamentada", "eco")
    for i, q in enumerate(a["subquestions"][1:], 2):
        add("subtarefa", f"Subtarefa {i}: {text.clip(q, 90)}", "nexo")
    return steps


# ---------------------------------------------------------------- quadro-negro

def _turn(board, agent_id, message, data=None):
    p = agents.AGENT_AVATARS[agent_id]
    board["turns"].append({"agent": agent_id, "codename": p["codename"], "nome": p["name"], "papel": p["funcao"],
                           "avatar": p["image"], "text": message, **({"data": data} if data else {})})


def _done(board, kind, result):
    for s in board["steps"]:
        if s["kind"] == kind and s["status"] == "pendente":
            s["status"], s["result"] = "concluida", result
            return


def _hyp(board, statement, about, kind="resposta", meta=None):
    h = {"id": len(board["hypotheses"]) + 1, "statement": statement, "about": about, "kind": kind,
         "evidence": [], "objections": [], "associations": [], "validation": None,
         "contradictions": 0, "scores": {}, "total": 0.0, **(meta or {})}
    board["hypotheses"].append(h)
    return h


def prepare(problem, recalled=None):
    a = analyze(problem)
    board = {"problem": problem, "analysis": a, "steps": decompose(a), "hypotheses": [], "turns": [],
             "recalled": recalled or {"items": []}, "experiments": [], "conclusion": None, "confidence": 0.0}
    _done(board, "analisar", f"tipo: {a['type']}")
    items = board["recalled"]["items"]
    t = a["type"]
    if t == "codigo":
        _done(board, "recuperar", "consultado")
        _done(board, "hipoteses", "implementações candidatas serão geradas no laboratório")
        _hyp(board, f"Existe uma implementação para '{text.clip(problem, 80)}' que passa nos testes", a["subject"], "codigo")
    elif t in ("comparacao", "decisao"):
        for o in a["options"]:
            facts = _facts_about(o)
            _done(board, "recuperar", f"{len(facts)} fato(s) sobre {o}")
            stmt = (f"{o} é a opção mais adequada" + (f" para {a['goal']}" if a["goal"] else "")) if t == "decisao" \
                else f"{o} se distingue por: " + ("; ".join(_short(f) for f in _exclusive(o, a["options"])[:3]) or "sem atributos exclusivos conhecidos")
            _hyp(board, stmt, o, "opcao", {"facts": facts})
        _done(board, "hipoteses", f"{len(board['hypotheses'])} hipótese(s)")
    elif t == "verificacao":
        c = a["claim"]
        _done(board, "recuperar", f"{len(_facts_about(c['subject']))} fato(s) sobre {c['subject']}")
        neg = c["relation"].startswith("não")
        base = f"{c['subject']} {c['relation']} {c['object']}"
        _hyp(board, f"A afirmação é verdadeira: {base}", c["subject"], "verdadeira", {"negated": neg})
        _hyp(board, f"A afirmação é falsa: {base}", c["subject"], "falsa", {"negated": neg})
        _done(board, "hipoteses", "verdadeira / falsa")
    else:
        subject = a["subject"]
        facts = [i for i in items if i["type"] in ("fato", "resumo", "experiencia")]
        about = [i for i in facts if i["subject"] == text.norm(subject)] or facts
        # relações associativas ('relaciona-se com') entram como associações, não como respostas
        answers = [i for i in about if i.get("relation") != "relaciona-se com"] or about
        if t == "definicao":
            answers.sort(key=lambda i: 0 if (i.get("relation") in DEFINITION_RELATIONS or i["type"] == "resumo") else 1)
        top_sim = max((i.get("similarity", 0) for i in answers), default=0) or 1
        seen = []
        for it in answers[:6]:
            stmt = _short(it)
            if any(text.dedupe([s, stmt])[-1:] != [stmt] for s in seen):
                continue
            seen.append(stmt)
            definitional = it.get("relation") in DEFINITION_RELATIONS or it["type"] == "resumo"
            relevance = 1.0 if (t == "definicao" and definitional) else round(0.4 + 0.6 * it.get("similarity", 0) / top_sim, 3)
            h = _hyp(board, stmt, subject, "resposta", {"source_ref": it["ref"], "relation": it.get("relation")})
            h["scores"]["relevancia"] = relevance
            if len(seen) >= 4:
                break
        _done(board, "recuperar", f"{len(items)} item(ns) recuperado(s)")
        _done(board, "hipoteses", f"{len(board['hypotheses'])} resposta(s) candidata(s)")
    return board


def _short(item):
    t = item.get("text") or ""
    if item.get("type") == "resumo" and ":" in t:
        t = t.split(":", 1)[1]
    return text.clip_sentences(t.strip(), 220) or text.clip(t, 220)


def _facts_about(subject, limit=20):
    key = brain.resolve(subject) or text.norm(subject)
    out = []
    for r in brain.facts(key, limit=limit):
        out.append({"type": "fato", "ref": f"edge:{r['id']}", "id": r["id"], "subject": r["subject"],
                    "relation": r["relation"], "object": r["object"], "text": brain.fact_sentence(r),
                    "origin": r["source"], "reliability": memory.edge_reliability(r["source"], r["weight"])})
    for x in memory.experiences(subject, limit=10):
        out.append({"type": "experiencia", "ref": f"exp:{x['id']}", "id": x["id"], "subject": text.norm(x["topic"]),
                    "text": f"{x['topic']}: {x['content']}", "origin": x["origin"], "reliability": x["reliability"],
                    "outcome": x["outcome"], "kind": x["kind"]})
    return out


def _exclusive(option, options):
    mine = _facts_about(option)
    others = {text.norm(f.get("object", "")) for o in options if o != option for f in _facts_about(o) if f["type"] == "fato"}
    return [f for f in mine if f["type"] == "fato" and text.norm(f.get("object", "")) not in others]


# ---------------------------------------------------------------- agentes

def _negated(relation):
    return bool(memory.NEGATION.match(text.norm(relation or "")))


def _supports(item, h):
    """Outro item corrobora a hipótese: mesmo sujeito e conteúdo equivalente (Jaccard ≥ 0,6)."""
    if item.get("relation") == "relaciona-se com" or item["subject"] != text.norm(h["about"]):
        return False
    if _negated(item.get("relation")) != _negated(h.get("relation")):
        return False  # 'X não é Y' nunca sustenta 'X é Y
    a, b = set(text.keywords(_short(item))), set(text.keywords(h["statement"]))
    return bool(a and b) and len(a & b) / len(a | b) >= 0.6


def tblue(board):
    """Nexo/TBlue: evidências com origem e confiabilidade para cada hipótese."""
    a, items = board["analysis"], board["recalled"]["items"]
    total = 0
    for h in board["hypotheses"]:
        if h["kind"] == "codigo":
            prior = lab.recall_validated(a["problem"])
            if prior:
                h["evidence"].append({"ref": f"lab:{prior['id']}", "text": f"Experimento #{prior['id']} validou '{prior['title']}' ({prior['passed']}/{prior['total']})",
                                      "origin": "laboratorio", "reliability": 0.95})
        elif h["kind"] == "opcao":
            goal_terms = set(text.keywords(a["goal"]))
            for f in h.get("facts", []):
                rel = f["reliability"]
                relevant = not goal_terms or goal_terms & set(text.keywords(f["text"]))
                if relevant:
                    h["evidence"].append({**{k: f.get(k) for k in ("ref", "text", "origin", "reliability", "outcome")}, "weight": 1.0})
                elif f["type"] == "fato":
                    h["evidence"].append({"ref": f["ref"], "text": f["text"], "origin": f["origin"], "reliability": rel,
                                          "weight": 0.15, "indirect": True})
            direct = [e for e in h["evidence"] if not e.get("indirect")]
            h["scores"]["relevancia"] = round(len(direct) / len(h["evidence"]), 3) if h["evidence"] else 0.0
        elif h["kind"] in ("verdadeira", "falsa"):
            c = a["claim"]
            for f in _facts_about(c["subject"]):
                if f["type"] != "fato":
                    continue
                s, rel, o, neg = memory._polarity(text.norm(c["subject"]), f["relation"], f["object"])
                _, crel, cobj, cneg = memory._polarity(text.norm(c["subject"]), c["relation"], c["object"])
                if rel != crel and not (rel in ("é", "são", "definição") and crel in ("é", "são")):
                    continue
                same_obj = memory._similar(o, cobj) or bool(set(text.keywords(o)) & set(text.keywords(cobj)) and
                                                            len(set(text.keywords(cobj)) - set(text.keywords(o))) <= 1)
                if not same_obj:
                    continue
                agrees = neg == cneg
                if (h["kind"] == "verdadeira") == agrees:
                    h["evidence"].append({"ref": f["ref"], "text": f["text"], "origin": f["origin"], "reliability": f["reliability"]})
        else:
            src = h.get("source_ref")
            for it in items:
                if it["ref"] == src or _supports(it, h):
                    h["evidence"].append({k: it.get(k) for k in ("ref", "text", "origin", "reliability")})
        total += len(h["evidence"])
    rels = [e["reliability"] for h in board["hypotheses"] for e in h["evidence"]]
    avg = sum(rels) / len(rels) if rels else 0
    origins = sorted({e["origin"] for h in board["hypotheses"] for e in h["evidence"]})
    msg = (f"Levantei {total} evidência(s) para {len(board['hypotheses'])} hipótese(s); confiabilidade média {avg:.2f}"
           + (f"; origens: {', '.join(origins)}." if origins else ".")) if board["hypotheses"] else \
        "Não encontrei nada na memória que responda a isso."
    _turn(board, "nexo", msg, {"evidencias": total, "confiabilidade_media": round(avg, 3)})


def tyellow(board):
    """Faísca/TYellow: associações (ativação espalhada) e hipóteses alternativas."""
    a = board["analysis"]
    seeds = {c: 1.0 for c in a["concepts"]}
    for o in a["options"]:
        k = brain.resolve(o)
        if k:
            seeds[k] = 1.0
    goal = set(memory.concepts_in(a["goal"])) | set(text.keywords(a["goal"]))
    spread = memory.spread(seeds, depth=2) if seeds else []
    act = {i["concept"]: i for i in spread}
    top = max((i["activation"] for i in spread), default=1.0) or 1.0
    for h in board["hypotheses"]:
        key = brain.resolve(h["about"]) or text.norm(h["about"])
        if h["kind"] == "opcao" and goal:
            mine = memory.spread({key: 1.0}, depth=2) if key else []
            hits = [i for i in mine if i["concept"] in goal or set(i["concept"].split()) & goal]
            score = min(1.0, sum(i["activation"] for i in hits))
            h["associations"] = [{"concept": i["concept"], "path": i["path"]} for i in hits[:3]]
            h["scores"]["associacao"] = round(score, 3)
        else:
            mine = act.get(key)
            h["scores"]["associacao"] = round((mine["activation"] / top) if mine else 0.0, 3)
            related = [i for i in spread if i["concept"] != key][:3]
            h["associations"] = [{"concept": i["concept"], "path": i["path"]} for i in related]
    alt = None
    if a["type"] in ("geral", "definicao", "causal", "procedimento") and not board["hypotheses"] and spread:
        cand = next((i for i in spread if i["concept"] not in seeds), None)
        if cand:
            d = brain.define(cand["concept"])
            if d:
                alt = _hyp(board, d[0], cand["concept"], "alternativa", {"source_ref": f"edge:{d[1][0]}"})
                alt["evidence"].append({"ref": f"edge:{d[1][0]}", "text": d[0], "origin": "grafo", "reliability": 0.5})
    _done(board, "associar", f"{len(spread)} conceito(s) ativado(s)")
    names = [memory.adjacency()[1].get(i["concept"], i["concept"]) for i in spread
             if i["concept"] not in seeds and memory.is_concept_name(i["concept"])][:4]
    goal_links = [h for h in board["hypotheses"] if h["kind"] == "opcao" and h["associations"]]
    msg = ("Conexões encontradas no grafo: " + ", ".join(names) + "." if names else
           ("" if goal_links else "Não achei conexões relevantes no grafo."))
    if alt:
        msg += f" Proponho uma alternativa a partir de '{alt['about']}'."
    if any(h["kind"] == "opcao" and h["associations"] for h in board["hypotheses"]):
        best = max((h for h in board["hypotheses"] if h["kind"] == "opcao"), key=lambda h: h["scores"].get("associacao", 0))
        msg += f" Pelo critério de associação, {best['about']} é a opção mais ligada ao objetivo."
        msg = msg.strip()
    _turn(board, "faisca", msg, {"ativados": len(spread)})


def tgray(board):
    """Dúvida/TGray: contradições, evidência fraca, fonte única, ausência de evidência."""
    subjects = {brain.resolve(h["about"]) or text.norm(h["about"]) for h in board["hypotheses"] if h["about"]}
    cids = []
    for s in subjects:
        if s:
            cids += memory.detect_contradictions(s)
    open_c = [c for c in memory.list_contradictions("aberta", limit=200) if c["id"] in cids]
    objections = []
    for h in board["hypotheses"]:
        h["objections"] = []
        refs = {e["ref"] for e in h["evidence"] if not e.get("indirect")}
        h["contradictions"] = sum(1 for c in open_c if c["a_ref"] in refs or c["b_ref"] in refs)
        if h["contradictions"]:
            h["objections"].append(f"{h['contradictions']} contradição(ões) aberta(s) envolvem a evidência")
        if not h["evidence"] and h["kind"] != "codigo":
            h["objections"].append("nenhuma evidência direta")
        weak = [e for e in h["evidence"] if (e.get("reliability") or 0) < 0.5 and not e.get("indirect")]
        if weak:
            h["objections"].append(f"{len(weak)} evidência(s) de baixa confiabilidade")
        origins = {e["origin"] for e in h["evidence"]}
        if len(h["evidence"]) >= 1 and len(origins) == 1 and "laboratorio" not in origins and "usuario" not in origins:
            h["objections"].append(f"fonte única ({next(iter(origins))})")
        if h.get("validation") is False:
            h["objections"].append("falhou no teste prático")
        objections += h["objections"]
    _done(board, "criticar", f"{len(open_c)} contradição(ões); {len(objections)} objeção(ões)")
    if open_c:
        msg = "Atenção: há contradição na memória — " + "; ".join(f"'{c['a_text']}' × '{c['b_text']}'" for c in open_c[:2]) + "."
    elif objections:
        msg = "Ressalvas: " + "; ".join(sorted(set(objections))[:4]) + "."
    else:
        msg = "Não encontrei contradições nem fontes fracas nas evidências."
    _turn(board, "duvida", msg, {"contradicoes": [c["id"] for c in open_c]})


def deliberate(board):
    tblue(board)
    tyellow(board)
    tgray(board)
    return board


def tgreen(board, run_lab=True):
    """Forja/TGreen: valida no laboratório o que é testável; usa experiências anteriores no resto."""
    a = board["analysis"]
    msgs = []
    for h in board["hypotheses"]:
        if h["kind"] == "codigo":
            if not run_lab:
                continue
            res = lab.create(a["problem"])
            board["experiments"].append({k: res.get(k) for k in (
                "id", "status", "passed", "total", "method", "final_code", "fixed_by", "title", "reason", "ok")})
            if res.get("ok") and res.get("status") in ("sucesso", "corrigido"):
                h["validation"] = True
                h["evidence"].append({"ref": f"lab:{res['id']}", "text": f"Experimento #{res['id']}: {res['passed']}/{res['total']} testes",
                                      "origin": "laboratorio", "reliability": 0.95})
                h["statement"] = f"Implementação validada ({res['method']}): " + text.clip(res["final_code"].strip().replace("\n", " ⏎ "), 160)
                h["code"] = res["final_code"]
                msgs.append(f"Experimento #{res['id']} passou em {res['passed']}/{res['total']} testes" +
                            (f" após corrigir {', '.join(f['error'] for f in res['fixed_by'])}" if res.get("fixed_by") else "") + ".")
            elif res.get("ok"):
                h["validation"] = False
                msgs.append(f"Experimento #{res['id']} falhou ({res['passed']}/{res['total']}): {res['diagnosis']['explanation']}")
            else:
                h["validation"] = None
                msgs.append("Não consegui gerar um experimento: " + res.get("reason", ""))
        else:
            exps = [x for x in memory.experiences(h["about"], limit=20) if x["kind"] == "experimento"]
            if exps:
                ok = sum(1 for x in exps if x["outcome"] == "sucesso")
                h["validation"] = ok >= len(exps) - ok
                msgs.append(f"{h['about']}: {ok}/{len(exps)} experimento(s) anterior(es) bem-sucedido(s).")
    _done(board, "experimentar", "; ".join(msgs) or "nada testável em laboratório")
    if not msgs:
        msgs.append("Nada aqui é testável em laboratório; a validação fica por conta das evidências e das fontes.")
    _turn(board, "forja", " ".join(msgs), {"experimentos": [e.get("id") for e in board["experiments"]]})


def score(h):
    ws = [(e.get("reliability") or 0, e.get("weight", 1.0)) for e in h["evidence"]]
    ev = 1 - math.exp(-sum(r * w for r, w in ws))
    rel = sum(r * w for r, w in ws) / sum(w for _, w in ws) if ws else 0.0
    coh = max(0.0, 1 - 0.5 * h["contradictions"])
    val = {True: 1.0, False: 0.0, None: 0.5}[h["validation"]]
    assoc = h["scores"].get("associacao", 0.0)
    relev = h["scores"].get("relevancia", 1.0)
    h["scores"].update(evidencia=round(ev, 3), confiabilidade=round(rel, 3), relevancia=round(relev, 3),
                       coerencia=round(coh, 3), validacao=val, associacao=round(assoc, 3))
    h["total"] = round(sum(WEIGHTS[k] * h["scores"][k] for k in WEIGHTS), 4)
    return h["total"]


def compare(board):
    """Tabela de comparação multicritério (ordenada pela pontuação total)."""
    for h in board["hypotheses"]:
        score(h)
    ranked = sorted(board["hypotheses"], key=lambda h: h["total"], reverse=True)
    return [{"id": h["id"], "statement": h["statement"], "about": h["about"], **h["scores"], "total": h["total"]} for h in ranked]


def tpink(board):
    """Eco/TPink: compara, conclui e justifica."""
    a = board["analysis"]
    table = compare(board)
    board["comparison"] = table
    hyps = {h["id"]: h for h in board["hypotheses"]}
    if not table or all(hyps[r["id"]]["evidence"] == [] and hyps[r["id"]]["validation"] is None for r in table):
        subject = a["subject"] or "isso"
        board["conclusion"] = (f"Não tenho conhecimento suficiente para concluir sobre {subject}. "
                               f"Próximos passos: 'estude sobre {subject}' ou 'aprenda que ...'.")
        board["confidence"] = 0.0
        board["best"] = None
    else:
        best = hyps[table[0]["id"]]
        second = table[1]["total"] if len(table) > 1 else 0.0
        margin = (best["total"] - second) / best["total"] if best["total"] else 0
        conf = best["total"] * (0.6 + 0.4 * margin) if len(table) > 1 else best["total"]
        if best["validation"] is False:
            conf = min(conf, 0.3)
        board["best"] = best["id"]
        board["confidence"] = round(conf, 3)
        if a["type"] == "verificacao":
            verdict = {"verdadeira": "verdadeira", "falsa": "falsa"}[best["kind"]] if best["evidence"] else "indeterminada"
            if verdict != "indeterminada" and margin < 0.15:
                verdict = "indeterminada (evidências equilibradas)"
            board["conclusion"] = f"Veredito: a afirmação é {verdict}."
        elif a["type"] == "comparacao":
            parts = [f"{r['statement']}" for r in table]
            board["conclusion"] = "Comparação: " + " | ".join(parts)
        elif a["type"] == "decisao":
            goal = f" para {a['goal']}" if a["goal"] else ""
            if len(table) > 1 and margin < 0.05:
                other = hyps[table[1]["id"]]["about"]
                board["conclusion"] = (f"Empate técnico{goal}: {best['about']} ({best['total']:.2f}) e {other} ({second:.2f}). "
                                       "As evidências não bastam para escolher; ensine critérios ou estude as duas opções.")
            else:
                board["conclusion"] = f"Recomendação: {best['about']}{goal} (pontuação {best['total']:.2f} vs {second:.2f})."
        elif a["type"] == "codigo":
            board["conclusion"] = best["statement"] if best["validation"] else f"Sem implementação validada: {best['statement']}"
        else:
            extra = [hyps[r["id"]]["statement"] for r in table[1:2]
                     if r["total"] >= 0.8 * best["total"] and hyps[r["id"]]["evidence"] and not hyps[r["id"]]["contradictions"]]
            board["conclusion"] = " ".join([best["statement"]] + extra)
    just = []
    if board.get("best"):
        b = hyps[board["best"]]
        ordered = sorted(b["evidence"], key=lambda e: (bool(e.get("indirect")), -(e.get("reliability") or 0)))
        just = [f"{e['text']} [origem: {e['origin']}, confiabilidade {e.get('reliability', 0):.2f}"
                + (", indireta" if e.get("indirect") else "") + "]" for e in ordered[:4]]
        if b["objections"]:
            just.append("Ressalvas: " + "; ".join(dict.fromkeys(b["objections"])))
    board["justification"] = just
    _done(board, "concluir", f"confiança {board['confidence']:.2f}")
    for s in board["steps"]:
        if s["kind"] == "subtarefa" and s["status"] == "pendente":
            s["status"], s["result"] = "concluida", "considerada na análise conjunta"
    _turn(board, "eco", f"{board['conclusion']} Confiança: {board['confidence']:.0%}.",
          {"melhor": board.get("best"), "criterios": WEIGHTS})


def conclude(board):
    """Validação: TGray revisa o que falhou nos testes; TPink compara e conclui."""
    failed = [h for h in board["hypotheses"] if h["validation"] is False]
    for h in failed:
        if "falhou no teste prático" not in h["objections"]:
            h["objections"].append("falhou no teste prático")
    if failed:
        _turn(board, "duvida", "Revisão pós-experimento: " + "; ".join(
            f"hipótese {h['id']} ({text.clip(h['about'], 40)}) falhou no teste" for h in failed) + ".")
    tpink(board)
    return board


def persist(board):
    a = board["analysis"]
    sid = db.run(
        "INSERT INTO reasoning_sessions(problem,kind,analysis,steps,hypotheses,turns,conclusion,confidence,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
        (board["problem"], a["type"], _dump(a), _dump(board["steps"]), _dump(board["hypotheses"]),
         _dump(board["turns"]), board["conclusion"], board["confidence"], db.stamp()),
    ).lastrowid
    board["session_id"] = sid
    return sid


def _dump(v):
    return json.dumps(v, ensure_ascii=False, default=str)


def reason(problem, recalled=None, run_lab=True):
    """Raciocínio completo (sem a fase de aprendizado, que é do ciclo cognitivo)."""
    with oplog.timed("raciocinio", "raciocinar") as op:
        if recalled is None:
            recalled = memory.recall(problem)
        board = prepare(problem, recalled)
        deliberate(board)
        tgreen(board, run_lab=run_lab)
        conclude(board)
        persist(board)
        op.summary = f"[{board['analysis']['type']}] {text.clip(problem, 60)} → confiança {board['confidence']:.2f}"
        op.ref_id = board["session_id"]
    return board


def sessions(limit=20):
    out = db.rows("SELECT id, problem, kind, conclusion, confidence, created_at FROM reasoning_sessions ORDER BY id DESC LIMIT ?", (limit,))
    return out


def session(sid):
    r = db.row("SELECT * FROM reasoning_sessions WHERE id=?", (sid,))
    if not r:
        return None
    for k in ("analysis", "steps", "hypotheses", "turns"):
        r[k] = json.loads(r[k]) if r.get(k) else None
    return r


def render(board, with_turns=True):
    a = board["analysis"]
    lines = [f"🧠 Problema ({a['type']}): {text.clip(board['problem'], 120)}"]
    lines.append("Etapas: " + " → ".join(f"{s['id']}. {s['description']}" + (" ✓" if s["status"] == "concluida" else "") for s in board["steps"][:8]))
    if with_turns:
        for t in board["turns"]:
            lines.append(f"{t['codename']} · {t['nome']} ({t['papel']}): {t['text']}")
    if board.get("comparison") and len(board["comparison"]) > 1:
        lines.append("Comparação (total | evidência · confiab. · relevância · coerência · validação · associação):")
        for r in board["comparison"][:4]:
            lines.append(f"  {r['total']:.2f} | {r['evidencia']:.2f} · {r['confiabilidade']:.2f} · {r['relevancia']:.2f} · "
                         f"{r['coerencia']:.2f} · {r['validacao']:.2f} · {r['associacao']:.2f} — {text.clip(r['statement'], 90)}")
    lines.append(f"Conclusão: {board['conclusion']}")
    lines.append(f"Confiança: {board['confidence']:.0%}")
    if board.get("justification"):
        lines.append("Fundamentos:\n" + "\n".join("  • " + j for j in board["justification"]))
    code = next((h.get("code") for h in board["hypotheses"] if h.get("code")), None)
    if code:
        lines.append("Código:\n" + code.rstrip())
    return "\n".join(lines)
