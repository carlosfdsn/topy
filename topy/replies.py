import json
import random

from . import brain, classifier, config, db

HELP = """Comandos:
• estude sobre <tema> — pesquiso (Wikipedia/DuckDuckGo/RSS), extraio fatos pro grafo, gero resumo e flashcards
• agende estudo de <tema> | estudos agendados | pare estudo de <tema>
• o que é <X> — definição curta da memória
• aprenda que <X é Y> — ensina um fato
• pesquise <termo> | notícias <termo> — busca notícias (só quando você pede, ou ticker/finanças/tech)
• treine os agentes [sobre <tema>] — 5 agentes debatem usando o grafo
• anote que <texto> | lembre-me de <algo> amanhã às 9h | minhas notas | meus lembretes
• minha cidade é <cidade> | clima [em <cidade>] | briefing | briefing às 07:30
• alias <nome> = <caminho> | meus aliases | remova alias <nome>
• audite <projeto> | zip <projeto>
• git status <projeto> | git diff <projeto> | commit <projeto> [: mensagem] | commit local <projeto> | push <projeto>
• disco | limpe pycache <projeto> | abra pasta <projeto> | abra vscode <projeto>
• clipboard — leio o que você copiou (Ctrl+C)
• limpar ruido — apago do cérebro gírias, números/anos e palavras genéricas
• 👍/👎 nas respostas me ensinam"""

VARIANTS = {
    "saudacao": [
        "{periodo}! Topy aqui. Em que posso ajudar?",
        "Opa! {periodo}. Manda ver.",
        "E aí! Pronto pra trabalhar. O que vamos fazer?",
    ],
    "identidade": [
        "Sou o Topy, seu assistente pessoal local. Sem LLM: aprendo com um grafo em SQLite e TF-IDF, tudo na sua máquina.",
        "Topy, assistente local feito com IA clássica: grafo de conhecimento, TF-IDF e regras. Nada sai da sua máquina, exceto pesquisas que você pedir.",
    ],
    "ajuda": [HELP],
    "agradecimento": ["Por nada!", "Tamo junto!", "Sempre às ordens."],
    "despedida": ["Até mais!", "Falou! Volto quando chamar.", "Tchau! Seus lembretes continuam rodando."],
    "estado": ["Tudo certo por aqui. Grafo carregado e pronto.", "De boa! E você?"],
    "desconhecido": [
        "Ainda não sei isso. Use 'estude sobre <tema>' ou 'aprenda que <fato>' pra eu aprender, ou 'pesquise <termo>' pra buscar notícias.",
    ],
    "vazio": ["Digite alguma coisa pra eu responder."],
}


def seed():
    for intent, variants in VARIANTS.items():
        # remove variantes antigas (ex.: versão anterior do texto de ajuda)
        db.run(
            "DELETE FROM reply_variants WHERE intent=? AND text NOT IN (%s)" % ",".join("?" * len(variants)),
            (intent, *variants),
        )
        for v in variants:
            db.run(
                "INSERT OR IGNORE INTO reply_variants(intent,text,weight) VALUES(?,?,1)",
                (intent, v),
            )


def periodo(hour):
    if hour < 12:
        return "Bom dia"
    if hour < 18:
        return "Boa tarde"
    return "Boa noite"


def pick(intent, hour=None, rng=None):
    rng = rng or random
    rows = db.rows("SELECT id,text,weight FROM reply_variants WHERE intent=?", (intent,))
    if not rows:
        return None, ""
    chosen = rng.choices(rows, weights=[max(r["weight"], 0.05) for r in rows])[0]
    h = config.now().hour if hour is None else hour
    return chosen["id"], chosen["text"].replace("{periodo}", periodo(h))


def scale(variant_id, factor):
    if variant_id is None:
        return
    db.run(
        "UPDATE reply_variants SET weight=MIN(5.0, MAX(0.1, weight*?)) WHERE id=?",
        (factor, variant_id),
    )


def feedback(reply_id, vote):
    r = db.row("SELECT * FROM replies WHERE id=?", (reply_id,))
    if not r:
        return False
    previous = r["vote"] or 0
    if previous == vote:
        return True
    db.run("UPDATE replies SET vote=? WHERE id=?", (vote, reply_id))
    up = vote > 0
    scale(r["variant_id"], 1.3 if up else 0.6)
    ids = json.loads(r["edge_ids"] or "[]")
    brain.adjust(ids, 0.5 if up else -0.5)
    if r["intent"] in classifier.SEEDS:
        if up:
            classifier.add_example(r["intent"], r["query"] or "")
            classifier.scale(r["example_id"], 1.15)
        else:
            classifier.scale(r["example_id"], 0.7)
    return True
