import json
import random
import string

from . import brain, db, study, text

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
    heads = db.rows(
        "SELECT term FROM knowledge WHERE kind='manchete' AND text=? ORDER BY id DESC LIMIT 8",
        (text.norm(key),),
    )
    return {
        "topic": brain.display(text.norm(key)) if rows else key,
        "facts": [
            (r["id"], s)
            for r in rows
            if (s := text.clip_sentences(brain.fact_sentence(r), 170, strict=True))
        ],
        "concepts": brain.concepts(key, 10),
        "headlines": [h["term"] for h in heads],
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
            t = rng.choice(options)
            used_templates.add(t)
            need = _slots(t)
            fill = {"topic": ctx["topic"], "def": ctx["def"], "isa": ctx["isa"]}
            if "giria" in need:
                fill["giria"] = rng.choice(p["giria"])
            for slot in ("fact", "fact2"):
                if slot in need:
                    eid, s = facts.pop()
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
            turns.append({"agent": p["id"], "nome": p["nome"], "papel": p["papel"], "text": line})

    if used_edges:
        brain.adjust(used_edges, 0.2)
    for c in used_concepts:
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


def pick_topic():
    r = db.row(
        "SELECT term FROM knowledge WHERE kind='resumo' AND term NOT IN (SELECT topic FROM debates) "
        "ORDER BY id DESC LIMIT 1"
    )
    if r:
        return r["term"]
    r = db.row(
        "SELECT COALESCE(n.name, e.subject) AS name FROM edges e LEFT JOIN nodes n ON n.norm=e.subject "
        "GROUP BY e.subject ORDER BY SUM(e.weight) DESC LIMIT 1"
    )
    return r["name"] if r else None


def train(topic=None, rounds=2, rng=None, researcher=None):
    topic = topic or pick_topic()
    if not topic:
        return {"topic": "", "turns": [], "empty": True, "concepts": []}
    ctx = context(topic)
    studied = None
    if len(ctx["facts"]) < 3:
        studied = (researcher or study.study)(topic)
    result = debate(topic, rounds, rng)
    result["studied"] = bool(studied and studied.get("ok"))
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
