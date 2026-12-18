import json
import random
import re
from datetime import datetime
import string

from . import brain, config, db, study, text

PERSONAS = [
    {
        "id": "nexo",
        "nome": "Nexo",
        "papel": "analista de dados",
        "giria": ["tipo", "então", "olha"],
        "templates": [
            "{giria}, o que eu tenho no grafo sobre {topic}: {fact}",
            "Dados primeiro: {fact} Isso ancora a conversa sobre {topic}.",
            "{topic} aparece ligado a {concept} e {concept2}. Isso é padrão, não acaso.",
            "Definição de trabalho: {def}",
            "Peso alto no grafo: {fact} Não é ruído.",
        ],
    },
    {
        "id": "duvida",
        "nome": "Dúvida",
        "papel": "cética",
        "giria": ["pô", "na moral", "olha"],
        "templates": [
            "Calma. {fact} De onde vem isso? Uma fonte só não basta.",
            "{giria}, será que {concept} tem mesmo a ver com {topic}, ou é coincidência?",
            "Manchete como \"{headline}\" não prova nada sozinha.",
            "Eu só compro isso com segunda fonte: {fact}",
            "Cuidado pra não generalizar {topic} só por causa de {concept}.",
        ],
    },
    {
        "id": "faisca",
        "nome": "Faísca",
        "papel": "curiosa otimista",
        "giria": ["massa", "show", "bora"],
        "templates": [
            "{giria}! E se {topic} se conectar com {concept}? Isso abre porta.",
            "Achei {giria}: {fact} Bora explorar?",
            "Vi \"{headline}\" — isso tá no radar de {topic}.",
            "Pergunta: como {concept} muda {topic} na prática?",
            "{concept} e {concept2} juntos com {topic}... tem coisa boa aí.",
        ],
    },
    {
        "id": "forja",
        "nome": "Forja",
        "papel": "engenheira prática",
        "giria": ["beleza", "de boa", "bora"],
        "templates": [
            "Na prática: dá pra usar {concept} pra testar {topic} rápido.",
            "{giria}, transformo isso em experimento pequeno: {fact}",
            "Plano: estudar {concept}, anotar no grafo e validar com {concept2}.",
            "Pro dia a dia, {topic} mais {concept} vira um checklist simples.",
            "Se {headline} for verdade, o primeiro passo é medir o impacto em {topic}.",
        ],
    },
    {
        "id": "eco",
        "nome": "Eco",
        "papel": "sintetizadora",
        "giria": ["então", "beleza", "show"],
        "templates": [
            "Resumindo: {topic} é {isa} E se liga a {concept}.",
            "Fechando a rodada: {fact} E também: {fact2}",
            "{giria}, consenso: {fact} Pendência: validar {concept2}.",
            "Levo pro grafo: {topic} ↔ {concept}.",
            "Síntese: {def}",
        ],
    },
]

# As imagens ficam em topy/static/ e são fornecidas pelo usuário.
# A ordem dos arquivos acompanha a ordem oficial dos agentes.
# `codename` e `funcao` identificam o papel de cada agente no Motor de Raciocínio
# (TBlue, TGray, TYellow, TGreen e TPink, pela cor de cada um).
AGENT_AVATARS = {
    "nexo": {"id": "nexo", "name": "Nexo", "color": "#7B84D6", "image": "agente1.jpeg",
             "codename": "TBlue", "funcao": "evidências e dados"},
    "duvida": {"id": "duvida", "name": "Dúvida", "color": "#5B657A", "image": "agente2.jpeg",
               "codename": "TGray", "funcao": "crítica, riscos e contradições"},
    "faisca": {"id": "faisca", "name": "Faísca", "color": "#F5A623", "image": "agente3.jpeg",
               "codename": "TYellow", "funcao": "associações e alternativas"},
    "forja": {"id": "forja", "name": "Forja", "color": "#2EC27E", "image": "agente4.jpeg",
              "codename": "TGreen", "funcao": "experimentos e testes práticos"},
    "eco": {"id": "eco", "name": "Eco", "color": "#E86F9A", "image": "agente5.jpeg",
            "codename": "TPink", "funcao": "síntese e conclusão"},
}
CODENAMES = {v["codename"].lower(): k for k, v in AGENT_AVATARS.items()}


def profiles():
    """Retorna os metadados públicos usados pela interface dos agentes."""
    return [dict(profile) for profile in AGENT_AVATARS.values()]

_FORMATTER = string.Formatter()


def _slots(template):
    return {f for _, f, _, _ in _FORMATTER.parse(template) if f}


def context(topic):
    key = text.canon(topic)
    rows = brain.facts(key, limit=40, exclude_relations=("relaciona-se com",))
    if not rows:
        rows = brain.facts(key, limit=40)
    d = brain.define(key)
    isa = ""
    for r in rows:
        if r["relation"] == "é":
            isa = text.clip_sentences(r["object"].rstrip(".") + ".", 140, strict=True)
            if isa:
                break
    facts = [
        (r["id"], s)
        for r in rows
        if (s := text.clip_sentences(text.strip_outlets(brain.fact_sentence(r)), 170, strict=True))
    ]
    resumo = db.row("SELECT text, source FROM knowledge WHERE kind='resumo' AND term=? COLLATE NOCASE", (key,))
    # Resumos misturados com notícias não entram no debate; só material local derivado
    # de fontes de referência, como Wikipedia/DuckDuckGo, é aceito.
    trusted_summary = resumo and not any(tag in (resumo.get("source") or "").lower() for tag in ("noticia", "notícias", "rss"))
    if trusted_summary:
        have = [s for _, s in facts]
        for s in text.sentences(resumo["text"], min_len=30, max_len=170):
            s = text.strip_outlets(s)
            if s and not text.is_noise(s) and text.dedupe(have + [s])[-1:] == [s]:
                facts.append((None, s))
                have.append(s)
    concepts = brain.concepts(key, 10)
    topic_norm = text.norm(key)
    heads = []
    for row in db.rows(
        "SELECT term FROM knowledge WHERE kind='manchete' AND text=? ORDER BY id DESC LIMIT 30",
        (topic_norm,),
    ):
        headline = text.strip_outlets(row["term"])
        headline_norm = text.norm(headline)
        topic_match = bool(re.search(r"(?<!\w)" + re.escape(topic_norm) + r"(?!\w)", headline_norm))
        concept_match = any(
            re.search(r"(?<!\w)" + re.escape(text.norm(concept)) + r"(?!\w)", headline_norm)
            for concept in concepts if text.norm(concept)
        )
        if len(headline) >= 15 and not text.is_noise(headline) and topic_match and concept_match:
            heads.append(headline)
        if len(heads) >= 8:
            break
    return {
        "topic": brain.display(text.norm(key)) if rows else key,
        "facts": facts,
        "concepts": concepts,
        "headlines": heads,
        "def": d[0] if d else "",
        "isa": isa,
    }


def debate(topic, rounds=2, rng=None):
    rng = rng or random.Random()
    ctx = context(topic)
    covered = text.norm(ctx["def"])
    ctx["facts"] = [f for f in ctx["facts"] if text.norm(f[1]) != covered]
    if len(ctx["facts"]) + len(ctx["concepts"]) < 3:
        return {"topic": ctx["topic"], "turns": [], "empty": True, "concepts": []}

    facts = list(reversed(ctx["facts"]))
    concepts = list(ctx["concepts"])
    rng.shuffle(concepts)
    headlines = list(ctx["headlines"])
    rng.shuffle(headlines)

    turns, used_edges, used_concepts = [], [], []
    used_templates = set()
    for _ in range(rounds):
        for p in PERSONAS:
            options = []
            for t in p["templates"]:
                if t in used_templates:
                    continue
                need = _slots(t)
                nf = len({"fact", "fact2"} & need)
                nc = len({"concept", "concept2"} & need)
                if nf > len(facts) or nc > len(concepts):
                    continue
                if "headline" in need and not headlines:
                    continue
                if "def" in need and not ctx["def"]:
                    continue
                if "isa" in need and not ctx["isa"]:
                    continue
                options.append(t)
            if not options:
                continue
            fact_options = [candidate for candidate in options if _slots(candidate) & {"fact", "fact2"}]
            preferred = fact_options or options
            t = rng.choice(preferred)
            used_templates.add(t)
            need = _slots(t)
            fill = {"topic": ctx["topic"], "def": ctx["def"], "isa": ctx["isa"]}
            if "giria" in need:
                fill["giria"] = rng.choice(p["giria"])
            for slot in ("fact", "fact2"):
                if slot in need:
                    eid, s = facts.pop()
                    if eid is not None:
                        used_edges.append(eid)
                    fill[slot] = s
            for slot in ("concept", "concept2"):
                if slot in need:
                    c = concepts.pop()
                    used_concepts.append(c)
                    fill[slot] = c
            if "headline" in need:
                fill["headline"] = headlines.pop()
            line = t.format(**fill)
            line = line[0].upper() + line[1:]
            profile = AGENT_AVATARS[p["id"]]
            turns.append({
                "agent": p["id"], "nome": p["nome"], "papel": p["papel"],
                "avatar": profile["image"], "text": line,
            })

    if used_edges:
        brain.adjust(used_edges, 0.2)
    for c in used_concepts:
        if not text.is_noise(c):
            db.save_knowledge("conceito", c, f"Debatido junto de {ctx['topic']}.", "debate")
    result = {
        "topic": ctx["topic"],
        "turns": turns,
        "empty": False,
        "concepts": used_concepts,
    }
    db.run(
        "INSERT INTO debates(topic,transcript,created_at) VALUES(?,?,?)",
        (ctx["topic"], json.dumps(result, ensure_ascii=False), db.stamp()),
    )
    return result


RESEARCH_TTL_H = 6


def _fresh(topic):
    when = (db.get_setting("agent_research", {}) or {}).get(text.norm(topic))
    try:
        return bool(when) and (config.now() - datetime.fromisoformat(when)).total_seconds() < RESEARCH_TTL_H * 3600
    except ValueError:
        return False


def _mark(topic):
    done = db.get_setting("agent_research", {}) or {}
    done[text.norm(topic)] = db.stamp()
    db.set_setting("agent_research", done)


def pick_topic():
    """Escolhe primeiro temas com menos debates e, em empate, sem debate recente."""
    row = db.row(
        "SELECT k.term FROM knowledge k "
        "LEFT JOIN (SELECT topic, COUNT(*) AS total, MAX(created_at) AS last_at FROM debates GROUP BY topic) d "
        "ON lower(d.topic)=lower(k.term) "
        "WHERE k.kind='resumo' "
        "ORDER BY COALESCE(d.total,0) ASC, COALESCE(d.last_at,'') ASC, k.id ASC LIMIT 1"
    )
    if row:
        return row["term"]
    row = db.row(
        "SELECT e.subject FROM edges e "
        "LEFT JOIN (SELECT topic, COUNT(*) AS total, MAX(created_at) AS last_at FROM debates GROUP BY topic) d "
        "ON lower(d.topic)=lower(e.subject) "
        "GROUP BY e.subject "
        "ORDER BY COALESCE(MAX(d.total),0) ASC, COALESCE(MAX(d.last_at),'') ASC, SUM(e.weight) DESC LIMIT 1"
    )
    return row["subject"] if row else None


def train(topic=None, rounds=2, rng=None, researcher=None):
    topic = topic or pick_topic()
    if not topic:
        return {"topic": "", "turns": [], "empty": True, "concepts": []}
    ctx = context(topic)
    studied = None
    # os agentes buscam contexto de referência (sem notícias) antes de debater;
    # o mesmo tema só é pesquisado de novo depois de RESEARCH_TTL_H horas, ou se ainda faltar material
    if len(ctx["facts"]) < 3 or not _fresh(topic):
        studied = researcher(topic) if researcher else study.study(topic, include_news=False)
        _mark(topic)
    result = debate(topic, rounds, rng)
    result["studied"] = bool(studied and studied.get("ok"))
    result["links"] = (studied or {}).get("links", []) if studied else []
    return result


def render(result):
    if result["empty"]:
        return (
            f"Sei pouco sobre '{result['topic']}' pra debater (poucos fatos no grafo). "
            f"Diga 'estude sobre {result['topic']}' e depois peça o debate."
            if result["topic"]
            else "Ainda não tenho nada no grafo pra debater. Comece com 'estude sobre <tema>'."
        )
    lines = [f"{t['nome']} ({t['papel']}): {t['text']}" for t in result["turns"]]
    saved = [c for c in result["concepts"] if not text.is_noise(c)]
    if saved:
        lines.append("Salvei na aba Conhecimento: " + ", ".join(saved[:6]) + ".")
    return "\n".join(lines)
