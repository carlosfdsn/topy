from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from . import db, text

SEEDS = {
    "saudacao": [
        "oi", "ola", "e ai", "bom dia", "boa tarde", "boa noite", "opa", "fala topy",
        "salve", "hey", "eai topy", "oi topy", "ola topy",
    ],
    "identidade": [
        "quem e voce", "qual seu nome", "como voce se chama", "voce e uma ia",
        "se apresente", "quem criou voce", "o que voce e", "quem e topy", "voce e o topy",
    ],
    "ajuda": [
        "ajuda", "help", "o que voce sabe fazer", "comandos", "quais sao os comandos",
        "como te uso", "me ajuda", "o que posso pedir", "menu", "o que voce faz",
    ],
    "agradecimento": [
        "obrigado", "valeu", "brigadao", "muito obrigado", "thanks", "vlw", "obrigada",
    ],
    "despedida": ["tchau", "ate mais", "ate logo", "flw", "falou", "fui", "ate amanha"],
    "estado": ["como voce esta", "tudo bem", "como vai", "td bem", "como ta", "tudo certo"],
    "clima": [
        "clima", "como esta o tempo", "previsao do tempo", "vai chover hoje",
        "temperatura agora", "tempo hoje", "esta calor", "esta frio",
    ],
    "briefing": [
        "briefing", "resumo do dia", "me atualiza", "o que tem pra hoje", "briefing diario",
        "meu resumo diario",
    ],
    "disco": [
        "espaco em disco", "quanto espaco livre", "uso do disco", "disco cheio",
        "espaco livre no pc",
    ],
    "clipboard": [
        "le meu clipboard", "o que eu copiei", "leia o que copiei", "area de transferencia",
        "analisa o que copiei", "ler clipboard",
    ],
    "notas": ["minhas notas", "listar notas", "mostrar anotacoes", "ver notas", "minhas anotacoes"],
    "lembretes": [
        "meus lembretes", "listar lembretes", "o que tenho agendado", "proximos lembretes",
    ],
    "treinar": [
        "treine os agentes", "debate dos agentes", "inicie o treino", "auto treino",
        "coloque os agentes pra debater",
    ],
    "aliases": ["meus aliases", "listar projetos", "meus projetos", "atalhos de pasta"],
    "repos": [
        "repos sem commit", "quais projetos tem mudancas", "git pendente", "repositorios pendentes",
    ],
    "conhecimento": [
        "o que voce aprendeu", "o que voce ja sabe", "quanto voce sabe", "estatisticas do cerebro",
    ],
}

THRESHOLD = 0.55

_state = {"gen": -1, "dirty": True, "vec": None, "mat": None, "rows": []}


def _dirty():
    _state["dirty"] = True


def seed():
    for intent, examples in SEEDS.items():
        for ex in examples:
            db.run(
                "INSERT OR IGNORE INTO intent_examples(intent,text,weight,source) VALUES(?,?,1,'seed')",
                (intent, ex),
            )
    _dirty()


def add_example(intent, example, source="feedback"):
    example = text.norm(example)
    if not example or len(example) > 120:
        return None
    db.run(
        "INSERT OR IGNORE INTO intent_examples(intent,text,weight,source) VALUES(?,?,1.2,?)",
        (intent, example, source),
    )
    _dirty()
    r = db.row("SELECT id FROM intent_examples WHERE text=?", (example,))
    return r["id"] if r else None


def scale(example_id, factor):
    if example_id is None:
        return
    db.run(
        "UPDATE intent_examples SET weight=MIN(2.0, MAX(0.2, weight*?)) WHERE id=?",
        (factor, example_id),
    )
    _dirty()


def _build():
    if _state["gen"] != db.generation:
        _state["dirty"] = True
        _state["gen"] = db.generation
    if not _state["dirty"]:
        return
    rows = db.rows("SELECT id,intent,text,weight FROM intent_examples")
    _state["rows"] = rows
    _state["vec"] = _state["mat"] = None
    if rows:
        vec = TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 4), preprocessor=text.norm)
        _state["mat"] = vec.fit_transform([r["text"] for r in rows])
        _state["vec"] = vec
    _state["dirty"] = False


def closest_help(message):
    """Retorna o comando de ajuda mais parecido com a entrada usando TF-IDF de caracteres."""
    examples = [
        "ajuda", "help", "o que voce sabe fazer", "comandos", "quais sao os comandos",
        "como te uso", "me ajuda", "o que posso pedir", "menu", "o que voce faz",
    ]
    query = text.norm(message)
    if not query:
        return "ajuda"
    try:
        vec = TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 4), preprocessor=text.norm)
        matrix = vec.fit_transform(examples + [query])
        scores = cosine_similarity(matrix[-1], matrix[:-1]).ravel()
        return examples[int(scores.argmax())]
    except ValueError:
        return "ajuda"


def classify(message, threshold=THRESHOLD):
    _build()
    if _state["vec"] is None or not text.norm(message):
        return None
    sims = cosine_similarity(_state["vec"].transform([message]), _state["mat"]).ravel()
    best, best_i = 0.0, -1
    for i, s in enumerate(sims):
        score = s * min(1.5, max(0.5, _state["rows"][i]["weight"]))
        if score > best:
            best, best_i = score, i
    if best_i < 0 or best < threshold:
        return None
    r = _state["rows"][best_i]
    return {"intent": r["intent"], "score": float(best), "example_id": r["id"]}
