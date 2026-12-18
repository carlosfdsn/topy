import json
import random

from . import brain, classifier, config, db

# Fonte única do "ajuda": a UI desenha cartões clicáveis; o texto puro é o fallback.
# Comandos com <...> só preenchem o campo; os demais são enviados direto.
HELP_CATEGORIES = [
    {
        "id": "estudo",
        "title": "Estudo & Conhecimento",
        "items": [
            {"cmd": "/generate-graph <assunto, texto ou arquivo>", "desc": "lê, pesquisa a fundo e gera um grafo interativo (.html)"},
            {"cmd": "estude sobre <tema>", "desc": "pesquisa, grava no grafo, resume e cria flashcards"},
            {"cmd": "agende estudo de <tema>", "desc": "agenda um estudo recorrente"},
            {"cmd": "estudos agendados", "desc": "lista os temas agendados"},
            {"cmd": "cancele estudo de <tema>", "desc": "remove um estudo agendado"},
            {"cmd": "o que é <X>", "desc": "consulta uma definição na memória"},
            {"cmd": "aprenda que <X é Y>", "desc": "ensina um fato ao Topy"},
            {"cmd": "pesquise <termo>", "desc": "busca informações/notícias quando solicitado"},
            {"cmd": "notícias sobre <tema>", "desc": "consulta manchetes sobre um tema"},
            {"cmd": "treine os agentes", "desc": "faz os agentes debaterem usando o conhecimento"},
            {"cmd": "limpar ruido", "desc": "remove ruídos do grafo de conhecimento"},
            {"cmd": "qual a diferença entre <A> e <B>", "desc": "compara dois conceitos"},
        ],
    },
    {
        "id": "memoria",
        "title": "Memória & Cognição",
        "items": [
            {"cmd": "recupere <tema>", "desc": "recupera lembranças e fatos relacionados"},
            {"cmd": "associações de <tema>", "desc": "mostra conceitos associados na memória"},
            {"cmd": "relacione <A> com <B>", "desc": "cria uma relação entre dois conceitos"},
            {"cmd": "qual a relação entre <A> e <B>", "desc": "mostra o caminho entre dois conceitos"},
            {"cmd": "contradições", "desc": "detecta e lista contradições na memória"},
            {"cmd": "resolva contradição <n>", "desc": "resolve uma contradição pelo lado mais confiável"},
            {"cmd": "raciocine sobre <problema>", "desc": "inicia um ciclo estruturado de raciocínio"},
            {"cmd": "indicadores cognitivos", "desc": "mostra métricas de memória, raciocínio e laboratório"},
            {"cmd": "histórico cognitivo", "desc": "lista operações cognitivas recentes"},
        ],
    },
    {
        "id": "laboratorio",
        "title": "Laboratório de Código",
        "items": [
            {"cmd": "crie uma função <descrição>", "desc": "gera código e valida no laboratório"},
            {"cmd": "experimente <código>", "desc": "executa um experimento de código isolado; pode incluir testes assert"},
            {"cmd": "experimentos", "desc": "lista experimentos recentes e estratégias aprendidas"},
        ],
    },
    {
        "id": "rotina",
        "title": "Clima & Rotina",
        "items": [
            {"cmd": "clima", "desc": "consulta o tempo no local configurado"},
            {"cmd": "minha cidade é <cidade>", "desc": "define a cidade manualmente"},
            {"cmd": "onde estou?", "desc": "consulta sua localização atual"},
            {"cmd": "usar localização automática", "desc": "volta a usar localização automática"},
            {"cmd": "briefing", "desc": "gera um resumo de clima, notícias, repositórios e lembretes"},
            {"cmd": "briefing às <hora>", "desc": "consulta o briefing para um horário"},
            {"cmd": "anote que <texto>", "desc": "salva uma nota"},
            {"cmd": "lembre-me de <algo>", "desc": "cria um lembrete"},
            {"cmd": "minhas notas", "desc": "lista as notas salvas"},
            {"cmd": "meus lembretes", "desc": "lista os lembretes"},
            {"cmd": "conclua nota <n>", "desc": "conclui/remove uma nota ou lembrete pelo número"},
        ],
    },
    {
        "id": "dev",
        "title": "Desenvolvimento & Git",
        "items": [
            {"cmd": "alias <nome> = <caminho>", "desc": "cria um atalho para uma pasta de projeto"},
            {"cmd": "meus aliases", "desc": "lista os atalhos cadastrados"},
            {"cmd": "remova alias <nome>", "desc": "remove um atalho"},
            {"cmd": "audite <projeto>", "desc": "procura segredos e problemas no projeto"},
            {"cmd": "zip <projeto>", "desc": "compacta o projeto ignorando arquivos desnecessários/sensíveis"},
            {"cmd": "unzip <arquivo.zip>", "desc": "extrai um arquivo ZIP"},
            {"cmd": "unzip open <arquivo.zip>", "desc": "extrai o ZIP e abre a pasta resultante"},
            {"cmd": "git status <projeto>", "desc": "mostra o estado do repositório"},
            {"cmd": "git diff <projeto>", "desc": "resume as alterações do repositório"},
            {"cmd": "auto commit <projeto>", "desc": "cria commit automático e pergunta sobre push"},
            {"cmd": "commit <projeto>", "desc": "cria commit; aceita também 'commit <projeto>: mensagem'"},
            {"cmd": "commit local <projeto>", "desc": "cria commit local, sem push"},
            {"cmd": "push <projeto>", "desc": "envia a branch para o remoto"},
        ],
    },
    {
        "id": "sistema",
        "title": "Sistema & Arquivos",
        "items": [
            {"cmd": "status pc", "desc": "mostra uso de CPU, RAM e tempo ligado"},
            {"cmd": "portas", "desc": "lista portas TCP locais e processos associados"},
            {"cmd": "matar <porta ou processo>", "desc": "encerra um processo após confirmação"},
            {"cmd": "maiores arquivos <pasta>", "desc": "lista os 10 arquivos mais pesados"},
            {"cmd": "listar pasta <caminho ou alias>", "desc": "lista arquivos e subpastas do primeiro nível"},
            {"cmd": "organize downloads", "desc": "organiza Downloads com prévia e confirmação"},
            {"cmd": "senha <tamanho>", "desc": "gera uma senha aleatória forte"},
            {"cmd": "disco", "desc": "mostra espaço livre em disco"},
            {"cmd": "clipboard", "desc": "lê o conteúdo atual da área de transferência"},
            {"cmd": "limpe pycache <projeto>", "desc": "remove pastas __pycache__ após confirmação"},
            {"cmd": "abra pasta <projeto>", "desc": "abre a pasta no explorador de arquivos"},
            {"cmd": "abra vscode <projeto>", "desc": "abre o projeto no VS Code"},
        ],
    },
    {
        "id": "identidade",
        "title": "Conhecendo o Topy",
        "items": [
            {"cmd": "quem sou eu?", "desc": "mostra o que o Topy sabe sobre você"},
            {"cmd": "como é sua personalidade?", "desc": "descreve a personalidade do Topy"},
            {"cmd": "como é minha personalidade?", "desc": "resume características inferidas das conversas"},
            {"cmd": "conselho <problema>", "desc": "os agentes debatem com perguntas, evidências e conclusão"},
            {"cmd": "segunda análise", "desc": "faz uma nova análise de uma decisão recente"},
            {"cmd": "decisões", "desc": "lista o histórico de decisões do conselho"},
            {"cmd": "memória do <agente>", "desc": "mostra personalidade, estatísticas e lembranças do agente"},
        ],
    },
    {
        "id": "terminal",
        "title": "Terminal Integrado",
        "items": [
            {"cmd": "$", "desc": "abre o mini terminal na conversa"},
            {"cmd": "$ python main.py", "desc": "exemplo: executa um comando no terminal integrado"},
            {"cmd": ":q", "desc": "fecha o mini terminal"},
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
