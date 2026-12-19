import json
import random

from . import brain, classifier, config, db

# Fonte única do "ajuda": a UI desenha cartões clicáveis; o texto puro é o fallback.
# Comandos com <...> só preenchem o campo; os demais são enviados direto.
HELP_CATEGORIES = [
    {
        "id": "estudo",
        "title": "Estudo & Memória",
        "items": [
            {"cmd": "estude sobre <tema>", "desc": "pesquisa, grava no grafo, resume e cria flashcards"},
            {"cmd": "agende estudo de <tema>", "desc": "estuda todo dia às 03:00"},
            {"cmd": "estudos agendados", "desc": "lista os temas agendados"},
            {"cmd": "o que é <X>", "desc": "definição curta da memória"},
            {"cmd": "aprenda que <X é Y>", "desc": "ensina um fato"},
            {"cmd": "pesquise <termo>", "desc": "busca notícias (só quando você pede)"},
            {"cmd": "treine os agentes", "desc": "5 agentes debatem usando o grafo"},
            {"cmd": "limpar ruido", "desc": "apaga gírias, números e palavras genéricas"},
        ],
    },
    {
        "id": "clima",
        "title": "Clima & Rotina",
        "items": [
            {"cmd": "clima", "desc": "tempo agora no seu local"},
            {"cmd": "minha cidade é <cidade>", "desc": "define a cidade manualmente"},
            {"cmd": "onde estou?", "desc": "diz sua localização atual"},
            {"cmd": "usar localizacao automatica", "desc": "volta a usar GPS/IP"},
            {"cmd": "briefing", "desc": "clima, notícias locais, repos e lembretes"},
            {"cmd": "anote que <texto>", "desc": "salva uma nota"},
            {"cmd": "lembre-me de <algo> amanhã às 9h", "desc": "cria um lembrete"},
            {"cmd": "minhas notas", "desc": "lista as notas"},
            {"cmd": "meus lembretes", "desc": "lista os lembretes"},
        ],
    },
    {
        "id": "autonomia",
        "title": "Autonomia (Topy Autonomous)",
        "items": [
            {"cmd": "ativar autonomia", "desc": "liga os 5 agentes em segundo plano (pesquisa, aprendizado, perguntas, avisos)"},
            {"cmd": "desativar autonomia", "desc": "desliga na hora"},
            {"cmd": "pausar autonomia 2h", "desc": "pausa por um tempo"},
            {"cmd": "autonomia", "desc": "status, permissões e limites"},
            {"cmd": "permitir localizacao", "desc": "autoriza oportunidades perto de você (revogar localizacao desfaz)"},
            {"cmd": "permitir | revogar <permissão>", "desc": "pesquisar, aprender, perguntar, notificar, localizacao"},
            {"cmd": "meu perfil", "desc": "o que aprendi sobre seus gostos, hábitos e objetivos"},
            {"cmd": "esqueça <algo> | esqueça tudo", "desc": "apaga um item ou todo o perfil"},
            {"cmd": "responder <texto>", "desc": "responde a pergunta espontânea de um agente"},
            {"cmd": "descobertas", "desc": "novidades e oportunidades que os agentes acharam"},
            {"cmd": "rodar autonomia", "desc": "executa um ciclo agora"},
            {"cmd": "silencio das 22h as 8h", "desc": "horário sem avisos"},
        ],
    },
    {
        "id": "dev",
        "title": "Dev & Git",
        "items": [
            {"cmd": "alias <nome> = <caminho>", "desc": "atalho pra uma pasta de projeto"},
            {"cmd": "meus aliases", "desc": "lista os atalhos"},
            {"cmd": "audite <projeto>", "desc": "procura segredos e problemas"},
            {"cmd": "zip <projeto>", "desc": "compacta sem node_modules/.env"},
            {"cmd": "git status <projeto>", "desc": "estado do repositório"},
            {"cmd": "git diff <projeto>", "desc": "resumo das mudanças"},
            {"cmd": "auto commit <projeto>", "desc": "commit automático (Conventional Commits) e pergunta se quer dar push"},
            {"cmd": "commit <projeto>", "desc": "igual ao auto commit; aceita 'commit <projeto>: mensagem'"},
            {"cmd": "commit local <projeto>", "desc": "só commit, com confirmação antes (sem push)"},
            {"cmd": "push <projeto>", "desc": "envia a branch"},
        ],
    },
    {
        "id": "sistema",
        "title": "Sistema",
        "items": [
            {"cmd": "status pc", "desc": "uso atual de CPU, RAM e tempo ligado"},
            {"cmd": "portas", "desc": "portas TCP locais e processos associados"},
            {"cmd": "matar <porta ou processo>", "desc": "encerra processo somente após confirmação"},
            {"cmd": "maiores arquivos <pasta>", "desc": "lista os 10 arquivos mais pesados"},
            {"cmd": "listar pasta <caminho ou alias>", "desc": "subpastas e arquivos do primeiro nível (também: ls, o que tem nessa pasta)"},
            {"cmd": "organize downloads", "desc": "prévia e confirmação antes de mover arquivos"},
            {"cmd": "senha <tamanho>", "desc": "gera senha aleatória forte e copia para o clipboard"},
            {"cmd": "disco", "desc": "espaço livre"},
            {"cmd": "clipboard", "desc": "leio o que você copiou (Ctrl+C)"},
            {"cmd": "limpe pycache <projeto>", "desc": "apaga __pycache__ (com confirmação)"},
            {"cmd": "abra pasta <projeto>", "desc": "abre no explorador"},
            {"cmd": "abra vscode <projeto>", "desc": "abre no VS Code"},
        ],
    },
    {
        "id": "conselho",
        "title": "Conselho de agentes",
        "items": [
            {"cmd": "conselho <problema>", "desc": "os 5 agentes debatem com perguntas e evidências e decidem (conselho! reabre um debate recente)"},
            {"cmd": "segunda analise", "desc": "nova análise da última decisão, com busca ampliada (aceita o número: segunda analise 3)"},
            {"cmd": "decisoes", "desc": "histórico de decisões com justificativa e qualidade"},
            {"cmd": "memoria do <agente>", "desc": "personalidade, estatísticas e lembranças de nexo, duvida, faisca, forja ou eco"},
        ],
    },
    {
        "id": "orquestrador",
        "title": "Orquestrador e habilidades",
        "items": [
            {"cmd": "orquestre <pedido>", "desc": "divide o pedido em tarefas (separe com ; ou 'e depois'), delega aos agentes, valida, repete com outra estratégia se falhar e entrega com evidências"},
            {"cmd": "orquestracoes", "desc": "histórico das orquestrações"},
            {"cmd": "orquestracao <n> [detalhes]", "desc": "resultado, evidências e (com 'detalhes') o rastro de colaboração entre os agentes"},
            {"cmd": "orquestracao <n> boa|ruim", "desc": "sua avaliação ajusta a confiança das habilidades usadas"},
            {"cmd": "habilidades [de <agente>]", "desc": "o que aprendi com os resultados, por confiança"},
            {"cmd": "habilidade <n>", "desc": "detalhes: estratégia, evidências, agentes e histórico da confiança"},
            {"cmd": "arquive habilidade <n>", "desc": "tira a habilidade de uso (restaure habilidade <n> devolve)"},
        ],
    },
]

HELP = "Comandos:\n" + "\n".join(
    f"• {i['cmd']} — {i['desc']}" for cat in HELP_CATEGORIES for i in cat["items"]
) + "\n• 👍/👎 nas respostas me ensinam"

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
