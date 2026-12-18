"""Conselho de Agentes (sem LLM).

Os cinco agentes discutem um problema sobre o quadro-negro do Motor de Raciocínio,
com conversa visível (quem perguntou o quê a quem, com que evidência), e chegam a
uma decisão fundamentada:

* **Objetivos por situação**: cada agente recebe um objetivo que depende do tipo de
  problema e do que foi encontrado (pouca evidência, contradição, empate, nada na memória).
* **Personalidade → estratégia**: traços numéricos mudam os pesos dos critérios, o
  limite de evidência aceito, quando o agente se abstém, quais perguntas faz e a quem.
* **Debate com evidências**: posições, perguntas e respostas citam referências reais
  (`edge:`, `exp:`, `lab:`) com origem e confiabilidade; as respostas alteram os votos.
* **Memória individual**: cada agente guarda suas posições, perguntas e lições e as
  usa nas próximas discussões; acertos e erros (feedback do usuário) ajustam a confiança nele.
* **Qualidade**: a resposta é avaliada por sete critérios e recebe nota e lacunas.
* **Segunda análise**: se a qualidade é baixa, o agente mais afetado pede uma nova
  análise (recuperação ampliada, sem repetir perguntas já feitas).
* **Anti-repetição**: perguntas únicas, texto repetido bloqueado, parada por estabilidade
  e reaproveitamento de decisões recentes quando a memória não mudou.
* **Histórico**: toda decisão fica gravada com justificativa, votos, dissenso e conversa.

Nada é sorteado: tudo vem dos dados do banco.
"""

import json
import math
import re
import time

from . import agents, brain, cognition, db, memory, oplog, reasoning, text

AGENT_ORDER = ("nexo", "duvida", "faisca", "forja", "eco")
MAX_ROUNDS = 3
SECOND_ROUNDS = 2
SECOND_THRESHOLD = 0.55
REPEAT_WINDOW_MIN = 30
SIM_LIMIT = 0.75
WEIGHT_KEYS = ("evidencia", "confiabilidade", "relevancia", "coerencia", "validacao", "associacao")
QUALITY_WEIGHTS = {"evidencia": 0.20, "confiabilidade": 0.15, "consenso": 0.20, "coerencia": 0.10,
                   "respondida": 0.15, "validacao": 0.10, "margem": 0.10}

# Traços (0–1) e estratégia de cada agente. Os pesos substituem os do motor de raciocínio
# na hora de votar; `min_evid` é a evidência direta mínima que o agente aceita; `abster`
# é a pontuação abaixo da qual ele prefere não votar; `perguntas` é a ordem de preferência.
PERSONALITY = {
    "nexo": {
        "tracos": {"rigor": 0.9, "cautela": 0.5, "curiosidade": 0.4, "pragmatismo": 0.5, "sintese": 0.4},
        "pesos": dict(evidencia=0.35, confiabilidade=0.25, relevancia=0.15, coerencia=0.10, validacao=0.05, associacao=0.10),
        "min_evid": 2, "abster": 0.25, "orcamento": 2,
        "perguntas": ("alternativa", "memoria", "desempate"),
        "estrategia": "Só sustenta o que tem ao menos 2 evidências diretas; pesa volume e confiabilidade das fontes.",
    },
    "duvida": {
        "tracos": {"rigor": 0.7, "cautela": 0.95, "curiosidade": 0.3, "pragmatismo": 0.3, "sintese": 0.3},
        "pesos": dict(evidencia=0.20, confiabilidade=0.30, relevancia=0.10, coerencia=0.30, validacao=0.10, associacao=0.0),
        "min_evid": 2, "abster": 0.40, "orcamento": 3,
        "perguntas": ("fonte", "contradicao", "memoria"),
        "estrategia": "Desconta cada ressalva aberta, abstém-se com base fraca e exige saber a fonte antes de aceitar.",
    },
    "faisca": {
        "tracos": {"rigor": 0.3, "cautela": 0.3, "curiosidade": 0.95, "pragmatismo": 0.5, "sintese": 0.4},
        "pesos": dict(evidencia=0.15, confiabilidade=0.10, relevancia=0.20, coerencia=0.10, validacao=0.10, associacao=0.35),
        "min_evid": 1, "abster": 0.15, "orcamento": 2,
        "perguntas": ("testavel", "memoria"),
        "estrategia": "Aceita evidência mais fraca se houver boas conexões no grafo; procura alternativas e relações novas.",
    },
    "forja": {
        "tracos": {"rigor": 0.5, "cautela": 0.4, "curiosidade": 0.4, "pragmatismo": 0.95, "sintese": 0.3},
        "pesos": dict(evidencia=0.20, confiabilidade=0.15, relevancia=0.20, coerencia=0.10, validacao=0.30, associacao=0.05),
        "min_evid": 1, "abster": 0.20, "orcamento": 2,
        "perguntas": ("aplicar", "alternativa"),
        "estrategia": "Prefere o que pode ser testado ou aplicado agora; hipótese reprovada em teste perde força rápido.",
    },
    "eco": {
        "tracos": {"rigor": 0.5, "cautela": 0.5, "curiosidade": 0.4, "pragmatismo": 0.5, "sintese": 0.95},
        "pesos": dict(reasoning.WEIGHTS),
        "min_evid": 1, "abster": 0.20, "orcamento": 2,
        "perguntas": ("desempate", "ressalva", "testavel"),
        "estrategia": "Equilibra todos os critérios, desempata com critério explícito e só fecha com consenso razoável.",
    },
}

VOZ = {
    "nexo": {"objetivo": "Meu objetivo:", "pergunta": "Pergunta de dados:", "resposta": "Pelos dados:",
             "ok": "Registrado.", "gap": "Registrado como lacuna.", "revisao": "Reviso com base nos dados:", "pedido": "Peço mais dados:"},
    "duvida": {"objetivo": "Meu objetivo:", "pergunta": "Calma, preciso entender:", "resposta": "Sendo honesta:",
               "ok": "Fecho essa ressalva.", "gap": "Continuo desconfiada: fica como ressalva.", "revisao": "Mudo de posição porque", "pedido": "Não fecho assim; peço outra olhada:"},
    "faisca": {"objetivo": "Meu objetivo:", "pergunta": "Bora explorar:", "resposta": "Olha só:",
               "ok": "Show, isso abre caminho.", "gap": "Ok, então é um ponto a explorar.", "revisao": "Mudei de ideia porque", "pedido": "Tem mais por aí, vamos olhar de novo:"},
    "forja": {"objetivo": "Meu objetivo:", "pergunta": "Pé no chão:", "resposta": "Na prática:",
              "ok": "Beleza, dá pra aplicar.", "gap": "Sem isso não dá pra aplicar com segurança.", "revisao": "Ajusto o voto porque", "pedido": "Falta validação; peço nova análise:"},
    "eco": {"objetivo": "Meu objetivo:", "pergunta": "Pra fechar:", "resposta": "Resumo da resposta:",
            "ok": "Anotado, isso reforça a síntese.", "gap": "Anotado, entra como pendência.", "revisao": "Reavalio porque", "pedido": "Qualidade baixa; peço segunda análise:"},
}

LABEL = {"fonte": "a fonte", "contradicao": "a contradição", "alternativa": "alternativas", "testavel": "testabilidade",
         "aplicar": "aplicação", "ressalva": "as ressalvas", "desempate": "o desempate", "memoria": "a experiência passada"}

GOALS = {
    "decisao": {
        "nexo": "levantar evidências comparáveis para cada opção",
        "duvida": "garantir que a recomendação não repouse em fonte única nem em contradição",
        "faisca": "ligar cada opção ao objetivo do problema e achar alternativas",
        "forja": "achar um teste ou protótipo mínimo que decida na prática",
        "eco": "chegar a uma recomendação com consenso e justificá-la",
    },
    "comparacao": {
        "nexo": "reunir o que é exclusivo de cada lado, com fonte",
        "duvida": "separar diferença real de coincidência ou fonte fraca",
        "faisca": "mostrar conexões que diferenciam os lados",
        "forja": "dizer em que cenário prático a diferença importa",
        "eco": "entregar uma comparação clara e fundamentada",
    },
    "verificacao": {
        "nexo": "achar evidências a favor e contra a afirmação",
        "duvida": "procurar contradição ou fonte única antes de aceitar a afirmação",
        "faisca": "considerar leituras alternativas da afirmação",
        "forja": "indicar como a afirmação poderia ser testada",
        "eco": "emitir um veredito com grau de confiança",
    },
    "codigo": {
        "nexo": "extrair a especificação e achar código já validado",
        "duvida": "verificar falhas, erros e correções aplicadas",
        "faisca": "propor implementações candidatas",
        "forja": "validar a implementação no laboratório isolado",
        "eco": "escolher a implementação validada e registrar o aprendizado",
    },
    "geral": {
        "nexo": "recuperar o que a memória sabe, com origem e confiabilidade",
        "duvida": "checar contradições, fonte única e baixa confiabilidade",
        "faisca": "expandir por associações e trazer ao menos uma alternativa",
        "forja": "dizer se há como testar ou aplicar isso",
        "eco": "sintetizar uma resposta fundamentada",
    },
}
SITUATION_GOALS = {
    "sem_conhecimento": {
        "nexo": "descobrir exatamente o que falta saber",
        "faisca": "sugerir por onde começar a estudar",
        "eco": "dizer com honestidade o que não dá para concluir",
    },
    "contradicao": {"duvida": "isolar a contradição e dizer qual lado é mais confiável"},
    "poucas_evidencias": {"nexo": "ampliar a base de evidências, pedindo nova análise se preciso"},
    "empate": {"eco": "desempatar com um critério explícito", "faisca": "achar o critério que separa as opções"},
}

GAP_OWNER = {"evidencia": "nexo", "confiabilidade": "duvida", "coerencia": "duvida", "respondida": "duvida",
             "consenso": "eco", "validacao": "forja", "margem": "faisca"}
GAP_TEXT = {
    "evidencia": "há pouca evidência para sustentar a conclusão",
    "confiabilidade": "as fontes que temos são pouco confiáveis",
    "coerencia": "há contradições abertas na base",
    "respondida": "perguntas importantes ficaram sem resposta completa",
    "consenso": "não houve consenso entre nós",
    "validacao": "nada foi validado na prática",
    "margem": "a opção líder quase empata com a outra",
}


# ---------------------------------------------------------------- memória individual

def _clean(problem):
    return re.sub(r"\s+", " ", (problem or "").strip())


def _sig(problem):
    return " ".join(sorted(set(text.keywords(problem)))) or text.norm(problem)


def remember(agent, kind, topic, content, stance=None, decision_id=None, outcome=None):
    return db.run(
        "INSERT INTO agent_memory(agent,topic,kind,content,stance,outcome,decision_id,created_at) VALUES(?,?,?,?,?,?,?,?)",
        (agent, text.clip(topic, 200), kind, text.clip(content, 500), stance, outcome, decision_id, db.stamp()),
    ).lastrowid


def stats(agent):
    r = db.row("SELECT * FROM agent_stats WHERE agent=?", (agent,)) or {}
    return {"debates": r.get("debates", 0), "hits": r.get("hits", 0), "misses": r.get("misses", 0), "questions": r.get("questions", 0)}


def _bump(agent, **inc):
    db.run("INSERT OR IGNORE INTO agent_stats(agent) VALUES(?)", (agent,))
    for k, v in inc.items():
        if k in ("debates", "hits", "misses", "questions"):
            db.run(f"UPDATE agent_stats SET {k}=MAX(0,{k}+?), updated_at=? WHERE agent=?", (v, db.stamp(), agent))


def trust(agent):
    s = stats(agent)
    return round((s["hits"] + 1) / (s["hits"] + s["misses"] + 2), 3)


def recall_agent(agent, problem, limit=2):
    """Posições anteriores do agente sobre problemas parecidos (Jaccard de palavras-chave ≥ 0,34)."""
    mine = set(text.keywords(problem))
    found = []
    for r in db.rows("SELECT * FROM agent_memory WHERE agent=? AND kind='posicao' ORDER BY id DESC LIMIT 200", (agent,)):
        other = set(text.keywords(r["topic"]))
        if mine and other and len(mine & other) / len(mine | other) >= 0.34:
            found.append(r)
        if len(found) >= limit:
            break
    return found


def second_bias(agent):
    """Lições recentes: quem viu a segunda análise ajudar pede mais cedo; quem viu inútil, mais tarde."""
    rows = db.rows("SELECT outcome FROM agent_memory WHERE agent=? AND kind='licao' ORDER BY id DESC LIMIT 5", (agent,))
    good = sum(1 for r in rows if r["outcome"] == "acerto")
    bad = sum(1 for r in rows if r["outcome"] == "erro")
    return max(-0.06, min(0.06, 0.02 * (good - bad)))


def profile(agent):
    base = agents.AGENT_AVATARS[agent]
    p = PERSONALITY[agent]
    mem = db.rows("SELECT id,kind,topic,content,stance,outcome,decision_id,created_at FROM agent_memory WHERE agent=? ORDER BY id DESC LIMIT 12", (agent,))
    return {"id": agent, "nome": base["name"], "codename": base["codename"], "funcao": base["funcao"], "cor": base["color"],
            "avatar": base["image"], "tracos": p["tracos"], "estrategia": p["estrategia"],
            "preferencias": list(p["perguntas"]), "min_evidencia": p["min_evid"], "abstem_abaixo_de": p["abster"],
            "estatisticas": stats(agent), "confianca": trust(agent), "memoria": mem}


def profiles():
    return [profile(a) for a in AGENT_ORDER]


def _okey(o):
    o = text.norm(o)
    if "contradi" in o:
        return "contradicao"
    if "fonte unica" in o:
        return "fonte"
    if "baixa confiabilidade" in o:
        return "baixa"
    if "nenhuma evidencia" in o:
        return "sem_evidencia"
    if "falhou" in o:
        return "teste"
    return o[:20]


BLOCKING = {"contradicao", "sem_evidencia", "teste"}


def _ev(e):
    return {"ref": e.get("ref"), "text": text.clip(e.get("text") or "", 110), "origin": e.get("origin"),
            "reliability": round(e.get("reliability") or 0, 2)}


def _direct(h):
    return [e for e in h["evidence"] if not e.get("indirect")]


RIVAL_TYPES = ("decisao", "verificacao")   # hipóteses que competem entre si; nas demais elas se complementam


def _label(h):
    """Nome curto da hipótese para votos e conversa."""
    k = h["kind"]
    if k == "opcao":
        return text.clip(h["about"], 40)
    if k in ("verdadeira", "falsa"):
        return "afirmação " + k
    if k == "codigo":
        return "implementação validada" if h.get("validation") else "implementação candidata"
    return text.clip(h["statement"], 60)


# ---------------------------------------------------------------- uma rodada de análise

class Run:
    """Estado de uma análise: quadro-negro, votos, perguntas feitas e conversa (turns)."""

    def __init__(self, problem, board, turns, asked=None, phase="primeira"):
        self.problem, self.board, self.turns, self.phase = problem, board, turns, phase
        self.asked = asked if asked is not None else set()      # (tipo, alvo) já perguntados
        self.qa = []                                            # perguntas e respostas desta análise
        self.answered = {h["id"]: set() for h in board["hypotheses"]}
        self.adj = {a: {} for a in AGENT_ORDER}                 # ajustes de voto por memória/respostas
        self.budget = {a: PERSONALITY[a]["orcamento"] for a in AGENT_ORDER}
        self.reason = {}
        self.votes = {}
        self.blocked = 0
        self.rnd = 0
        self.stop_reason = ""
        self.cids = next((t["data"].get("contradicoes", []) for t in board["turns"]
                          if t["agent"] == "duvida" and t.get("data")), [])
        self.memories = {a: recall_agent(a, problem) for a in AGENT_ORDER}
        self.text_seen = []

    # ----- conversa

    def say(self, agent, kind, msg, to=None, reply_to=None, evidence=None, guard=False):
        if guard:
            words = set(text.keywords(msg))
            for old in self.text_seen:
                if words and old and len(words & old) / len(words | old) >= SIM_LIMIT:
                    self.blocked += 1
                    return None
            self.text_seen.append(words)
        p = agents.AGENT_AVATARS[agent]
        t = {"n": len(self.turns), "agent": agent, "codename": p["codename"], "nome": p["name"], "avatar": p["image"],
             "kind": kind, "to": to, "to_nome": agents.AGENT_AVATARS[to]["name"] if to else None,
             "reply_to": reply_to, "text": msg, "evidence": evidence or [], "round": self.rnd, "phase": self.phase}
        self.turns.append(t)
        return t["n"]

    # ----- hipóteses

    @property
    def rival(self):
        return self.board["analysis"]["type"] in RIVAL_TYPES

    @property
    def hyps(self):
        return self.board["hypotheses"]

    def ranked(self):
        return sorted(self.hyps, key=lambda h: h["total"], reverse=True)

    def open_objections(self, h):
        return [o for o in h["objections"] if _okey(o) not in self.answered.get(h["id"], set())]

    def resolve(self, h, key):
        self.answered.setdefault(h["id"], set()).add(key)

    def contradictions(self):
        if not self.cids:
            return []
        return [c for c in memory.list_contradictions("aberta", limit=200) if c["id"] in self.cids]

    # ----- votos

    def personal_score(self, agent, h):
        p, t, sc = PERSONALITY[agent], PERSONALITY[agent]["tracos"], h["scores"]
        s = sum(p["pesos"][k] * sc.get(k, 0.0) for k in WEIGHT_KEYS)
        s -= 0.10 * t["cautela"] * len(self.open_objections(h))
        s -= 0.12 * (t["rigor"] + t["cautela"]) * max(0, p["min_evid"] - len(_direct(h)))
        s += 0.10 * t["curiosidade"] * min(1.0, len(h["associations"]) / 3)
        s += 0.10 * t["pragmatismo"] * {True: 1.0, False: -0.5, None: 0.0}[h["validation"]]
        s += self.adj[agent].get(h["id"], 0.0)
        return round(s, 4)

    def why(self, agent, h):
        d = _direct(h)
        rel = sum(e.get("reliability") or 0 for e in d) / len(d) if d else 0
        if agent == "nexo":
            return f"{len(d)} evidência(s) direta(s), confiabilidade média {rel:.2f}"
        if agent == "duvida":
            n = len(self.open_objections(h))
            return f"{n} ressalva(s) em aberto, coerência {h['scores'].get('coerencia', 0):.2f}"
        if agent == "faisca":
            return f"{len(h['associations'])} conexão(ões) no grafo"
        if agent == "forja":
            return {True: "passou no teste prático", False: "falhou no teste prático", None: "ainda sem validação prática"}[h["validation"]]
        return f"pontuação geral {h['total']:.2f}"

    def recompute(self):
        for h in self.hyps:
            reasoning.score(h)
        votes = {}
        for a in AGENT_ORDER:
            if not self.hyps:
                votes[a] = {"hyp": None, "score": 0.0, "texto": "", "motivo": "nada na memória para votar"}
                continue
            best = max(self.hyps, key=lambda h: self.personal_score(a, h))
            sc = self.personal_score(a, best)
            if sc < PERSONALITY[a]["abster"]:
                votes[a] = {"hyp": None, "score": sc, "texto": "", "motivo": "base insuficiente para o meu critério (" + self.why(a, best) + ")"}
            else:
                votes[a] = {"hyp": best["id"], "score": sc, "texto": _label(best),
                            "motivo": self.why(a, best)}
        self.votes = votes
        return votes

    def tally(self):
        w = {a: 0.5 + trust(a) for a in AGENT_ORDER}
        total = sum(w.values())
        by = {}
        for a, v in self.votes.items():
            if v["hyp"] is not None:
                by[v["hyp"]] = by.get(v["hyp"], 0.0) + w[a] * max(v["score"], 0.01)
        if not by:
            return None, 0.0
        hid = max(by, key=lambda k: (by[k], next(h["total"] for h in self.hyps if h["id"] == k)))
        backing = sum(w[a] for a, v in self.votes.items() if v["hyp"] == hid)
        if not self.rival:
            backing = sum(w[a] for a, v in self.votes.items() if v["hyp"] is not None)
        return next(h for h in self.hyps if h["id"] == hid), round(backing / total, 3)

    # ----- memória individual no início

    def apply_memories(self):
        for a in AGENT_ORDER:
            for m in self.memories[a][:1]:
                h = next((x for x in self.hyps if m["stance"] and text.norm(_label(x)) == text.norm(m["stance"])), None)
                result = {"acerto": "deu certo", "erro": "deu errado"}.get(m["outcome"], "ainda sem retorno")
                note = f"Lembro da decisão #{m['decision_id']} (“{text.clip(m['topic'], 60)}”): votei em “{m['stance'] or 'abstenção'}” e {result}."
                if h and m["outcome"] == "erro":
                    self.adj[a][h["id"]] = self.adj[a].get(h["id"], 0) - 0.12
                    note += f" Por isso desconto “{_label(h)}”."
                elif h and m["outcome"] == "acerto":
                    self.adj[a][h["id"]] = self.adj[a].get(h["id"], 0) + 0.08
                    note += f" Isso reforça “{_label(h)}”."
                self.say(a, "memoria", note)

    # ----- perguntas

    def pick(self, agent):
        """Primeira pergunta aplicável, ainda não feita, segundo a preferência do agente."""
        if self.budget[agent] <= 0:
            return None
        for kind in PERSONALITY[agent]["perguntas"]:
            item = QUESTIONS[kind](self, agent)
            if not item:
                continue
            key = (kind, item["target"])
            if key in self.asked:
                continue
            item["kind"], item["key"] = kind, key
            return item
        return None


def _best_ev(h):
    d = _direct(h)
    return max(d, key=lambda e: e.get("reliability") or 0) if d else None


def q_fonte(r, asker):
    h = (r.ranked() or [None])[0]
    if not h or not _direct(h):
        return None
    ev, top = _direct(h), _best_ev(h)
    origins = sorted({e["origin"] for e in ev})
    avg = sum(e.get("reliability") or 0 for e in ev) / len(ev)
    q = f"De onde vem “{text.clip(top['text'], 90)}”? Há mais de uma fonte por trás de “{text.clip(h['about'], 40)}”?"
    if len(origins) >= 2:
        a, ok = f"{len(ev)} evidência(s) de {len(origins)} origens ({', '.join(origins)}), confiabilidade média {avg:.2f}. Não é fonte única.", True
        r.resolve(h, "fonte")
    else:
        a, ok = f"Só uma origem: {origins[0]} ({len(ev)} evidência(s), confiabilidade média {avg:.2f}). A base é estreita.", False
    return {"target": "nexo", "q": q, "a": a, "ev": [_ev(top)], "ok": ok, "hid": h["id"]}


def q_contradicao(r, asker):
    cs = r.contradictions()
    if not cs:
        return None
    h = (r.ranked() or [None])[0]
    refs = {e["ref"] for e in h["evidence"]} if h else set()
    c = next((c for c in cs if c["a_ref"] in refs or c["b_ref"] in refs), cs[0])
    ra, rb = memory._ref_reliability(c["a_ref"]), memory._ref_reliability(c["b_ref"])
    stronger = "a" if ra > rb + 0.05 else "b" if rb > ra + 0.05 else None
    mine = "a" if c["a_ref"] in refs else "b" if c["b_ref"] in refs else None
    q = f"Há conflito na memória: “{text.clip(c['a_text'], 70)}” × “{text.clip(c['b_text'], 70)}”. Qual lado tem mais base?"
    if stronger:
        a = f"O lado {'A' if stronger == 'a' else 'B'} pesa mais (confiabilidade {max(ra, rb):.2f} contra {min(ra, rb):.2f})."
    else:
        a = f"Os dois lados pesam o mesmo (≈{ra:.2f}); não dá para desempatar só pelos dados."
    ok = stronger is not None and (mine in (None, stronger))
    if ok and h:
        r.resolve(h, "contradicao")
    ev = [{"ref": c["a_ref"], "text": text.clip(c["a_text"], 110), "origin": "memoria", "reliability": round(ra, 2)},
          {"ref": c["b_ref"], "text": text.clip(c["b_text"], 110), "origin": "memoria", "reliability": round(rb, 2)}]
    return {"target": "nexo", "q": q, "a": a, "ev": ev, "ok": ok, "hid": h["id"] if h else None}


def q_alternativa(r, asker):
    hs = r.ranked()
    if not hs:
        return None
    h, rival = hs[0], (hs[1] if len(hs) > 1 and r.rival else None)
    q = f"Existe alguma ligação ou alternativa no grafo que mude a leitura sobre “{text.clip(h['about'], 40)}”?"
    parts = []
    if h["associations"]:
        parts.append(f"“{h['about']}” se liga a " + ", ".join(a["concept"] for a in h["associations"][:3]))
    if rival and rival["associations"]:
        parts.append(f"“{rival['about']}” se liga a " + ", ".join(a["concept"] for a in rival["associations"][:3]))
    if rival and rival["scores"].get("associacao", 0) > h["scores"].get("associacao", 0) + 0.1:
        r.adj["faisca"][rival["id"]] = r.adj["faisca"].get(rival["id"], 0) + 0.08
        parts.append(f"a associação favorece “{rival['about']}”")
    a = "; ".join(parts) + "." if parts else "Não achei conexões relevantes no grafo; sigo sem alternativa melhor."
    return {"target": "faisca", "q": q, "a": a, "ev": [], "ok": bool(parts), "hid": h["id"]}


PROPOSTA = {"decisao": "montar um protótipo mínimo com cada opção e medir o resultado",
            "verificacao": "buscar uma segunda fonte independente",
            "comparacao": "pontuar cada lado em um caso real",
            "codigo": "rodar no laboratório com mais casos de teste"}


def q_testavel(r, asker):
    h = (r.ranked() or [None])[0]
    if not h:
        return None
    t = r.board["analysis"]["type"]
    exps = [x for x in memory.experiences(h["about"], limit=20) if x["kind"] == "experimento"]
    q = f"Dá para testar “{text.clip(h['statement'], 70)}” na prática?"
    ev = []
    if h["validation"] is True:
        e = next((x for x in r.board["experiments"] if x.get("id")), None)
        a, ok = (f"Sim, e passou: experimento #{e['id']} ({e.get('passed')}/{e.get('total')} testes)." if e else "Sim, e passou na validação."), True
        if e:
            ev = [{"ref": f"lab:{e['id']}", "text": f"Experimento #{e['id']}", "origin": "laboratorio", "reliability": 0.95}]
    elif h["validation"] is False:
        a, ok = "Testei e falhou; isso pesa contra a hipótese.", False
    elif exps:
        good = sum(1 for x in exps if x["outcome"] == "sucesso")
        a, ok = f"Há {len(exps)} experimento(s) anterior(es) na memória, {good} bem-sucedido(s).", True
    elif t == "codigo":
        a, ok = "Era para rodar no laboratório, mas ainda não há validação.", False
    else:
        a, ok = "Não é testável no laboratório (não é código). Proponho: " + PROPOSTA.get(t, "confirmar com uma fonte de referência") + ".", True
    return {"target": "forja", "q": q, "a": a, "ev": ev, "ok": ok, "hid": h["id"]}


def q_aplicar(r, asker):
    h = (r.ranked() or [None])[0]
    top = _best_ev(h) if h else None
    if not h:
        return None
    q = f"Que fato concreto sustenta aplicar “{text.clip(h['about'], 40)}”?"
    if top:
        a, ev, ok = f"“{text.clip(top['text'], 100)}” (origem {top['origin']}, confiabilidade {top.get('reliability') or 0:.2f}).", [_ev(top)], True
    else:
        a, ev, ok = "Nenhum fato direto; só inferência.", [], False
    return {"target": "nexo", "q": q, "a": a, "ev": ev, "ok": ok, "hid": h["id"]}


def q_ressalva(r, asker):
    h = (r.ranked() or [None])[0]
    if not h:
        return None
    q = "Das suas ressalvas, qual é bloqueante para a decisão?"
    open_ = r.open_objections(h)
    if not open_:
        return {"target": "duvida", "q": q, "a": "Nenhuma ressalva em aberto sobre a líder.", "ev": [], "ok": True, "hid": h["id"]}
    marked = [f"{o} [{'bloqueante' if _okey(o) in BLOCKING else 'não bloqueante'}]" for o in open_]
    ok = not any(_okey(o) in BLOCKING for o in open_)
    return {"target": "duvida", "q": q, "a": "; ".join(marked) + ".", "ev": [], "ok": ok, "hid": h["id"]}


def q_desempate(r, asker):
    hs = r.ranked()
    if not r.rival or len(hs) < 2 or hs[0]["total"] - hs[1]["total"] >= 0.15:
        return None
    a_, b_ = hs[0], hs[1]
    na, nb = len(_direct(a_)), len(_direct(b_))
    ra = sum(e.get("reliability") or 0 for e in _direct(a_)) / na if na else 0
    rb = sum(e.get("reliability") or 0 for e in _direct(b_)) / nb if nb else 0
    q = f"“{text.clip(a_['about'], 30)}” e “{text.clip(b_['about'], 30)}” ficaram a {hs[0]['total'] - hs[1]['total']:.2f} de distância. Que critério desempata?"
    winner = a_ if (na - nb, ra - rb) > (0, 0) else b_ if (nb - na, rb - ra) > (0, 0) else None
    dominant = winner is not None and (abs(na - nb) >= 1 or abs(ra - rb) >= 0.1)
    if dominant:
        r.adj["nexo"][winner["id"]] = r.adj["nexo"].get(winner["id"], 0) + 0.08
        a = f"Pelas evidências: “{winner['about']}” tem {max(na, nb)} contra {min(na, nb)} (confiabilidade {max(ra, rb):.2f} contra {min(ra, rb):.2f})."
    else:
        a = f"Evidências equivalentes ({na} × {nb}, confiabilidade {ra:.2f} × {rb:.2f}); nenhum critério dos dados separa as duas."
    return {"target": "nexo", "q": q, "a": a, "ev": [], "ok": dominant, "hid": hs[0]["id"]}


def q_memoria(r, asker):
    best = None
    for a in AGENT_ORDER:
        if a != asker and r.memories[a]:
            best = (a, r.memories[a][0])
            break
    if not best:
        return None
    target, m = best
    nome = agents.AGENT_AVATARS[target]["name"]
    result = {"acerto": "o resultado foi bom", "erro": "o resultado foi ruim"}.get(m["outcome"], "ainda não tive retorno")
    return {"target": target, "q": f"{nome}, você já viu algo parecido? O que aconteceu?",
            "a": f"Na decisão #{m['decision_id']} (“{text.clip(m['topic'], 60)}”) votei em “{m['stance'] or 'abstenção'}”; {result}.",
            "ev": [], "ok": True, "hid": None}


QUESTIONS = {"fonte": q_fonte, "contradicao": q_contradicao, "alternativa": q_alternativa, "testavel": q_testavel,
             "aplicar": q_aplicar, "ressalva": q_ressalva, "desempate": q_desempate, "memoria": q_memoria}


# ---------------------------------------------------------------- situação, objetivos, qualidade

def situation(r):
    hs, flags = r.hyps, []
    if not hs or all(not h["evidence"] for h in hs):
        flags.append("sem_conhecimento")
    elif max(len(_direct(h)) for h in hs) < 2:
        flags.append("poucas_evidencias")
    if r.cids:
        flags.append("contradicao")
    ranked = r.ranked()
    if r.rival and len(ranked) >= 2 and ranked[0]["total"] - ranked[1]["total"] < 0.15:
        flags.append("empate")
    return flags


def goals_for(r, flags):
    a = r.board["analysis"]
    base = GOALS.get(a["type"]) or GOALS["geral"]
    out = []
    for ag in AGENT_ORDER:
        goal, why = base[ag], a["type"]
        for f in ("sem_conhecimento", "contradicao", "poucas_evidencias", "empate"):
            if f in flags and ag in SITUATION_GOALS[f]:
                goal, why = SITUATION_GOALS[f][ag], f.replace("_", " ")
                break
        if a["type"] == "decisao" and a["goal"] and ag == "faisca" and why == a["type"]:
            goal += f" (“{a['goal']}”)"
        out.append({"agent": ag, "goal": goal, "situation": why})
    return out


def check_goals(r, goals, leader, consenso, decided):
    qa_ok = {(q["kind"]): q["ok"] for q in r.qa}
    for g in goals:
        ag = g["agent"]
        if ag == "nexo":
            met, why = bool(leader) and len(_direct(leader)) >= 2, "evidências diretas: " + str(len(_direct(leader)) if leader else 0)
        elif ag == "duvida":
            op = r.open_objections(leader) if leader else []
            blocking = [o for o in op if _okey(o) in BLOCKING]
            met, why = bool(leader) and not blocking, f"{len(blocking)} ressalva(s) bloqueante(s) em aberto"
        elif ag == "faisca":
            met, why = bool(leader) and (bool(leader["associations"]) or qa_ok.get("alternativa", False)), "conexões/alternativa encontradas" if leader and leader["associations"] else "sem conexões relevantes"
        elif ag == "forja":
            t = r.board["analysis"]["type"]
            met = bool(leader) and (leader["validation"] is True or (t != "codigo" and leader["validation"] is not False))
            why = {True: "validado em teste", False: "reprovado em teste", None: "sem teste, mas não reprovado"}[leader["validation"]] if leader else "sem hipótese"
        else:
            met, why = bool(decided) and consenso >= 0.6, f"consenso {consenso:.0%}"
        g["met"], g["why"] = bool(met), why
    return goals


def evaluate(r, leader, consenso, decided):
    comp = dict.fromkeys(QUALITY_WEIGHTS, 0.0)
    if leader and decided:
        sc = leader["scores"]
        blocking = [o for o in r.open_objections(leader) if _okey(o) in BLOCKING]
        comp["evidencia"] = sc.get("evidencia", 0.0)
        comp["confiabilidade"] = sc.get("confiabilidade", 0.0)
        comp["coerencia"] = max(0.0, sc.get("coerencia", 0.0) - 0.15 * len(blocking))
        comp["consenso"] = consenso
        comp["respondida"] = (sum(1 for q in r.qa if q["ok"]) / len(r.qa)) if r.qa else 1.0
        applicable = r.board["analysis"]["type"] == "codigo"
        comp["validacao"] = {True: 1.0, False: 0.0, None: 0.5 if applicable else 0.7}[leader["validation"]]
        ranked = r.ranked()
        comp["margem"] = 0.8 if (len(ranked) < 2 or not r.rival) else max(0.0, min(1.0, (ranked[0]["total"] - ranked[1]["total"]) / 0.3))
    comp = {k: round(v, 3) for k, v in comp.items()}
    score = round(sum(QUALITY_WEIGHTS[k] * v for k, v in comp.items()), 3)
    label = "alta" if score >= 0.7 else "média" if score >= 0.5 else "baixa"
    gaps = [k for k, v in sorted(comp.items(), key=lambda kv: kv[1]) if v < 0.5]
    return {"score": score, "label": label, "componentes": comp, "lacunas": gaps}


def decision_text(r, leader, consenso):
    a = r.board["analysis"]
    t = a["type"]
    if not leader or (not _direct(leader) and leader["validation"] is not True):
        subject = a["subject"] or "isso"
        return (f"Não tenho conhecimento suficiente para concluir sobre {subject}. "
                f"Próximos passos: 'estude sobre {subject}' ou 'aprenda que ...'."), False
    ranked = r.ranked()
    if t == "verificacao":
        verdict = {"verdadeira": "verdadeira", "falsa": "falsa"}.get(leader["kind"], "indeterminada")
        if consenso < 0.4:
            verdict = "indeterminada (sem consenso entre os agentes)"
        return f"Veredito: a afirmação é {verdict}.", True
    if t == "comparacao":
        return "Comparação: " + " | ".join(h["statement"] for h in ranked), True
    if t == "decisao":
        goal = f" para {a['goal']}" if a["goal"] else ""
        if len(ranked) > 1 and ranked[0]["total"] - ranked[1]["total"] < 0.05 and consenso < 0.6:
            return (f"Empate técnico{goal}: {ranked[0]['about']} e {ranked[1]['about']}. "
                    "As evidências não bastam para escolher; ensine critérios ou estude as duas opções."), True
        if consenso < 0.4:
            return f"Sem consenso{goal}: a opção mais bem pontuada é {leader['about']}, com apoio de {consenso:.0%}.", True
        return f"Recomendação: {leader['about']}{goal} (apoio de {consenso:.0%} do conselho).", True
    if t == "codigo":
        return (leader["statement"] if leader["validation"] else f"Sem implementação validada: {leader['statement']}"), True
    extra = [h["statement"] for h in ranked[1:2] if h["total"] >= 0.8 * leader["total"] and h["evidence"] and not h["contradictions"]
             and not str(h.get("source_ref", "")).startswith("exp:")]
    return " ".join([leader["statement"]] + extra), True


# ---------------------------------------------------------------- o debate

def _board(problem, wide, run_lab, turns, phase):
    if wide:
        base = memory.recall(problem, k=16)
        extra = " ".join(base.get("expansion", [])[:3])
        recalled = memory.recall((problem + " " + extra).strip(), k=16) if extra else base
    else:
        recalled = memory.recall(problem)
    if reasoning.analyze(problem)["type"] in ("definicao", "causal", "procedimento"):
        # conclusões de debates anteriores não são definições nem explicações
        recalled["items"] = [i for i in recalled["items"] if not (i["type"] == "experiencia" and i.get("kind") == "conclusao")]
    board = reasoning.prepare(problem, recalled)
    reasoning.deliberate(board)
    return board


def _report(r, agent):
    """Relato inicial de cada agente (texto do motor de raciocínio + evidências que o sustentam)."""
    t = next((x for x in r.board["turns"] if x["agent"] == agent), None)
    msg = t["text"] if t else "Sem observações."
    ev = []
    if agent == "eco":
        rk = r.ranked()
        msg = ("Pontuação pelos critérios do motor de raciocínio: " + "; ".join(f"{_label(h)} {h['total']:.2f}" for h in rk[:4]) + "."
               if rk else "Nada na memória para pontuar.")
    if agent == "nexo":
        pool = sorted((e for h in r.hyps for e in _direct(h)), key=lambda e: -(e.get("reliability") or 0))
        ev = [_ev(e) for e in pool[:3]]
    return msg, ev


def _intro(r, goals, flags):
    a = r.board["analysis"]
    r.say("eco", "abertura", f"Conselho aberto: “{text.clip(r.problem, 120)}” (tipo: {a['type']}"
          + (f"; situação: {', '.join(f.replace('_', ' ') for f in flags)}" if flags else "") + "). Cada um diga seu objetivo.")
    for g in goals:
        r.say(g["agent"], "objetivo", f"{VOZ[g['agent']]['objetivo']} {g['goal']}.")
    for ag in AGENT_ORDER:
        msg, ev = _report(r, ag)
        r.say(ag, "relato", msg, evidence=ev)
    r.apply_memories()
    r.recompute()
    for ag in AGENT_ORDER:
        v = r.votes[ag]
        h = next((x for x in r.hyps if x["id"] == v["hyp"]), None)
        if h:
            r.say(ag, "posicao", f"Voto em “{v['texto']}”: {v['motivo']}.", evidence=[_ev(e) for e in sorted(_direct(h), key=lambda e: -(e.get('reliability') or 0))[:2]])
        else:
            r.say(ag, "posicao", f"Me abstenho por enquanto: {v['motivo']}.")


def _ask(r, agent, item):
    v = VOZ[agent]
    q = r.say(agent, "pergunta", f"{v['pergunta']} {item['q']}", to=item["target"], guard=True)
    if q is None:
        r.asked.add(item["key"])
        return False
    r.asked.add(item["key"])
    r.budget[agent] -= 1
    tv = VOZ[item["target"]]
    r.say(item["target"], "resposta", f"{tv['resposta']} {item['a']}", to=agent, reply_to=q, evidence=item["ev"], guard=True)
    r.say(agent, "reacao", v["ok"] if item["ok"] else v["gap"], to=item["target"], reply_to=q)
    r.qa.append({"asker": agent, "target": item["target"], "kind": item["kind"], "q": item["q"], "a": item["a"], "ok": item["ok"]})
    h = next((x for x in r.hyps if x["id"] == item.get("hid")), None)
    if h:  # a reação do perguntador move o voto dele sobre a hipótese em discussão
        r.adj[agent][h["id"]] = r.adj[agent].get(h["id"], 0) + (0.06 if item["ok"] else -0.06)
    r.reason[agent] = f"a resposta de {agents.AGENT_AVATARS[item['target']]['name']} sobre {LABEL[item['kind']]} " + ("fechou a dúvida" if item["ok"] else "deixou uma lacuna")
    return True


def _debate(r, max_rounds):
    for rnd in range(1, max_rounds + 1):
        r.rnd = rnd
        before = {a: v["hyp"] for a, v in r.votes.items()}
        asked = 0
        for ag in AGENT_ORDER:
            item = r.pick(ag)
            if item and _ask(r, ag, item):
                asked += 1
        if not asked:
            r.stop_reason = "sem perguntas novas (nada a acrescentar sem repetir)"
            return
        r.recompute()
        changed = [a for a in AGENT_ORDER if r.votes[a]["hyp"] != before[a]]
        for ag in changed:
            old = next((_label(h) for h in r.hyps if h["id"] == before[ag]), "abstenção")
            new = r.votes[ag]["texto"] or "abstenção"
            r.say(ag, "revisao", f"{VOZ[ag]['revisao']} {r.reason.get(ag, 'as respostas mudaram o quadro')}: de “{old}” para “{new}”.")
        if rnd >= 2 and not changed:
            r.stop_reason = "estabilidade (ninguém mudou de voto na rodada)"
            return
    r.stop_reason = f"limite de {max_rounds} rodadas"


def _finalize(r, flags):
    leader, consenso = r.tally()
    text_, decided = decision_text(r, leader, consenso)
    goals = check_goals(r, goals_for(r, flags), leader, consenso, decided)
    quality = evaluate(r, leader, consenso, decided)
    return {"leader": leader, "consenso": consenso, "decision": text_, "decided": decided, "goals": goals, "quality": quality}


def _analyze(problem, turns, wide, asked, phase):
    return Run(problem, _board(problem, wide, True, turns, phase), turns, asked=asked, phase=phase)


def _intro_second(r, new):
    """Segunda análise: não repete objetivos nem relatos; só o que a busca ampliada trouxe."""
    pool = [e for h in r.hyps for e in _direct(h) if e.get("ref") in new]
    r.say("nexo", "relato", f"Com a busca ampliada: {len(new)} referência(s) nova(s), {len(_refs(r))} no total.",
          evidence=[_ev(e) for e in pool[:3]])
    r.recompute()
    for ag in AGENT_ORDER:
        v = r.votes[ag]
        r.say(ag, "posicao", (f"Voto em “{v['texto']}”: {v['motivo']}." if v["hyp"] is not None else f"Continuo me abstendo: {v['motivo']}."))


def _complete(r, run_lab, rounds, carry=None, prev_refs=None):
    if carry is not None:  # segunda análise: reaproveita o que o laboratório já validou
        old = next((h for h in carry.hyps if h["kind"] == "codigo"), None)
        for h in r.hyps:
            if h["kind"] == "codigo" and old:
                for k in ("validation", "statement", "code"):
                    if k in old:
                        h[k] = old[k]
                h["evidence"] = list(old["evidence"])
        r.board["experiments"] = list(carry.board["experiments"])
    reasoning.tgreen(r.board, run_lab=run_lab)
    reasoning.compare(r.board)
    flags = situation(r)
    if r.phase == "segunda":
        new = _refs(r) - (prev_refs or set())
        _intro_second(r, new)
        if new:
            _debate(r, rounds)
        else:
            r.stop_reason = "sem evidência nova na segunda análise"
            r.say("eco", "fase", "A busca ampliada trouxe as mesmas evidências; não repito o debate.")
    else:
        _intro(r, goals_for(r, flags), flags)
        _debate(r, rounds)
    return flags, _finalize(r, flags)


# ---------------------------------------------------------------- decisão, histórico e feedback

def _refs(r):
    return {e["ref"] for h in r.hyps for e in h["evidence"] if e.get("ref")}


def _age_min(row):
    from datetime import datetime
    try:
        return (datetime.fromisoformat(db.stamp()) - datetime.fromisoformat(row["created_at"])).total_seconds() / 60
    except ValueError:
        return 1e9


def _justify(r, fin):
    leader, out = fin["leader"], []
    if leader and fin["decided"]:
        for e in sorted(_direct(leader), key=lambda e: -(e.get("reliability") or 0))[:3]:
            out.append(f"{text.clip(e['text'], 140)} [origem: {e['origin']}, confiabilidade {e.get('reliability') or 0:.2f}]")
        op = r.open_objections(leader)
        if op:
            out.append("Ressalvas em aberto: " + "; ".join(dict.fromkeys(op)))
    for q in r.qa[:4]:
        n1, n2 = agents.AGENT_AVATARS[q["asker"]]["name"], agents.AGENT_AVATARS[q["target"]]["name"]
        out.append(f"{n1} perguntou a {n2} sobre {LABEL[q['kind']]}: {text.clip(q['a'], 130)}" + ("" if q["ok"] else " (lacuna)"))
    return out


def _votes_out(r, leader, decided):
    votes, dissent = [], []
    comparing = not r.rival
    for a in AGENT_ORDER:
        v = r.votes.get(a, {})
        h = next((x for x in r.hyps if x["id"] == v.get("hyp")), None)
        votes.append({"agent": a, "voto": v.get("texto") or "abstenção", "score": v.get("score", 0.0), "motivo": v.get("motivo", ""),
                      "abstem": h is None})
        if h is None and r.hyps:
            dissent.append({"agent": a, "voto": "abstenção", "motivo": v.get("motivo", "")})
        elif h is not None and leader and decided and not comparing and h["id"] != leader["id"]:
            dissent.append({"agent": a, "voto": v["texto"], "motivo": v["motivo"]})
    return votes, dissent


def _save_memories(r, decision_id, leader, final, second_info):
    topic = r.problem
    asked_by = {}
    for q in r.qa:
        asked_by[q["asker"]] = asked_by.get(q["asker"], 0) + 1
        n1, n2 = agents.AGENT_AVATARS[q["asker"]]["name"], agents.AGENT_AVATARS[q["target"]]["name"]
        remember(q["asker"], "pergunta", topic, f"perguntei a {n2} sobre {LABEL[q['kind']]}: {q['a']}", decision_id=decision_id,
                 outcome="acerto" if q["ok"] else None)
        remember(q["target"], "resposta", topic, f"respondi a {n1} sobre {LABEL[q['kind']]}: {q['a']}", decision_id=decision_id)
    for a in AGENT_ORDER:
        v = r.votes.get(a, {})
        h = next((x for x in r.hyps if x["id"] == v.get("hyp")), None)
        remember(a, "posicao", topic, v.get("motivo") or "sem posição", stance=(_label(h) if h else None), decision_id=decision_id)
        _bump(a, debates=1, questions=asked_by.get(a, 0))


def _build(row):
    out = dict(row)
    for k in ("justification", "quality_detail", "votes", "dissent", "goals", "transcript", "meta"):
        out[k] = json.loads(out[k]) if out.get(k) else ([] if k != "meta" and k != "quality_detail" else {})
    out["quality"] = out.pop("quality_detail")
    out["quality"]["score"] = row["quality"]
    out.pop("sig", None)
    out["second"] = out["meta"].get("second")
    out["guard"] = out["meta"].get("guard", {})
    out["situacao"] = out["meta"].get("situacao", [])
    out["type"] = out["kind"]
    out["text"] = render(out)
    return out


def decision(did):
    r = db.row("SELECT * FROM council_decisions WHERE id=?", (did,))
    return _build(r) if r else None


def decisions(limit=30):
    rows = db.rows("SELECT id,problem,kind,decision,confidence,quality,feedback,second_of,rounds,stop_reason,created_at "
                   "FROM council_decisions ORDER BY id DESC LIMIT ?", (max(1, min(int(limit), 200)),))
    return rows


def _repeated(prev, motivo):
    out = decision(prev["id"])
    turn = {"n": 0, "agent": "eco", "codename": "TPink", "nome": "Eco", "avatar": agents.AGENT_AVATARS["eco"]["image"], "kind": "sistema",
            "to": None, "to_nome": None, "reply_to": None, "round": 0, "phase": "primeira", "evidence": [],
            "text": (f"Já debatemos isto na decisão #{prev['id']} ({motivo}) e nada novo apareceu na memória. "
                     f"Para não repetir a mesma conversa, reaproveito a decisão: {prev['decision']} "
                     "Se quiser reabrir mesmo assim, use “conselho! <problema>” ou o botão de reabrir.")}
    out.update({"repeated": True, "previous_id": prev["id"], "transcript": [turn]})
    out["text"] = render(out)
    return out


def convene(problem, force=False, run_lab=True, second_of=None):
    problem = _clean(problem)
    if not problem and not second_of:
        raise ValueError("problema vazio")
    sig = _sig(problem)
    prior = None
    if second_of:
        prior = db.row("SELECT * FROM council_decisions WHERE id=?", (second_of,))
        if not prior:
            raise LookupError("decisão não encontrada")
        problem, sig = prior["problem"], prior["sig"]
    prev = None if second_of else db.row("SELECT * FROM council_decisions WHERE sig=? AND second_of IS NULL ORDER BY id DESC LIMIT 1", (sig,))
    if prev and not force and _age_min(prev) < REPEAT_WINDOW_MIN:
        return _repeated(prev, f"há {int(_age_min(prev))} min")
    with oplog.timed("raciocinio", "conselho") as op:
        turns = []
        prior_meta = json.loads(prior["meta"]) if prior and prior.get("meta") else {}
        asked = {tuple(x) for x in prior_meta.get("asked", [])} if prior else set()
        r1 = _analyze(problem, turns, bool(second_of), asked, "segunda" if second_of else "primeira")
        if prev and not force:
            old_refs = set(json.loads(prev["meta"] or "{}").get("refs", []))
            if old_refs and _refs(r1) == old_refs:
                return _repeated(prev, "a memória não mudou desde então")
        if second_of:
            r1.say("eco", "fase", f"Segunda análise da decisão #{second_of}: recuperação ampliada e sem repetir as {len(asked)} pergunta(s) já feitas.")
        flags, fin = _complete(r1, run_lab, SECOND_ROUNDS if second_of else MAX_ROUNDS,
                               prev_refs=set(prior_meta.get("refs", [])) if second_of else None)
        final_run, final, second, extra_q, stop2 = r1, fin, None, 0, ""
        if not second_of:
            q1 = fin["quality"]
            gap = min(q1["componentes"], key=q1["componentes"].get)
            owner = GAP_OWNER[gap]
            limit = SECOND_THRESHOLD + second_bias(owner)
            if q1["score"] < limit:
                r1.rnd = 0
                r1.say(owner, "pedido", f"{VOZ[owner]['pedido']} {GAP_TEXT[gap]} (qualidade {q1['score']:.2f}, abaixo de {limit:.2f}). "
                       "Amplio a busca na memória e não repito perguntas já feitas.")
                r2 = _analyze(problem, turns, True, r1.asked, "segunda")
                r2.say("eco", "fase", "Segunda análise em andamento.")
                flags2, f2 = _complete(r2, run_lab, SECOND_ROUNDS, carry=r1, prev_refs=_refs(r1))
                improved = f2["quality"]["score"] > q1["score"] + 0.02
                second = {"pedido_por": owner, "lacuna": gap, "antes": q1["score"], "depois": f2["quality"]["score"], "melhorou": improved}
                r2.say(owner, "reacao", (f"A segunda análise ajudou: qualidade de {q1['score']:.2f} para {f2['quality']['score']:.2f}; adoto o novo resultado."
                                         if improved else f"A segunda análise não mudou o essencial ({q1['score']:.2f} → {f2['quality']['score']:.2f}); mantenho a primeira conclusão."))
                remember(owner, "licao", problem, f"pedi segunda análise por '{gap}': {q1['score']:.2f} → {f2['quality']['score']:.2f}",
                         outcome="acerto" if improved else "erro")
                if improved:
                    final_run, final, flags = r2, f2, flags2
                r1.blocked += r2.blocked
                extra_q, stop2 = len(r2.qa), r2.stop_reason
        leader, consenso, decided = final["leader"], final["consenso"], final["decided"]
        confidence = round(leader["total"] * (0.5 + 0.5 * consenso), 3) if (leader and decided) else 0.0
        votes, dissent = _votes_out(final_run, leader, decided)
        justification = _justify(final_run, final)
        met = sum(1 for g in final["goals"] if g["met"])
        q = final["quality"]
        closing = f"{final['decision']} Confiança {confidence:.0%}; qualidade {q['label']} ({q['score']:.2f}); objetivos cumpridos: {met}/5."
        if dissent:
            closing += " Divergências: " + "; ".join(f"{agents.AGENT_AVATARS[d['agent']]['name']} ({d['voto']})" for d in dissent) + "."
        final_run.rnd, final_run.phase = 0, "final"
        final_run.say("eco", "conclusao", closing)
        board = final_run.board
        board["best"] = leader["id"] if (leader and decided) else None
        board["confidence"], board["conclusion"] = confidence, final["decision"]
        reasoning.persist(board)
        learned = cognition.learn(board)
        guard = {"repeticoes_bloqueadas": r1.blocked,
                 "perguntas": len(r1.qa) + extra_q,
                 "parada": final_run.stop_reason + (f"; segunda análise: {stop2}" if stop2 else "")}
        meta = {"refs": sorted(_refs(final_run)), "asked": sorted([list(k) for k in r1.asked]), "second": second, "guard": guard,
                "situacao": flags, "leader_about": _label(leader) if leader else None, "session_id": board.get("session_id"),
                "learned": learned.get("summary", [])}
        if second_of:
            meta["anterior"] = {"id": second_of, "decision": prior["decision"], "quality": prior["quality"]}
        did = db.run(
            "INSERT INTO council_decisions(problem,sig,kind,decision,justification,confidence,quality,quality_detail,votes,dissent,goals,"
            "transcript,rounds,stop_reason,second_of,meta,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (problem, sig, board["analysis"]["type"], final["decision"], _dump(justification), confidence, q["score"],
             _dump({k: q[k] for k in ("label", "componentes", "lacunas")}), _dump(votes), _dump(dissent), _dump(final["goals"]),
             _dump(turns), max((t["round"] for t in turns), default=0), guard["parada"], second_of, _dump(meta), db.stamp()),
        ).lastrowid
        _save_memories(final_run, did, leader, final, second)
        op.summary = f"#{did} {text.clip(problem, 50)} → {confidence:.0%}, qualidade {q['score']:.2f}"
        op.ref_id = did
    out = decision(did)
    if second_of:
        out["melhorou"] = q["score"] > (prior["quality"] or 0)
    return out


def second_analysis(did=None):
    """Segunda análise de uma decisão (a última, se `did` for omitido)."""
    if did is None:
        last = db.row("SELECT id FROM council_decisions ORDER BY id DESC LIMIT 1")
        if not last:
            raise LookupError("ainda não há decisões")
        did = last["id"]
    return convene("", second_of=did)


def _dump(v):
    return json.dumps(v, ensure_ascii=False, default=str)


def feedback(did, vote):
    """👍/👎 do usuário: quem apoiou a decisão acerta ou erra; a confiança de cada agente acompanha."""
    row = db.row("SELECT * FROM council_decisions WHERE id=?", (did,))
    if not row or vote not in (-1, 0, 1):
        return None
    meta = json.loads(row["meta"] or "{}")
    leader = text.norm(meta.get("leader_about") or "")

    def apply(v, sign):
        for m in db.rows("SELECT agent, stance FROM agent_memory WHERE decision_id=? AND kind='posicao'", (did,)):
            if not m["stance"]:
                continue
            backed = text.norm(m["stance"]) == leader
            hit = backed if v > 0 else not backed
            _bump(m["agent"], **({"hits": sign} if hit else {"misses": sign}))

    if row["feedback"]:
        apply(row["feedback"], -1)
    if vote:
        apply(vote, 1)
    db.run("UPDATE council_decisions SET feedback=? WHERE id=?", (vote, did))
    for m in db.rows("SELECT id, stance FROM agent_memory WHERE decision_id=? AND kind='posicao'", (did,)):
        if not vote or not m["stance"]:
            outcome = None
        else:
            backed = text.norm(m["stance"]) == leader
            outcome = "acerto" if (backed == (vote > 0)) else "erro"
        db.run("UPDATE agent_memory SET outcome=? WHERE id=?", (outcome, m["id"]))
    return decision(did)


def render(d):
    lines = []
    for t in d.get("transcript", []):
        if t["kind"] in ("fase",):
            lines.append(f"— {t['text']} —")
            continue
        to = f" → {t['to_nome']}" if t.get("to_nome") else ""
        lines.append(f"{t['nome']}{to}: {t['text']}")
        for e in t.get("evidence", [])[:2]:
            lines.append(f"    ↳ [{e['ref']}] {e['text']} (origem {e['origin']}, confiab. {e['reliability']:.2f})")
    if d.get("repeated"):
        return "\n".join(lines)
    q = d.get("quality", {})
    lines.append(f"Decisão #{d['id']}: {d['decision']}")
    lines.append(f"Confiança {d['confidence']:.0%} · qualidade {q.get('label', '?')} ({q.get('score', 0):.2f}) · parada: {d.get('stop_reason')}")
    return "\n".join(lines)
