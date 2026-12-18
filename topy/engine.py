import json
import re
import subprocess
from datetime import datetime
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

from . import (
    actions,
    agents,
    brain,
    classifier,
    clipboard,
    cognition,
    config,
    council,
    context,
    db,
    gittool,
    history,
    lab,
    memory,
    oplog,
    reasoning,
    synth,
    understanding,
    paths,
    pending,
    replies,
    research,
    routines,
    study,
    system_tools,
    text,
    timeparse,
    ziptool,
)


from . import graphgen


@dataclass
class Reply:
    text: str
    intent: str
    edge_ids: list = field(default_factory=list)
    variant_id: int | None = None
    example_id: int | None = None
    pending: dict | None = None
    data: dict | None = None
    sources: list = field(default_factory=list)


def _rx(p):
    return re.compile(p)


GUIDE_VERBS = (
    "comprar|vender|instalar|baixar|assinar|contratar|investir|alugar|abrir|criar|configurar|aprender|"
    "emitir|tirar|pagar|cancelar|trocar|reservar|montar|fazer|declarar|economizar|comecar|consertar|resolver|ganhar"
)

COMMANDS = [
    (
        "nome_usuario",
        _rx(
            r"^(?:(?:voce\s+)?(?:sabe|lembra)\s+|(?:me\s+)?(?:diga|diz|fala)\s+)?"
            r"(?:qual\s+(?:e\s+)?(?:o\s+)?|como\s+(?:e\s+)?(?:o\s+)?)?"
            r"(?:meu\s+nome|(?:eu\s+)?me\s+chamo)(?:\s+(?:mesmo|hein|ne))?$"
        ),
    ),
    (
        "nome_topy",
        _rx(
            r"^(?:qual\s+(?:e\s+)?(?:o\s+)?(?:seu|teu)\s+nome|como\s+(?:e\s+)?(?:o\s+)?(?:seu|teu)\s+nome|"
            r"como\s+(?:voce|vc|tu)\s+se\s+chama|quem\s+(?:e|eh)\s+(?:voce|vc|tu|topy)|quem\s+(?:voce|vc)\s+(?:e|eh))$"
        ),
    ),
    ("hora_data", _rx(r"^(?:que\s+horas?\s+sao|qual\s+(?:e\s+)?a\s+hora|que\s+dia\s+e\s+hoje|qual\s+(?:e\s+)?a\s+data(?:\s+de\s+hoje)?)$")),
    ("status_pc", _rx(r"^(?:status\s+pc|status\s+do\s+pc|status\s+do\s+computador|diagnostico\s+do\s+pc)$")),
    ("portas", _rx(r"^portas$")),
    ("matar", _rx(r"^matar\s+(?P<t>.+)$")),
    ("maiores_arquivos", _rx(r"^maiores\s+arquivos\s+(?P<t>.+)$")),
    (
        "listar_pasta",
        _rx(
            r"^(?P<p>o\s+que\s+(?:tem|ha|existe)\s+(?:nessa|nesta|na|dentro\s+da|dentro\s+dessa|dentro\s+desta)\s+(?:pasta|diretorio)"
            r"|o\s+que\s+(?:tem|ha)\s+(?:em|dentro\s+de)"
            r"|(?:listar|liste|lista|mostrar|mostre|ver)\s+(?:a\s+|o\s+conteudo\s+d[aeo]\s+)?(?:pasta|diretorio)"
            r"|(?:listar|liste|lista)\s+(?:os\s+)?(?:arquivos|conteudo)\s+(?:d[aeo]\s+)?(?:pasta\s+)?"
            r"|ls)(?:\s+(?P<t>.+))?$"
        ),
    ),
    ("organize_downloads", _rx(r"^organize\s+downloads$")),
    ("senha", _rx(r"^senha\s+(?P<n>\d{1,3})$")),
    ("pergunta_aberta", _rx(r"^(?:(?P<t>.+?)\s+vale\s+a\s+pena|como\s+funciona\s+(?P<u>.+?))\s*\??$")),
    ("quem_sou", _rx(r"^(?:quem\s+eu\s+sou|quem\s+sou\s+eu|o\s+que\s+voce\s+sabe\s+sobre\s+mim)\s*\??$")),
    ("personalidade_topy", _rx(r"^(?:como\s+voce\s+descreveria\s+(?:a\s+)?sua\s+personalidade|qual\s+(?:e\s+)?sua\s+personalidade|como\s+e\s+sua\s+personalidade)\s*\??$")),
    ("personalidade_usuario", _rx(r"^(?:como\s+voce\s+descreveria\s+(?:a\s+)?minha\s+personalidade|qual\s+(?:e\s+)?minha\s+personalidade)\s*\??$")),
    ("comparar", _rx(r"^(?:qual\s+(?:e\s+)?a\s+)?diferen[cç]a\s+entre\s+(?P<a>.+?)\s+e\s+(?P<b>.+?)\s*\??$")),
    ("agendar_estudo", _rx(r"^(?:agende|agendar|programe)\s+(?:o\s+)?estudo\s+(?:de|sobre)\s+(?P<t>.+)$")),
    ("remover_estudo", _rx(r"^(?:pare|cancele|remova)\s+(?:o\s+)?estudo\s+(?:de|sobre)\s+(?P<t>.+)$")),
    ("listar_estudos", _rx(r"^(?:meus\s+)?estudos\s+agendados$")),
    ("limpar_ruido", _rx(r"^(?:limpe|limpar|apague)\s+(?:o\s+|os\s+)?ruidos?(?:\s+(?:do|da|de)\s+(?:grafo|cerebro|conhecimento|banco))?$")),
    ("estudar", _rx(r"^(?:estude|estudar|estuda)\s+(?:sobre\s+)?(?P<t>.+)$")),
    ("ensinar", _rx(r"^aprenda\s+que\s+(?P<t>.+)$")),
    ("treinar", _rx(r"^(?:treine|treinar|debate|debatam)(?:\s+os\s+agentes)?(?:\s+sobre)?\s*(?P<t>.*)$")),
    ("pesquisar", _rx(r"^(?:pesquise|pesquisa|pesquisar|busque|buscar|procure)\s+(?:por\s+|sobre\s+)?(?P<t>.+)$")),
    ("noticias", _rx(r"^(?:noticias?|manchetes?)\b\s*(?:sobre|de|do|da|dos|das)?\s*(?P<t>.*)$")),
    ("anotar", _rx(r"^(?:anote|anota|anotar|nota)\b\s*(?:que\s+|isso:?\s*|:\s*)?(?P<t>.+)$")),
    (
        "lembrar",
        _rx(
            r"^(?:(?:me\s+)?(?:lembre|lembra|lembrar)(?:-me)?|crie\s+(?:um\s+)?lembrete)\b"
            r"\s*(?:de\s+|que\s+|para\s+|pra\s+)?(?P<t>.+)$"
        ),
    ),
    ("concluir", _rx(r"^(?:conclua|concluir|apague|remova|finalize)\s+(?:a\s+|o\s+)?(?:nota|lembrete)\s+(?P<n>\d+)$")),
    ("alias_del", _rx(r"^(?:remova|apague|delete|exclua)\s+(?:o\s+)?(?:alias|atalho)\s+(?P<n>\S+)$")),
    ("alias_set", _rx(r"^(?:alias|atalho)\s+(?P<n>\S+)\s*(?:=|->|para|em)\s*(?P<p>.+)$")),
    ("alias_set", _rx(r"^projeto\s+(?P<n>\S+)\s+(?:fica\s+em|esta\s+em|e|=)\s+(?P<p>.+)$")),
    (
        "localizacao",
        _rx(
            r"^(?:minha\s+(?:cidade|localizacao)\s+(?:e|fica\s+em|=)|defina\s+(?:a\s+)?(?:cidade|localizacao)"
            r"(?:\s+(?:como|para))?|mude\s+(?:a\s+)?(?:cidade|localizacao)\s+para)\s+(?P<t>.+)$"
        ),
    ),
    (
        "localizacao_auto",
        _rx(r"^(?:(?:use|usar|volte\s+para)\s+(?:a\s+)?(?:minha\s+)?localizacao\s+(?:automatica|atual)|localizacao\s+automatica)$"),
    ),
    ("onde_moro", _rx(r"^(?:aonde|onde)\s+(?:eu\s+)?(?:moro|resido|vivo)\s*\??$")),
    ("onde_estou", _rx(r"^(?:aonde|onde)\s+(?:eu\s+)?(?:estou|to|tou|fico)(?:\s+(?:agora|atualmente))?$")),
    ("onde_estou", _rx(r"^(?:aonde\s+eu\s+estou|onde\s+estou\s+atualmente|minha\s+localizacao)$")),
    (
        "onde_estou",
        _rx(r"^(?:qual\s+(?:e\s+)?(?:a\s+)?minha\s+(?:cidade|localizacao)|em\s+que\s+cidade\s+(?:eu\s+)?(?:estou|moro|to))\s*\??$"),
    ),
    ("briefing_hora", _rx(r"^briefing\s+(?:as\s+)?(?P<h>\d{1,2})(?:[:h](?P<mi>\d{2}))?h?$")),
    ("clima", _rx(r"^clima(?:\s+(?:em|de|para|na|no)\s+(?P<t>.+))?$")),
    ("clima", _rx(r"^(?:previsao(?:\s+do\s+tempo)?|tempo)(?:\s+(?:em|para|na|no)\s+(?P<t>.+))?$")),
    ("auditar", _rx(r"^(?:audite|auditar|auditoria)\s+(?:o\s+|a\s+)?(?:projeto\s+)?(?P<t>.+)$")),
    ("unzip_open", _rx(r"^unzip\s+open\s+(?P<t>.+)$")),
    ("unzip", _rx(r"^unzip\s+(?P<t>.+)$")),
    ("zip", _rx(r"^(?:zip|zipe|zipar|compacte|compactar)\s+(?:o\s+|a\s+)?(?:projeto\s+)?(?P<t>.+)$")),
    ("git_auto_commit", _rx(r"^(?:git\s+)?auto\s*commit(?:ar)?\s+(?:o\s+|a\s+)?(?:projeto\s+)?(?P<t>.+)$")),
    (
        "git_commit",
        _rx(r"^(?:git\s+)?(?:commit|commitar|comite)(?P<local>\s+local)?\s+(?P<t>[^:]+?)(?:\s*:\s*(?P<msg>.+))?$"),
    ),
    ("git_push", _rx(r"^(?:git\s+)?push\s+(?P<t>.+)$")),
    ("git_diff", _rx(r"^(?:git\s+)?diff\s+(?:de\s+|do\s+|da\s+)?(?P<t>.+)$")),
    (
        "git_status",
        _rx(r"^(?:git\s+)?(?:status|repo|repositorio|remote)\s+(?:do\s+git\s+)?(?:de\s+|do\s+|da\s+)?(?P<t>.+)$"),
    ),
    (
        "abrir_pasta",
        _rx(r"^(?:abra|abrir)\s+(?:a\s+)?(?:pasta|diretorio|explorer|explorador)\s+(?:de\s+|do\s+|da\s+)?(?P<t>.+)$"),
    ),
    (
        "abrir_vscode",
        _rx(r"^(?:abra|abrir)\s+(?:o\s+)?(?:vscode|vs\s+code|code|editor)\s+(?:em\s+|de\s+|do\s+|da\s+)?(?P<t>.+)$"),
    ),
    (
        "limpar_pycache",
        _rx(r"^(?:limpe|limpar|apague)\s+(?:o\s+|os\s+)?(?:__pycache__|pycache|cache\s+python)\s+(?:de\s+|do\s+|da\s+)?(?P<t>.+)$"),
    ),
    ("disco", _rx(r"^(?:disco|espaco\s+em\s+disco|df)(?:\s+(?:de\s+|do\s+|da\s+)?(?P<t>.+))?$")),
    ("clipboard", _rx(r"^(?:clipboard|area\s+de\s+transferencia|(?:le|leia|ler)\s+(?:meu\s+|o\s+)?clipboard)$")),
    (
        "como_onde",
        _rx(
            r"^(?P<q>como|onde|aonde|em\s+que\s+lugar)\s+(?:(?:eu\s+)?(?:posso|devo|consigo|faco\s+(?:para|pra)|da\s+(?:para|pra))\s+)?"
            r"(?P<v>" + GUIDE_VERBS + r")\s+(?P<t>.+)$"
        ),
    ),
    (
        "definir",
        _rx(
            r"^(?:o\s+que\s+(?:e|sao)|oque\s+e|que\s+(?:e|sao)|quem\s+(?:e|foi)|defina|"
            r"significado\s+de|conceito\s+de)\s+(?P<t>.+?)\s*\??$"
        ),
    ),
]

YES = _rx(r"^(?:sim|s|confirmo|confirmar|confirma|pode|ok|pode\s+mandar|manda\s+ver)$")
NO = _rx(r"^(?:nao|n|cancelar|cancela|cancele|deixa|abortar)$")
SELF_TERMS = {"voce", "vc", "tu", "topy"}
CLIP_TERMS = {"isso", "o que copiei", "o clipboard", "clipboard"}
TEACH_REL = re.compile(
    r"\s(não é|não são|é|são|significa|têm|tem|serve para|usa|fica em|foi criado por|foi criado em)\s", re.I
)
NEWS_WORDS = {"noticia", "noticias", "manchete", "manchetes"}
FIN_TECH = {
    "bitcoin", "btc", "ethereum", "eth", "cripto", "criptomoeda", "criptomoedas", "dolar", "euro",
    "selic", "ibovespa", "bovespa", "nasdaq", "inflacao", "ipca", "juros", "acoes", "bolsa",
    "nvidia", "openai", "chatgpt", "tesla", "apple", "microsoft", "google", "amazon", "linux",
    "python", "rust", "golang", "kubernetes", "docker", "iphone", "android", "ransomware",
    "hacker", "ciberseguranca", "vazamento",
}
FIN_PHRASES = ("inteligencia artificial", "mercado financeiro", "taxa de juros")
TICKERS = {"AAPL", "TSLA", "NVDA", "MSFT", "GOOGL", "AMZN", "META", "BTC", "ETH", "SPY", "QQQ"}
B3 = re.compile(r"\b[A-Z]{4}\d{1,2}\b")


class Cmd:
    def __init__(self, msg, m):
        self.msg, self.m = msg, m

    def get(self, name):
        try:
            if self.m.group(name) is None:
                return ""
        except IndexError:
            return ""
        return self.msg[self.m.start(name) : self.m.end(name)].strip()


    def path(self, name):
        """Como get(), mas recupera o início do caminho (/, ~, ., \\, %, $) que a normalização
        trocou por espaço; sem isso '/tmp' chegaria como 'tmp'."""
        try:
            if self.m.group(name) is None:
                return ""
        except IndexError:
            return ""
        s, e = self.m.span(name)
        while s > 0 and self.m.string[s - 1] == " " and self.msg[s - 1] in "/~.\\%$\"'":
            s -= 1
        return self.msg[s:e].strip()


def strip_article(t):
    return re.sub(r"^(?:o|a|os|as|um|uma)\s+", "", t.strip(), flags=re.I)


def variant(intent):
    vid, body = replies.pick(intent)
    return Reply(body, intent, variant_id=vid)


def link(label, url, title=""):
    """Fonte clicável para a UI; só aceita http(s)."""
    if urlparse(url or "").scheme not in ("http", "https"):
        return None
    return {"label": label, "url": url, "title": title or label}


def domain(url):
    host = (urlparse(url or "").hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def edge_links(ids):
    """Links das arestas usadas numa resposta (só quando a origem é a Wikipedia)."""
    if not ids:
        return []
    rows = db.rows(
        "SELECT DISTINCT e.source, COALESCE(n.name, e.subject) AS name FROM edges e "
        "LEFT JOIN nodes n ON n.norm=e.subject WHERE e.id IN (%s)" % ",".join("?" * len(ids)),
        tuple(ids),
    )
    out = {}
    for r in rows:
        if r["source"] == "wikipedia":
            url = research.wiki_url(r["name"])
            out[url] = link("pt.wikipedia.org", url, r["name"])
    return list(out.values())


def clip_topic(t):
    if text.norm(t) in CLIP_TERMS:
        last = clipboard.last().strip().splitlines()
        return text.clip(last[0], 80) if last else ""
    return t


def project(token):
    p = paths.resolve(token)
    if p is None or not p.exists():
        return None, Reply(
            f"Não achei o projeto '{token}'. Cadastre com: alias {token} = /caminho/da/pasta", "projeto_desconhecido"
        )
    return p, None


def with_confirm(reply, kind, payload, label):
    reply.pending = {"token": pending.create(kind, payload, label), "label": label}
    return reply


def h_status_pc(c):
    import os
    import platform
    import shutil
    from pathlib import Path
    root = Path.home()
    usage = shutil.disk_usage(root)
    details = [
        f"Sistema: {platform.system()} {platform.release()} ({platform.machine()}).",
        f"Processador: {platform.processor() or 'não identificado'}; {os.cpu_count() or '?'} núcleo(s) lógico(s).",
        f"Disco principal: {usage.free / 1024**3:.1f} GB livres de {usage.total / 1024**3:.1f} GB.",
    ]
    return Reply(system_tools.pc_status() + "\n" + "\n".join(details), "status_pc")


def h_portas(c):
    return Reply(system_tools.ports_report(), "portas")


def h_matar(c):
    target = c.get("t")
    found = system_tools.find_process(target)
    label = f"Encerrar {found['name']} (PID {found['pid']})"
    r = Reply(
        f"Encontrei {found['name']} (PID {found['pid']}) para '{target}'. "
        "Isso pode interromper um aplicativo ou serviço. Deseja continuar?",
        "sistema_confirmacao",
    )
    return with_confirm(r, "kill_process", found, label)


def h_maiores_arquivos(c):
    root, items = system_tools.largest_files(c.path("t"))
    if not items:
        return Reply(f"Não encontrei arquivos em {root}.", "maiores_arquivos")
    lines = [f"10 maiores arquivos em {root}:"]
    lines.extend(f"{i}. {path.relative_to(root)} — {system_tools._format_size(size)}" for i, (size, path) in enumerate(items, 1))
    return Reply("\n".join(lines), "maiores_arquivos")


def _resolve_dir(token):
    p = paths.resolve(token)
    if p is not None:
        return p
    if token.casefold() in {"downloads", "download", "pasta downloads"} or "%" in token or token.startswith("$"):
        try:
            return system_tools.resolve_folder(token)
        except system_tools.SystemToolError:
            return None
    return None


def h_listar_pasta(c):
    raw = re.sub(r"(?i)^(?:de|do|da|em|na|no|dentro\s+d[aeo])\s+", "", c.path("t")).strip()
    if not raw:
        return Reply(
            "Qual pasta? Ex.: listar pasta ~/projetos, ls meu-alias ou o que tem nessa pasta C:\\Users\\voce\\Downloads",
            "listar_pasta",
        )
    target = _resolve_dir(raw)
    if target is None:
        return Reply(
            f"Não achei a pasta '{raw}'. Use o caminho completo ou cadastre um alias: alias <nome> = {raw}",
            "listar_pasta",
        )
    if not target.is_dir():
        try:
            size = system_tools._format_size(target.stat().st_size)
        except OSError:
            size = "tamanho desconhecido"
        return Reply(f"'{target.name}' é um arquivo ({size}), não uma pasta. A pasta dele é {target.parent}.", "listar_pasta")
    return Reply(system_tools.list_folder_text(system_tools.list_folder(target)), "listar_pasta")


def h_organize_downloads(c):
    root, plan = system_tools.downloads_preview()
    if not plan:
        return Reply(f"Não encontrei arquivos soltos compatíveis para organizar em {root}.", "organize_downloads")
    counts = {}
    for item in plan: counts[item["category"]] = counts.get(item["category"], 0) + 1
    lines = [f"Prévia da organização de {root}:"]
    for item in plan[:30]:
        lines.append(f"• {item['name']} → {item['category']}/")
    if len(plan) > 30: lines.append(f"… e mais {len(plan)-30} arquivo(s).")
    lines.append("\nNada foi movido ainda. Confirma a movimentação dos arquivos listados?")
    label = f"Mover {len(plan)} arquivo(s) solto(s) em Downloads para subpastas"
    return with_confirm(Reply("\n".join(lines), "organize_downloads"), "organize_downloads",
                          {"root": str(root), "plan": plan}, label)


def h_senha(c):
    length = int(c.get("n"))
    password = system_tools.generate_password(length)
    # Não persistir a senha no histórico/chat; ela fica somente no clipboard.
    return Reply(f"Senha forte de {length} caracteres gerada e copiada para o clipboard. Não registrei o conteúdo da senha no histórico.", "senha")


NAME_RX = re.compile(
    r"^(?:meu\s+nome(?:\s+completo)?\s+(?:e|eh)|(?:eu\s+)?me\s+chamo|pode\s+me\s+chamar\s+de|me\s+chame\s+de)\s+(?P<n>.+)$"
)
NAME_SUBJECTS = {"meu nome", "meu nome completo"}
NAME_HINT = re.compile(r"\b(?:meu\s+nome|me\s+chamo)\b")
NAME_HOWTO = "aprenda que meu nome é <nome>"


def user_name():
    """Nome que o USUÁRIO ensinou (nunca o do Topy); o mais recente vence."""
    rows = db.rows(
        "SELECT subject, object FROM edges WHERE (subject='usuario' AND relation='ensinou') "
        "OR (subject='meu nome' AND relation='é') ORDER BY updated_at DESC, id DESC"
    )
    for r in rows:
        obj = r["object"].strip()
        if r["subject"] == "meu nome":
            return text.canon(obj)
        m = NAME_RX.match(text.fold(obj).rstrip(" .!"))
        if m:
            return text.canon(obj[m.start("n") : m.end("n")])
    return None


def h_nome_usuario(c):
    name = user_name()
    if name:
        return Reply(f"Seu nome é {name}.", "identidade_usuario")
    return Reply(
        f"Ainda não sei o seu nome — você não me contou. Pra eu guardar, diga: '{NAME_HOWTO}'.",
        "identidade_usuario",
    )


def h_nome_topy(c):
    return variant("identidade")


def h_quem_sou(c):
    facts = db.rows("SELECT relation, object FROM edges WHERE subject='usuario' ORDER BY updated_at DESC, id DESC LIMIT 30")
    name = user_name()
    saved = []
    for row in facts:
        fact = text.clip_sentences(row["object"].rstrip(".") + ".", 180, strict=True)
        if fact and NAME_RX.match(text.fold(fact).rstrip(" .!")):
            continue
        if fact and text.norm(fact) not in {text.norm(x) for x in saved}:
            saved.append(fact)
    loc = context.get_location()
    location = ""
    if loc.get("source") in ("gps", "ip", "manual") and context.city_name():
        method = {"gps": "GPS", "ip": "IP aproximado", "manual": "localização definida"}.get(loc["source"], "localização")
        location = f"Localização atual: {loc['name']} ({method})."
    lines = ["O que tenho salvo sobre você:"]
    if name:
        lines.append(f"• Seu nome é {name}.")
    lines.extend(f"• {x}" for x in saved[:12])
    if not saved and not name:
        lines.append("Ainda não tenho fatos pessoais salvos.")
    if not name:
        lines.append(f"Ainda não sei seu nome. Diga: '{NAME_HOWTO}'.")
    if location:
        lines.append(location)
    return Reply("\n".join(lines), "identidade_usuario")


def h_personalidade_topy(c):
    return Reply(
        "Minha personalidade é definida pelo modo como fui projetado, não por sentimentos ou experiências próprias. "
        "Procuro ser direto, curioso, organizado e cuidadoso com a precisão. "
        "Devo explicar meu raciocínio de forma verificável, admitir quando não sei, separar fatos de hipóteses "
        "e corrigir respostas quando encontro evidências melhores. Posso adaptar o tom à conversa, mas não devo "
        "inventar opiniões, memórias ou emoções.\n\n"
        "Na prática: sou um assistente experimental baseado em regras, memória, pesquisa e relações de conhecimento; "
        "não sou um modelo de linguagem e minhas capacidades dependem dos módulos implementados.",
        "personalidade_topy",
    )


def h_personalidade_usuario(c):
    rows = db.rows(
        "SELECT relation, object FROM edges WHERE subject IN ('usuario','eu','carlos') "
        "ORDER BY updated_at DESC, id DESC LIMIT 30"
    )
    facts, seen = [], set()
    for row in rows:
        value = text.clip_sentences(row["object"].rstrip(".") + ".", 180, strict=True)
        key = text.norm(value)
        if value and key not in seen:
            facts.append(value)
            seen.add(key)
    if not facts:
        return Reply(
            "Ainda não tenho informações pessoais suficientes para descrever sua personalidade com responsabilidade. "
            "Posso começar aprendendo suas preferências, objetivos, hábitos e como você costuma tomar decisões. "
            "Não vou deduzir sua personalidade apenas pela localização ou por uma pergunta isolada.",
            "personalidade_usuario",
        )
    return Reply(
        "Com base somente no que você já me contou, estes são os traços e interesses que consigo observar:\n"
        + "\n".join(f"• {fact}" for fact in facts[:10])
        + "\n\nIsso ainda não é uma avaliação psicológica; são observações limitadas às informações que você compartilhou.",
        "personalidade_usuario",
    )


def h_comparar(c):
    left = strip_article(c.get("a").strip().rstrip("?"))
    right = strip_article(c.get("b").strip().rstrip("?"))
    if not left or not right:
        return Reply("Quais são os dois conceitos que você quer comparar?", "comparar")

    def get_definition(term):
        known = brain.define(term)
        if known:
            return text.dedupe_text(known[0]), edge_links(known[1]), None
        rejected = []
        wiki = research.wikipedia(term, rejected)
        ddg = research.duckduckgo(term)
        web = [] if wiki else research.web(term)
        result = study.study(term, {
            "wikipedia": wiki, "duckduckgo": ddg, "web": web,
            "rejected": rejected, "news": [], "rss": [],
        })
        if result.get("ok"):
            return text.dedupe_text(result.get("definition", "")), result.get("links", []), result
        return "", [], result

    try:
        left_def, left_links, left_result = get_definition(left)
        right_def, right_links, right_result = get_definition(right)
    except Exception:
        left_def = right_def = ""
        left_links = right_links = []
        left_result = right_result = None

    lines = [f"Comparação: {left} × {right}"]
    lines.append(f"{left}: {left_def}" if left_def else f"{left}: ainda não encontrei uma definição confiável.")
    lines.append(f"{right}: {right_def}" if right_def else f"{right}: ainda não encontrei uma definição confiável.")
    pair = {text.norm(left), text.norm(right)}
    if pair == {"inteligencia", "conhecimento"}:
        lines.extend([
            "Diferença principal:",
            "Conhecimento é o conjunto de informações, fatos e habilidades que alguém adquiriu.",
            "Inteligência é a capacidade de interpretar informações, estabelecer relações, aprender e usar o que se sabe para resolver problemas.",
            "Em resumo: conhecimento é aquilo que se sabe; inteligência é uma capacidade usada para trabalhar com o que se sabe. Um não garante automaticamente o outro.",
        ])
    elif left_def and right_def:
        lines.append("Diferença principal: compare o propósito, o funcionamento e o contexto descritos em cada definição. Não encontrei base suficiente para afirmar uma distinção mais específica sem extrapolar as fontes.")
    links = left_links + right_links
    unique, seen = [], set()
    for item in links:
        url = item.get("url", "")
        if url and url not in seen:
            unique.append(item)
            seen.add(url)
    if unique:
        lines.append("Fontes")
        lines.extend(f"• {item.get('label', domain(item['url']))}: {item['url']}" for item in unique[:6])
    return Reply("\n".join(lines), "comparar", sources=unique)


def h_onde_moro(c):
    home = home_fact()
    if home:
        return Reply(f"Pelo que você me ensinou: {text.clip(home, 180).rstrip('.') }.", "onde_moro")
    loc = context.get_location()
    if loc.get("source") == "manual":
        return Reply(
            f"Como informação provisória, sua cidade definida manualmente é {loc['name']}. Isso não confirma necessariamente sua residência. "
            "Para registrar ou corrigir onde você mora, diga: 'aprenda que eu moro em <cidade>'.",
            "onde_moro",
        )
    if loc.get("source") in ("gps", "ip") and context.city_name():
        how = "GPS do navegador" if loc["source"] == "gps" else "IP (localização aproximada)"
        return Reply(
            f"Ainda não sei onde você mora com confirmação. Como informação provisória, sua localização atual indica {loc['name']} (obtida pelo {how}); isso não comprova sua residência. "
            "Para registrar ou corrigir sua residência, diga: 'aprenda que eu moro em <cidade>'.",
            "onde_moro",
        )
    return Reply(
        "Ainda não tenho uma cidade residencial ou localização atual confirmada. A cidade padrão do sistema não é usada como residência. "
        "Se quiser, diga: 'aprenda que eu moro em <cidade>'.",
        "onde_moro",
    )


def h_pergunta_aberta(c):
    topic = strip_article((c.get("t") or c.get("u")).strip().rstrip("?"))
    if not topic:
        return Reply("Qual tema você quer entender?", "pesquisa_aberta")
    definition = brain.define(topic)
    researched = None
    if not definition:
        try:
            rejected = []
            wiki = research.wikipedia(topic, rejected)
            ddg = research.duckduckgo(topic)
            web = [] if wiki else research.web(topic)
            researched = study.study(topic, {
                "wikipedia": wiki, "duckduckgo": ddg, "web": web,
                "rejected": rejected, "news": [], "rss": [],
            })
            if researched.get("ok") and researched.get("definition"):
                definition = (researched["definition"], [])
        except Exception:
            researched = None
    facts = brain.facts(topic, limit=8)
    saved_summary = db.row("SELECT text FROM knowledge WHERE kind='resumo' AND term=? COLLATE NOCASE", (topic,))
    news_items = research.rank_news(topic, research.news(topic, 6), 3)
    lines = [f"O que é {topic}"]
    if definition:
        lines.append(text.dedupe_text(definition[0]))
    else:
        lines.append("Ainda não encontrei uma definição limpa nas fontes locais.")
    lines.append("O que tenho no grafo")
    graph_facts = text.dedupe_text(" ".join(brain.fact_sentence(f) for f in facts))
    lines.append(graph_facts or "Ainda não há relações suficientes registradas no grafo.")
    lines.append("Resumo/notícias recentes")
    if saved_summary:
        lines.append(text.dedupe_text(saved_summary["text"]))
    if news_items:
        lines.extend("• " + text.strip_outlets(n["title"], [n.get("source", "")]).rstrip(".") for n in news_items)
    if not saved_summary and not news_items:
        lines.append("Não encontrei resumo salvo nem notícias recentes disponíveis agora.")
    links = list((researched or {}).get("links", []))
    if definition and definition[1]:
        links.extend(edge_links(definition[1]))
    for n in news_items:
        item = link(n.get("source") or domain(n.get("link")), n.get("link", ""), n.get("title", ""))
        if item:
            links.append(item)
    lines.append("Links")
    lines.append("\n".join(f"• {x['label']}: {x['url']}" for x in links) if links else "Nenhum link disponível no momento.")
    return Reply("\n".join(lines), "pesquisa_aberta", sources=links)


def _guide_topic(raw):
    topic = text.canon(raw)
    for _ in range(3):
        shorter = re.sub(
            r"(?i)^(?:em|de|do|da|dos|das|no|na|nos|nas|para|pra|um|uma|uns|umas|o|a|os|as)\s+", "", topic
        )
        if shorter == topic:
            break
        topic = shorter
    return topic


def h_como_onde(c):
    ask, verb = c.get("q").lower(), c.get("v").lower()
    topic = _guide_topic(c.get("t"))
    if not topic:
        return Reply(f"{verb.capitalize()} o quê? Ex.: {ask} {verb} bitcoin", "como_onde")
    action = f"{verb} {text.canon(c.get('t'))}"
    where = ask != "como"
    summary, sources = "", []
    known = brain.define(topic)
    if known:
        summary = text.clip_sentences(text.dedupe_text(known[0]), 260)
        sources.extend(edge_links(known[1]))
    else:
        try:
            wiki = research.wikipedia(topic)
        except Exception:
            wiki = None
        if wiki:
            summary = text.clip_sentences(text.dedupe_text(wiki["extract"]), 260)
            item = link("pt.wikipedia.org", wiki.get("url") or research.wiki_url(wiki["title"]), wiki["title"])
            if item:
                sources.append(item)
    try:
        guides = research.web(f"{ask} {action}")
    except Exception:
        guides = []
    articles = []
    if not guides:
        try:
            articles = research.guide_news(action, research.news(action, 10))
        except Exception:
            articles = []
    lines = []
    if summary:
        lines.append(f"Sobre {topic}: {summary}")
    if guides or articles:
        if lines:
            lines.append("")
        lines.append(f"{'Onde' if where else 'Como'} {action} — {'resultados práticos' if guides else 'matérias relacionadas'}")
    for g in guides:
        lines.append(f"• {g['title']} — {g['domain']}")
        lines.append(f"  {text.clip(g['snippet'], 150)}")
        lines.append(f"  {g['url']}")
        item = link(g["domain"], g["url"], g["title"])
        if item:
            sources.append(item)
    for n in articles:
        lines.append(f"• {text.strip_outlets(n['title'], [n.get('source', '')]).rstrip('.')}" + (f" — {n['source']}" if n.get("source") else ""))
        if n.get("link"):
            lines.append(f"  {n['link']}")
        item = link(n.get("source") or domain(n.get("link")), n.get("link", ""), n.get("title", ""))
        if item:
            sources.append(item)
    if not (guides or articles):
        lines.append(
            ("\n" if summary else "")
            + f"Não achei um guia confiável para '{ask} {action}' agora (ou estou sem internet). "
            f"Posso estudar o tema com 'estude sobre {topic}'."
        )
    return Reply("\n".join(lines), "como_onde", edge_ids=known[1] if known else [], sources=sources)


def h_estudar(c):
    topic = clip_topic(c.get("t"))
    if not topic:
        return Reply("Sobre o quê? Ex.: estude sobre redes neurais", "estudar")
    result = study.study(topic)
    return Reply(study.describe(result), "estudar", data={"study": result}, sources=result.get("links", []))


def h_agendar_estudo(c):
    t = c.get("t")
    added = study.queue_add(t)
    return Reply(
        f"Agendado: vou estudar '{t}' todo dia às 03:00." if added else f"'{t}' já estava nos estudos agendados.",
        "estudo_agendado",
    )


def h_remover_estudo(c):
    ok = study.queue_remove(c.get("t"))
    return Reply("Removido dos estudos agendados." if ok else "Esse tema não estava agendado.", "estudo_agendado")


def h_listar_estudos(c):
    q = study.queue()
    return Reply("Estudos agendados: " + ", ".join(q) + "." if q else "Nenhum estudo agendado.", "estudo_agendado")


def h_ensinar(c):
    raw = c.get("t")
    m = TEACH_REL.search(raw)
    if not m:
        folded = text.fold(raw)
        hits = [x for x in re.finditer(r"\se\s", folded)]
        if len(hits) == 1:
            m = hits[0]
            rel = "é"
        else:
            rid = brain.learn("usuário", "ensinou", raw, "usuario", 2.0)
            return Reply(f"Anotado: {text.clip(raw, 120)}", "ensinar", edge_ids=[rid] if rid else [])
    else:
        rel = m.group(1).lower()
    rel = {"têm": "tem"}.get(rel, rel)
    subject = strip_article(raw[: m.start()])
    obj = raw[m.end() :].strip()
    if not subject or not obj:
        return Reply("Não entendi o fato. Ex.: aprenda que Python é uma linguagem de programação", "ensinar")
    if text.norm(subject) in NAME_SUBJECTS and rel == "é":
        name = text.canon(obj)
        eid = brain.learn("usuário", "ensinou", f"meu nome é {name}", "usuario", 2.0)
        return Reply(f"Anotado: seu nome é {name}.", "ensinar", edge_ids=[eid] if eid else [])
    eid = brain.learn(subject, rel, obj, "usuario", 2.0)
    row = db.row("SELECT weight FROM edges WHERE id=?", (eid,))
    again = row and row["weight"] > 2.0
    body = f"{'Reforcei' if again else 'Anotado'}: {text.canon(subject)} {rel} {text.clip(obj, 160)}"
    # memória associativa: avisa se o fato novo contradiz algo que já sei
    found = set(memory.detect_contradictions(subject)) if eid else set()
    conflicts = [c for c in memory.list_contradictions("aberta", limit=200)
                 if c["id"] in found and f"edge:{eid}" in (c["a_ref"], c["b_ref"])]
    if conflicts:
        c = conflicts[0]
        other = c["b_text"] if c["a_ref"] == f"edge:{eid}" else c["a_text"]
        body += (f"\n⚠️ Isso contradiz o que eu já sabia: \"{other}\" (contradição #{c['id']}). "
                 f"Para decidir: resolva contradicao {c['id']} mantendo a|b")
    return Reply(body, "ensinar", edge_ids=[eid] if eid else [])


def h_treinar(c):
    t = c.get("t")
    topic = clip_topic(t) if t and text.norm(t) != "os agentes" else None
    result = agents.train(topic or None)
    return Reply(agents.render(result), "treinar", data={"debate": result}, sources=result.get("links", []))


def news_reply(query, intent="pesquisar"):
    items = research.news(query, 8)
    if not items:
        return Reply(f"Não achei notícias sobre '{query}' agora (ou estou sem internet).", intent)
    for n in items[:6]:
        db.save_knowledge("manchete", n["title"], text.norm(query), n.get("source") or "news")
    top = research.rank_news(query, items, 3)
    shown = research.rank_news(query, items, 5)
    lines = []
    d = brain.define(query)  # resumo curto: o que já sei do tema (ou o resumo da 1ª notícia, se distinto)
    if d:
        lines.append(text.clip_sentences(d[0], 220))
    else:
        outlets = {n["source"] for n in top if n["source"]}
        lead = text.strip_outlets(top[0].get("summary", ""), outlets)
        if lead and text.dedupe([top[0]["title"], lead]) == [top[0]["title"], lead]:
            lines.append(text.clip_sentences(lead, 220))
    lines += [f"• {n['title'].rstrip('.')}" + (f" — {n['source']}" if n["source"] else "") for n in top]
    links = [link(n["source"] or domain(n["link"]), n["link"], n["title"]) for n in shown]
    return Reply("\n".join(lines), intent, data={"news": shown}, sources=[x for x in links if x])


def h_pesquisar(c):
    q = clip_topic(c.get("t"))
    return news_reply(q) if q else Reply("Pesquisar o quê?", "pesquisar")


def h_noticias(c):
    q = clip_topic(c.get("t")) or context.city_name()
    if not q:
        return Reply(
            "Não sei sua cidade ainda. Diga 'minha cidade é <cidade>' ou permita a localização no navegador.",
            "noticias",
        )
    return news_reply(q, "noticias" if not c.get("t") else "pesquisar")


def h_anotar(c):
    nid = context.add_note(c.get("t"))
    return Reply(f"Nota #{nid} salva.", "nota")


def h_lembrar(c):
    body, due = timeparse.parse_when(c.get("t"), config.now())
    if not body:
        return Reply("Lembrar de quê? Ex.: lembre-me de ligar pro João amanhã às 9h", "lembrete")
    if due is None:
        return Reply(
            "Quando? Ex.: 'lembre-me de " + text.clip(body, 40) + " amanhã às 9h' ou 'em 30 minutos'.", "lembrete"
        )
    nid = context.add_reminder(body, due)
    return Reply(f"Lembrete #{nid} agendado: {body} — {context.when_label(due.isoformat())}", "lembrete")


def h_concluir(c):
    ok = context.finish_note(int(c.get("n")))
    return Reply("Concluído." if ok else "Não achei esse item aberto.", "nota")


def h_alias_set(c):
    p = paths.set_alias(c.get("n"), c.get("p"))
    if p is None:
        return Reply("Essa pasta não existe. Confira o caminho.", "alias")
    return Reply(f"Alias '{text.norm(c.get('n'))}' → {p}", "alias")


def h_alias_del(c):
    return Reply("Alias removido." if paths.remove_alias(c.get("n")) else "Esse alias não existe.", "alias")


def list_aliases():
    a = paths.aliases()
    if not a:
        return Reply("Sem aliases. Crie com: alias topy = ~/projetos/topy", "aliases")
    return Reply("Aliases:\n" + "\n".join(f"  {x['name']} → {x['path']}" for x in a), "aliases")


def h_localizacao(c):
    loc = context.set_location(c.get("t"))
    if not loc:
        return Reply("Não consegui localizar essa cidade agora.", "localizacao")
    return Reply(f"Localização padrão: {loc['name']}. Uso no clima e nas notícias locais.", "localizacao")


def h_localizacao_auto(c):
    context.clear_manual()
    loc = context.get_location()
    if loc["source"] == "padrão":
        return Reply(
            f"Cidade manual removida. Ainda não detectei sua localização (uso {loc['name']}). "
            "Permita a localização no navegador e recarregue a página.",
            "localizacao",
        )
    return Reply(f"Usando sua localização automática: {loc['name']}.", "localizacao")


HOME_FACT = re.compile(r"\b(?:moro|moramos|resido|mora|minha\s+(?:cidade|casa))\b", re.I)


def home_fact():
    """Fato que o usuário ensinou à mão sobre onde mora (ex.: 'aprenda que eu moro em Recife')."""
    for r in db.rows(
        "SELECT object FROM edges WHERE subject='usuario' AND relation='ensinou' ORDER BY updated_at DESC, id DESC"
    ):
        if HOME_FACT.search(r["object"]):
            return r["object"]
    return None


def h_onde_estou(c):
    loc = context.get_location()
    if loc["source"] == "manual":
        return Reply(f"Você me disse que sua cidade é {loc['name']}.", "localizacao")
    home = home_fact()
    if home:
        return Reply(f"Pelo que você me ensinou: {text.clip(home, 160).rstrip('.')}.", "localizacao")
    if loc["source"] in ("gps", "ip"):
        if not context.city_name():
            return Reply(
                f"Detectei sua posição ({loc['name']}), mas não consegui descobrir o nome da cidade. "
                "Diga 'minha cidade é <cidade>'.",
                "localizacao",
            )
        how = "pelo GPS do navegador" if loc["source"] == "gps" else "pelo seu IP (aproximado)"
        return Reply(f"Pela sua localização atual, você está em {loc['name']} ({how}).", "localizacao")
    return Reply(
        "Ainda não sei onde você está. Permita a localização no navegador ou diga 'minha cidade é <cidade>'. "
        f"Por enquanto uso {loc['name']} como padrão.",
        "localizacao",
    )


def h_hora_data(c):
    now = datetime.now()
    weekdays = ("segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira", "sábado", "domingo")
    months = ("janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro", "novembro", "dezembro")
    return Reply(
        f"Agora são {now:%H:%M}. Hoje é {weekdays[now.weekday()]}, {now.day} de {months[now.month - 1]} de {now.year}.",
        "hora_data",
    )


def h_briefing_hora(c):
    h, mi = int(c.get("h")), int(c.get("mi") or 0)
    if h > 23 or mi > 59:
        return Reply("Horário inválido.", "briefing")
    routines.schedule_briefing(f"{h:02d}:{mi:02d}")
    return Reply(f"Briefing diário agendado pras {h:02d}:{mi:02d}.", "briefing")


def h_clima(c):
    t = c.get("t")
    if t:
        loc = context.geocode(t)
        if not loc:
            return Reply(f"Não encontrei '{t}'.", "clima")
        return Reply(context.weather_text(context.weather(loc)), "clima")
    return Reply(context.weather_text(context.weather()), "clima")


def h_auditar(c):
    p, err = project(c.get("t"))
    if err:
        return err
    return Reply(ziptool.audit_text(p, ziptool.audit(p)), "auditar")


def h_unzip(c):
    raw = (c.path("t") or c.get("t") or "").strip().strip('"\'')
    archive = Path(raw).expanduser()
    if not archive.is_absolute():
        archive = (Path.cwd() / archive).resolve()
    try:
        result = ziptool.extract_zip(archive)
    except (OSError, ValueError, ziptool.zipfile.BadZipFile) as e:
        return Reply(f"Não consegui descompactar: {e}", "unzip")
    return Reply(f"ZIP extraído em: {result['folder']}\n{result['files']} arquivos, {actions.fmt_size(result['bytes'])} descompactados.", "unzip", data={"folder": result["folder"]})


def h_unzip_open(c):
    reply = h_unzip(c)
    if reply.intent != "unzip":
        return reply
    folder = (reply.data or {}).get("folder")
    if folder:
        try:
            actions.open_folder(folder)
            reply.text += "\nPasta aberta no Explorador de Arquivos."
        except actions.ActionError as e:
            reply.text += f"\nExtraí, mas não consegui abrir a pasta: {e}"
    return reply


def h_zip(c):
    p, err = project(c.get("t"))
    if err:
        return err
    report = ziptool.audit(p)
    if report["findings"]:
        r = Reply(
            ziptool.audit_text(p, report) + "\nO zip levaria esses arquivos. Compactar mesmo assim?",
            "zip",
        )
        return with_confirm(r, "zip", {"path": str(p)}, f"Compactar {p.name} mesmo com segredos no código")
    return Reply(zip_text(p), "zip")


def zip_text(p):
    z = ziptool.make_zip(p)
    return (
        f"Zip criado: {z['zip']}\n{z['files']} arquivos, {actions.fmt_size(z['bytes_in'])} → "
        f"{actions.fmt_size(z['bytes_out'])}. Ignorei node_modules, .venv, __pycache__, .git e .env."
    )


def h_git_status(c):
    p, err = project(c.get("t"))
    if err:
        return err
    return Reply(gittool.status_text(p.name, gittool.status(p)), "git")


def h_git_diff(c):
    p, err = project(c.get("t"))
    if err:
        return err
    return Reply(gittool.diff_text(p), "git")


COMMIT_RAW = re.compile(
    r"^\s*(?:git\s+)?(?:auto[\s-]*)?(?:commit|commitar|comite)(?:\s+local)?\s+(?P<t>[^:]+?)(?:\s*:\s*(?P<msg>.+))?\s*$",
    re.I | re.S,
)


def _commit_args(c):
    """Alvo e mensagem própria lidos da mensagem original (a normalização apaga o ':')."""
    m = COMMIT_RAW.match(c.msg)
    if m:
        return m.group("t").strip(), (m.group("msg") or "").strip()
    return c.get("t"), ""


def _first_remote(remotes):
    return "origin" if "origin" in remotes else next(iter(remotes))


def h_git_auto_commit(c):
    """Commit imediato com mensagem Conventional Commits gerada; depois pergunta sobre o push."""
    token, custom = _commit_args(c)
    p, err = project(token)
    if err:
        return err
    s = gittool.suggest_message(p)
    st, names = s["status"], [n for _, n in s["files"]]
    blocked = gittool.blocked_files(s["files"])
    if blocked:
        return Reply(
            f"Não commitei {p.name}: .env no commit ({', '.join(blocked)}). Coloque no .gitignore antes.", "git"
        )
    message = custom or s["full"]
    result = gittool.commit(p, message, push=False)
    head = f"Commit feito em {p.name} (branch {st['branch']}" + (f", {result['hash']}" if result.get("hash") else "") + "):"
    lines = [
        head,
        message.splitlines()[0],
        f"{len(names)} arquivo(s):",
        *[f"  {xy.strip() or '?'}  {n}" for xy, n in s["files"][:12]],
    ]
    if len(names) > 12:
        lines.append(f"  … e mais {len(names) - 12}")
    if not st["remotes"]:
        lines.append("Sem remote configurado: o commit ficou só local.")
        return Reply("\n".join(lines), "git")
    remote = _first_remote(st["remotes"])
    lines.append(
        f"\nQuer publicar agora (git push de {st['branch']} para {remote})? "
        "Responda 'sim' para enviar ou 'não' para manter só o commit local."
    )
    return with_confirm(
        Reply("\n".join(lines), "git"),
        "git_push",
        {"path": str(p), "name": p.name, "branch": st["branch"], "after_commit": True},
        f"Push de {st['branch']} em {p.name} ({remote})",
    )


def h_git_commit(c):
    if not c.get("local"):
        return h_git_auto_commit(c)
    token, custom = _commit_args(c)
    p, err = project(token)
    if err:
        return err
    s = gittool.suggest_message(p)
    message = custom or s["full"]
    names = [n for _, n in s["files"]]
    lines = [
        f"Repositório {p.name} (branch {s['status']['branch']}), {len(names)} arquivo(s):",
        *[f"  {xy.strip() or '?'}  {n}" for xy, n in s["files"][:12]],
        f"Mensagem {'(sua)' if custom else 'sugerida'}: {message.splitlines()[0]}",
    ]
    blocked = gittool.blocked_files(s["files"])
    if blocked:
        lines.append("Bloqueado: .env no commit (" + ", ".join(blocked) + "). Coloque no .gitignore antes.")
        return Reply("\n".join(lines), "git")
    lines.append("Vou rodar: git add -A, git commit (sem push).")
    label = f"Commit local em {p.name}: {message.splitlines()[0]}"
    return with_confirm(Reply("\n".join(lines), "git"), "git_commit", {"path": str(p), "message": message, "push": False}, label)


def h_git_push(c):
    p, err = project(c.get("t"))
    if err:
        return err
    st = gittool.status(p)
    if not st["remotes"]:
        return Reply("Sem remote configurado.", "git")
    return with_confirm(Reply(f"Dar push de {st['branch']} em {p.name}?", "git"), "git_push", {"path": str(p)}, f"Push em {p.name}")


def h_abrir_pasta(c):
    p, err = project(c.get("t"))
    if err:
        return err
    actions.open_folder(p)
    return Reply(f"Abrindo a pasta {p.name}.", "acao")


def h_abrir_vscode(c):
    p, err = project(c.get("t"))
    if err:
        return err
    actions.open_vscode(p)
    return Reply(f"Abrindo {p.name} no VS Code.", "acao")


def h_limpar_pycache(c):
    p, err = project(c.get("t"))
    if err:
        return err
    n, size = actions.pycache_preview(p)
    if n == 0:
        return Reply("Nenhum __pycache__ encontrado.", "acao")
    r = Reply(f"Achei {n} pasta(s) __pycache__ ({actions.fmt_size(size)}) em {p.name}. Apagar?", "acao")
    return with_confirm(r, "clean_pycache", {"path": str(p)}, f"Apagar {n} __pycache__ em {p.name}")


def h_disco(c):
    t = c.get("t")
    p = None
    if t:
        p, err = project(t)
        if err:
            return err
    return Reply(actions.disk_report(p), "disco")


def h_clipboard(c):
    return Reply(clipboard.analyze(clipboard.read_server()), "clipboard")


def h_limpar_ruido(c):
    r = brain.clean_noise()
    if not any(r.values()):
        return Reply("Nada pra limpar: o grafo já está sem ruído.", "limpeza")
    return Reply(
        f"Limpei {r['nodes']} nó(s), {r['edges']} relação(ões) e {r['knowledge']} item(ns) de conhecimento de ruído.",
        "limpeza",
    )


def _section_sentences(raw, existing, threshold=0.70):
    """Filtra frases com mais de 70% de sobreposição de palavras com seções anteriores."""
    kept = []
    signatures = [set(text.keywords(sentence)) for sentence in existing if sentence]
    for sentence in text.sentences(raw, min_len=12, max_len=500):
        sig = set(text.keywords(sentence))
        if not sig:
            continue
        if any(len(sig & old) / max(1, min(len(sig), len(old))) > threshold for old in signatures if old):
            continue
        kept.append(sentence)
        signatures.append(sig)
    return kept


def h_definir(c):
    term = strip_article(c.get("t"))
    key = text.norm(term)
    if key in SELF_TERMS:
        return variant("identidade")
    if key in CLIP_TERMS:
        term = clip_topic(term)
    d = brain.define(term)
    if not d:
        curated = understanding.definition(term)
        if curated:
            title, definition, url = curated
            sources = [link("fonte de referência", url, title)] if url else []
            return Reply(definition, "definir", sources=sources)

    studied = None
    if not d:
        try:
            rejected = []
            wiki = research.wikipedia(term, rejected)
            ddg = research.duckduckgo(term)
            web = [] if wiki else research.web(term)
            studied = study.study(term, {
                "wikipedia": wiki, "duckduckgo": ddg, "web": web,
                "rejected": rejected, "news": [], "rss": [],
            })
        except Exception:
            studied = {"ok": False}
        if studied.get("ok") and studied.get("definition"):
            d = (studied["definition"], [])

    if d:
        definition = text.dedupe_text(d[0])
        if definition:
            definition = definition[0].upper() + definition[1:]
        summary = text.dedupe_text((studied or {}).get("summary", ""))
        if not summary:
            row = db.row("SELECT text FROM knowledge WHERE kind='resumo' AND term=? COLLATE NOCASE", (term,))
            summary = text.dedupe_text(row["text"]) if row else ""
        facts = [f for f in brain.facts(term, limit=8, exclude_relations=("relaciona-se com",)) if f.get("source") == "usuario"]
        graph = " ".join(brain.fact_sentence(f) for f in facts)
        lines = [definition]
        used = text.sentences(definition, min_len=12, max_len=500)
        extra_parts = _section_sentences(summary, used)
        if extra_parts:
            extra = " ".join(extra_parts)
            lines.extend(["\nExplicação complementar", extra])
            used.extend(extra_parts)
        graph_parts = _section_sentences(graph, used)
        if graph_parts:
            lines.extend(["\nO que tenho registrado", " ".join(graph_parts)])
        sources = (studied or {}).get("links", []) + edge_links(d[1])
        if sources:
            lines.append("\nFontes")
            lines.extend(f"• {item.get('label', domain(item.get('url', '')))}: {item.get('url')}" for item in sources[:5] if item.get("url"))
        return Reply("\n".join(lines), "definir", edge_ids=d[1], sources=sources, data={"study": studied} if studied else None)

    return Reply(
        f"Ainda não tenho uma definição confiável de '{term}'. Posso pesquisar novamente ou você pode me ensinar: 'aprenda que {term} é ...'.",
        "definir_desconhecido",
    )


def _previous_topic():
    """Recupera o último assunto explicitamente apresentado pelo usuário nesta conversa."""
    for item in reversed(history.messages(limit=40)):
        if item.get("role") != "user":
            continue
        raw = text.fold(item.get("text", "")).strip()
        match = re.match(r"^(?:o que (?:e|sao)|oque e|que e|defina|conceito de)\s+(.+?)\??$", raw)
        if not match:
            match = re.match(r"^como funciona\s+(.+?)\??$", raw)
        if match:
            topic = strip_article(match.group(1)).strip(" ?!.,")
            if topic:
                return topic
    return None


def h_followup(msg):
    """Responde perguntas curtas usando o tópico explícito da conversa atual."""
    topic = _previous_topic()
    if not topic:
        return None
    folded = text.fold(msg)
    if re.search(r"\b(para que|pra que|qual a utilidade|qual e a funcao)\b", folded) and re.search(r"\b(ela|ele|isso|serve)\b", folded):
        answer = understanding.purpose(topic)
        if answer:
            return Reply(f"Sobre {topic}: {answer}", "pergunta_contextual")
        return Reply(f"Você está perguntando para que {topic} serve. Ainda não tenho informação confiável suficiente sobre esse uso; posso pesquisar ou aprender com uma explicação sua.", "pergunta_contextual")
    if re.search(r"\b(exemplo|exemplifique)\b", folded):
        answer = understanding.example(topic)
        if answer:
            return Reply(f"Exemplo prático de {topic}: {answer}", "exemplo_contextual")
        return Reply(f"Entendi que você quer um exemplo de {topic}, mas ainda não tenho um exemplo confiável registrado.", "exemplo_contextual")
    match = re.match(r"^(?:e\s+)?([\w+#.-]+)(?:\s*,?\s*(?:e|tambem))?\s*(?:e\s+)?(?:parecido|parecida|semelhante|similar)\??$", folded)
    if not match:
        match = re.match(r"^e\s+([\w+#.-]+)\s*,?\s*(?:e\s+)?(?:parecido|parecida|semelhante|similar)\??$", folded)
    if match:
        other = match.group(1)
        pair = {understanding.key(topic), understanding.key(other)}
        if pair == {"python", "go"}:
            return Reply(
                "Sim. Python e Go são linguagens de propósito geral e podem criar APIs e serviços de backend. "
                "A principal diferença é o foco e o modelo de execução: Python é interpretada (na implementação mais comum), "
                "tem sintaxe concisa e é muito usada em automação e dados; Go é compilada, tem tipagem estática e "
                "recursos de concorrência integrados, sendo comum em serviços e infraestrutura. "
                "Exemplo: ambas podem criar uma API HTTP; em Go é comum usar goroutines para tarefas concorrentes.",
                "comparar_contextual",
            )
        return Reply(f"Você quer comparar {topic} com {other}. Posso fazer isso, mas ainda não tenho dados suficientes para uma comparação confiável dos dois.", "comparar_contextual")
    return None


# ---------------------------------------------------------------- memória, raciocínio e laboratório

COG_COMMANDS = [
    ("conselho_decisoes", _rx(r"^(?:decisoes|historico\s+de\s+decisoes|decisoes\s+do\s+conselho)$")),
    ("conselho_memoria", _rx(r"^(?:memoria|memorias)\s+(?:do|da|de)\s+(?P<a>nexo|duvida|faisca|forja|eco)$")),
    ("conselho_segunda", _rx(r"^(?:segunda\s+analise|nova\s+analise|reanalise|refaca\s+a\s+analise)(?:\s+(?:da\s+)?(?:decisao\s+)?(?P<n>\d+))?$")),
    ("conselho", _rx(r"^(?:conselho\s+de\s+agentes|conselho|convoque\s+o\s+conselho|reuna\s+o\s+conselho)(?:\s+(?:sobre|para))?\s*(?P<t>[\s\S]*)$")),
    ("contradicao_resolver", _rx(r"^(?:resolva|resolver|resolve)\s+(?:a\s+)?contradicao\s+(?P<n>\d+)(?:\s+(?:mantendo|manter|fica|com)\s+(?:o\s+lado\s+)?(?P<k>a|b|auto))?$")),
    ("contradicoes", _rx(r"^(?:contradicoes|verifique\s+(?:as\s+)?contradicoes|verificar\s+contradicoes|conflitos(?:\s+na\s+memoria)?)(?:\s+(?:de|sobre|em|do|da)\s+(?P<t>.+))?$")),
    ("experimentar", _rx(r"^(?:experimente|experimentar|teste\s+(?:o|este|esse)\s+codigo|execute\s+(?:o|este|esse)\s+codigo|rode\s+(?:o|este|esse)\s+codigo)\s*(?P<t>[\s\S]+)$")),
    ("criar_codigo", _rx(r"^(?:crie|criar|gere|gerar|implemente|implementar|escreva|programe|sintetize)\s+(?:uma\s+|um\s+|a\s+|o\s+)?(?:funcao|codigo|programa|algoritmo|script|rotina)\b(?P<t>[\s\S]*)$")),
    ("laboratorio", _rx(r"^(?:experimentos|laboratorio|meus\s+experimentos|historico\s+do\s+laboratorio)$")),
    ("indicadores", _rx(r"^(?:indicadores(?:\s+cognitivos)?|status\s+cognitivo|estado\s+cognitivo|metricas\s+cognitivas)$")),
    ("historico_ops", _rx(r"^(?:historico\s+cognitivo|historico\s+de\s+operacoes|operacoes\s+cognitivas)$")),
    ("recuperar", _rx(r"^(?:recupere|relembre|recorde|o\s+que\s+voce\s+lembra\s+(?:sobre|de|do|da)|memorias?\s+(?:sobre|de)|lembrancas\s+(?:sobre|de))\s+(?P<t>.+)$")),
    ("associacoes", _rx(r"^(?:associacoes|conexoes)\s+(?:de|do|da|sobre)\s+(?P<t>.+)$")),
    ("relacionar", _rx(r"^(?:relacione|associe|conecte)\s+(?P<a>.+?)\s+(?:com|a|ao|e)\s+(?P<b>.+)$")),
    ("caminho", _rx(r"^(?:qual\s+(?:e\s+)?a\s+relacao\s+entre|como\s+se\s+relacionam)\s+(?P<a>.+?)\s+e\s+(?P<b>.+?)$")),
    ("ciclo", _rx(r"^(?:raciocine|raciocinar|pense|analise|resolva|investigue)(?:\s+(?:sobre|o\s+problema|a\s+questao|o\s+caso))?\s*(?P<t>[\s\S]+)$")),
]


def _split_code_tests(raw):
    """Separa código e testes: testes são linhas 'assert ...' no fim ou após uma linha '---'."""
    raw = (raw or "").strip().strip("`")
    raw = re.sub(r"^python\s*\n", "", raw)
    if "\n---" in raw:
        code, tests = raw.split("\n---", 1)
        return code.strip("\n") + "\n", [t for t in tests.splitlines() if t.strip()]
    lines = raw.splitlines()
    tests = []
    while lines and lines[-1].strip().startswith("assert "):
        tests.insert(0, lines.pop().strip())
    return "\n".join(lines) + "\n", tests


def c_ciclo(c):
    problem = c.get("t").strip(" :")
    if not problem:
        return Reply("Qual problema? Ex.: raciocine sobre devo usar python ou go para api", "ciclo")
    res = cognition.cycle(problem)
    board = res["board"]
    return Reply(cognition.render(res), "ciclo", data={"cycle": _cycle_payload(res)},
                 edge_ids=[int(e["ref"].split(":")[1]) for h in board["hypotheses"] if h["id"] == board.get("best")
                           for e in h["evidence"] if str(e.get("ref", "")).startswith("edge:")])


def _council_reply(d, intent):
    if d.get("repeated"):
        body = d["transcript"][0]["text"]
    else:
        q = d["quality"]
        head = f"🔁 Segunda análise da decisão #{d['second_of']}: " if d.get("second_of") else "🏛️ "
        body = (f"{head}Decisão #{d['id']}: {d['decision']}\nConfiança {d['confidence']:.0%} · qualidade {q['label']} ({q['score']:.2f}) · "
                f"{len([t for t in d['transcript'] if t['kind'] == 'pergunta'])} pergunta(s) entre os agentes")
        if d.get("second"):
            body += " · segunda análise " + ("melhorou" if d["second"]["melhorou"] else "não mudou o resultado")
    return Reply(body, intent, data={"council": d})


def c_conselho(c):
    problem = c.get("t").strip(" :")
    if not problem:
        return Reply("Qual problema? Ex.: conselho devo usar python ou go para api", "conselho")
    force = c.msg.lstrip().lower().startswith("conselho!")
    return _council_reply(council.convene(problem, force=force), "conselho")


def c_conselho_segunda(c):
    n = c.get("n")
    try:
        d = council.second_analysis(int(n) if n else None)
    except LookupError:
        return Reply("Ainda não há decisão do conselho para reanalisar. Use: conselho <problema>", "conselho")
    return _council_reply(d, "conselho")


def c_conselho_decisoes(c):
    items = council.decisions(10)
    if not items:
        return Reply("Nenhuma decisão do conselho ainda. Use: conselho <problema>", "conselho")
    mark = {1: " 👍", -1: " 👎", 0: ""}
    lines = ["Últimas decisões do conselho:"]
    for i in items:
        lines.append(f"  #{i['id']} {i['created_at'][5:16].replace('T', ' ')} · {text.clip(i['problem'], 50)} → {text.clip(i['decision'], 70)} "
                     f"(conf. {i['confidence']:.0%}, qualidade {i['quality']:.2f}{mark.get(i['feedback'], '')})")
    return Reply("\n".join(lines), "conselho", data={"decisions": items})


def c_conselho_memoria(c):
    p = council.profile(text.fold(c.get("a")))
    s = p["estatisticas"]
    lines = [f"🧠 {p['nome']} ({p['codename']}) · {p['funcao']}", f"Estratégia: {p['estrategia']}",
             "Traços: " + ", ".join(f"{k} {v:.2f}" for k, v in p["tracos"].items()),
             f"Debates: {s['debates']} · perguntas: {s['questions']} · acertos: {s['hits']} · erros: {s['misses']} · confiança: {p['confianca']:.0%}"]
    mem = [m for m in p["memoria"] if m["kind"] in ("posicao", "licao")][:5]
    if mem:
        lines.append("Lembranças recentes:")
        lines += [f"  • [{m['kind']}] {text.clip(m['topic'], 40)}: {text.clip(m['content'], 80)}" + (f" ({m['outcome']})" if m["outcome"] else "") for m in mem]
    else:
        lines.append("Ainda sem lembranças: convoque o conselho com 'conselho <problema>'.")
    return Reply("\n".join(lines), "conselho", data={"agent_profile": p})


def _cycle_payload(res):
    b = res["board"]
    return {
        "id": res["id"], "problem": res["problem"], "phases": res["phases"], "conclusion": res["conclusion"],
        "confidence": res["confidence"], "type": b["analysis"]["type"], "steps": b["steps"], "turns": b["turns"],
        "comparison": b.get("comparison", []), "justification": b.get("justification", []),
        "experiments": b["experiments"], "learned": res["learned"], "session_id": b.get("session_id"),
    }


def c_recuperar(c):
    q = c.get("t")
    res = memory.recall(q)
    if not res["items"]:
        return Reply(f"Não encontrei nada na memória sobre '{q}'. Tente 'estude sobre {q}' ou 'aprenda que ...'.", "memoria_recuperar",
                     data={"recall": res})
    lines = [f"Lembro disto sobre '{q}':"]
    for i in res["items"][:6]:
        lines.append(f"  • {text.clip(i['text'], 160)} [{i['type']} · {i['origin']} · confiab. {i['reliability']:.2f} · "
                     f"{', '.join(i['reasons']) or 'relevância'}]")
    if res["expansion"]:
        names = memory.adjacency()[1]
        lines.append("Associados: " + ", ".join(names.get(k, k) for k in res["expansion"][:5]) + ".")
    return Reply("\n".join(lines), "memoria_recuperar", data={"recall": res},
                 edge_ids=[i["id"] for i in res["items"] if i["type"] == "fato"])


def c_associacoes(c):
    t = c.get("t")
    items = memory.associations(t)
    if not items:
        return Reply(f"Não tenho associações para '{t}' no grafo.", "memoria_associacoes")
    lines = [f"Associações de {t} (ativação espalhada):"]
    for i in items[:8]:
        lines.append(f"  • {i['name']} — {i['activation']:.2f} (via {' → '.join(i['path_names'])})")
    return Reply("\n".join(lines), "memoria_associacoes", data={"associations": items})


def c_relacionar(c):
    a, b = c.get("a"), c.get("b")
    eid = memory.associate(a, b)
    if not eid:
        return Reply("Não consegui relacionar esses termos (parecem genéricos demais).", "memoria_relacionar")
    return Reply(f"Relacionei {text.canon(a)} ↔ {text.canon(b)} na memória.", "memoria_relacionar", edge_ids=[eid])


def c_caminho(c):
    a, b = c.get("a"), c.get("b")
    hops = memory.path(a, b)
    if hops is None:
        return Reply(f"Não encontrei ligação entre {a} e {b} no grafo.", "memoria_caminho")
    if not hops:
        return Reply(f"{a} e {b} são o mesmo conceito para mim.", "memoria_caminho")
    chain = " → ".join([hops[0]["from"]] + [f"({h['relation']}) {h['to']}" for h in hops])
    return Reply(f"Ligação entre {a} e {b}: {chain}", "memoria_caminho", data={"path": hops})


def c_contradicoes(c):
    t = c.get("t")
    memory.detect_contradictions(t or None)
    items = memory.list_contradictions("aberta")
    if t:
        key = brain.resolve(t) or text.norm(t)
        items = [i for i in items if i["subject"] == key]
    if not items:
        return Reply("Nenhuma contradição aberta na memória." if not t else f"Nenhuma contradição aberta sobre {t}.", "contradicoes")
    lines = [f"{len(items)} contradição(ões) aberta(s):"]
    for i in items[:10]:
        lines.append(f"  #{i['id']} [{i['kind']}] a) {i['a_text']} (confiab. {i['a_reliability']:.2f})  ×  "
                     f"b) {i['b_text']} (confiab. {i['b_reliability']:.2f}) → sugiro manter {i['suggestion']}")
    lines.append("Para decidir: resolva contradicao <n> mantendo a|b (ou sem lado, para manter o mais confiável).")
    return Reply("\n".join(lines), "contradicoes", data={"contradictions": items})


def c_contradicao_resolver(c):
    r = memory.resolve_contradiction(int(c.get("n")), c.get("k") or "auto")
    if not r:
        return Reply("Essa contradição não existe ou já foi resolvida.", "contradicoes")
    return Reply(f"Contradição #{r['id']} resolvida: mantive \"{r['text']}\" e enfraqueci o outro lado.", "contradicoes")


def c_experimentar(c):
    code, tests = _split_code_tests(c.get("t"))
    if not code.strip():
        return Reply("Envie o código (e, opcionalmente, linhas 'assert ...' como testes).", "laboratorio")
    res = lab.experiment(code, tests)
    return Reply(lab.render(res), "laboratorio", data={"experiment": res})


def c_criar_codigo(c):
    res = lab.create(c.msg)
    return Reply(lab.render(res), "laboratorio", data={"experiment": res})


def c_laboratorio(c):
    items = lab.list_experiments(10)
    if not items:
        return Reply("Nenhum experimento ainda. Ex.: crie uma função f(2)=4, f(3)=9", "laboratorio")
    lines = ["Últimos experimentos:"]
    lines += [f"  #{e['id']} {e['title']} — {e['status']} ({e['passed']}/{e['total']}) · {e['duration_ms']} ms" for e in items]
    learned = [s for s in lab.strategies() if s["successes"]]
    if learned:
        lines.append("Correções aprendidas: " + ", ".join(f"{s['error_type']}→{s['strategy']} ({s['successes']}✓/{s['failures']}✗)" for s in learned[:6]))
    return Reply("\n".join(lines), "laboratorio", data={"experiments": items})


def c_indicadores(c):
    i = oplog.indicators()
    m, r, l, cy = i["memoria"], i["raciocinio"], i["laboratorio"], i["ciclo"]
    return Reply(
        f"Memória: {m['conceitos']} conceitos, {m['relacoes']} relações, {m['experiencias']} experiências "
        f"(confiab. média {m['confiabilidade_media']:.2f}), {m['contradicoes_abertas']} contradição(ões) aberta(s).\n"
        f"Raciocínio: {r['sessoes']} sessão(ões), confiança média {r['confianca_media']:.0%}.\n"
        f"Laboratório: {l['experimentos']} experimento(s), {l['taxa_sucesso']:.0%} validados, {l['corrigidos']} corrigido(s) "
        f"automaticamente, {l['estrategias_aprendidas']} estratégia(s) aprendida(s).\n"
        f"Ciclos: {cy['execucoes']}, confiança média {cy['confianca_media']:.0%}.",
        "indicadores", data={"indicators": i},
    )


def c_historico_ops(c):
    ops = oplog.history(limit=15)
    if not ops:
        return Reply("Nenhuma operação cognitiva registrada ainda.", "historico_ops")
    lines = ["Últimas operações:"]
    lines += [f"  {o['created_at'][11:16]} [{o['module']}] {o['action']}: {o['summary']} ({o['duration_ms']} ms{', ' + o['status'] if o['status'] != 'ok' else ''})" for o in ops]
    return Reply("\n".join(lines), "historico_ops", data={"operations": ops})


def cognitive_route(f, msg):
    """Comandos da memória associativa, raciocínio e laboratório (antes do cálculo e do classificador)."""
    for name, rx in COG_COMMANDS:
        m = rx.match(f)
        if m:
            return globals()["c_" + name](Cmd(msg, m))
    # 'crie f(2)=4, f(3)=9': exemplos sem a palavra função
    if re.match(r"^(?:crie|gere|sintetize|descubra)\b", f) and synth.parse_examples(msg)[1]:
        return c_criar_codigo(Cmd(msg, re.match("", "")))
    return None


HANDLERS = {
    name: globals()["h_" + name]
    for name in {n for n, _ in COMMANDS}
    if "h_" + name in globals()
}


SLASH_GRAPH = {"generate-graph", "generate_graph", "generategraph", "gerar-grafo", "gerar_grafo", "grafo", "graph"}
SLASH_RX = re.compile(r"^\s*/(?P<name>[A-Za-z][\w-]*)(?:\s+(?P<rest>.*))?$", re.S)
GRAPH_USAGE = (
    "/generate-graph lê um assunto, um texto ou um documento, pesquisa a fundo e devolve um grafo interativo (arquivo .html).\n"
    "• Assunto: /generate-graph energia solar\n"
    "• Texto: /generate-graph seguido do texto colado\n"
    "• Documento: clique em 📎 (ou arraste o arquivo pra cá), ou /generate-graph ~/Documentos/relatorio.pdf\n"
    "Aceito " + ", ".join(graphgen.SUPPORTED) + "."
)


def parse_slash(msg):
    """('generate-graph', 'resto') se a mensagem é um comando /generate-graph; senão None."""
    m = SLASH_RX.match(msg or "")
    if not m or m["name"].lower() not in SLASH_GRAPH:
        return None
    return m["name"].lower(), (m["rest"] or "").strip()


def graph_reply(result):
    kinds = {"assunto": "do assunto", "texto": "do texto", "documento": "do documento"}
    lines = [
        f"Pronto! Gerei o grafo {kinds.get(result['kind'], '')} «{result['title']}»: "
        f"{text.plural(result['nodes'], 'conceito', 'conceitos')} e {text.plural(result['edges'], 'relação', 'relações')}."
    ]
    if result["top"]:
        lines.append("Conceitos principais: " + ", ".join(result["top"]) + ".")
    if result["sources"]:
        lines.append(f"Pesquisei {text.plural(len(result['sources']), 'fonte', 'fontes')} na web.")
    elif result["kind"] == "assunto":
        lines.append("Não consegui fontes online agora; montei com o que o Topy já sabia.")
    lines += result["notes"]
    lines.append("O arquivo abre no navegador: dá pra arrastar os nós, buscar conceitos e exportar PNG/JSON.")
    lines.append("Quer que eu salve esse arquivo em alguma pasta?")
    label = "Salvar o grafo numa pasta?"
    r = Reply(
        "\n".join(lines),
        "grafo",
        sources=result["sources"],
        data={"graph_file": {"name": result["file"], "url": "/api/graph/file/" + result["file"], "nodes": result["nodes"], "edges": result["edges"]}},
    )
    token = pending.create("graph_save_ask", {"file": result["file"], "title": result["title"]}, label, minutes=30)
    r.pending = {"token": token, "label": label, "yes": "Sim, salvar", "no": "Não"}
    return r


def h_generate_graph(rest):
    if not rest:
        return Reply(GRAPH_USAGE, "grafo")
    if graphgen.looks_like_file(rest):
        return graph_reply(graphgen.from_path(rest))
    if graphgen.looks_like_path(rest) and "\n" not in rest and len(rest) < 300:
        return Reply(f"Não achei o arquivo '{paths.clean(rest)}'. Confira o caminho ou envie pelo botão 📎.", "grafo")
    if "\n" in rest or len(rest) > 160:
        return graph_reply(graphgen.from_text(rest))
    return graph_reply(graphgen.from_subject(rest))


def graph_folder_answer(p, msg):
    name = p["payload"]["file"]
    if graphgen.file_path(name) is None:
        pending.drop(p["token"])
        return Reply("O arquivo desse grafo não existe mais. Gere de novo com /generate-graph.", "grafo")
    try:
        folder, created = graphgen.resolve_folder(msg)
        if folder is None:
            return Reply(
                f"Não achei a pasta '{graphgen.clean_folder_input(msg)}'. Mande o caminho completo (ex.: ~/Documentos), "
                "um atalho (Downloads, Desktop) ou o apelido de um projeto — ou diga 'cancela'.",
                "grafo",
            )
        dest = graphgen.save_copy(name, folder)
    except graphgen.GraphError as e:
        return Reply(f"Não salvei: {e} Mande outra pasta ou diga 'cancela'.", "grafo")
    pending.drop(p["token"])
    extra = " (criei a pasta)" if created else ""
    return Reply(f"Salvei o grafo{extra} em:\n{dest}", "grafo", data={"saved_path": str(dest)})


def execute(p):
    kind, d = p["kind"], p["payload"]
    if kind == "graph_save_ask":
        pending.create("graph_folder", d, "Pasta para salvar o grafo", minutes=30)
        return Reply(
            "Em qual pasta? Mande o caminho (ex.: ~/Documentos ou C:\\Users\\voce\\Desktop), um atalho como Downloads "
            "ou o apelido de um projeto. Se mudar de ideia, diga 'cancela'.",
            "grafo",
        )
    if kind == "graph_folder":  # um "sim" solto não escolhe a pasta
        pending.create("graph_folder", d, "Pasta para salvar o grafo", minutes=30)
        return Reply("Preciso do caminho da pasta (ex.: ~/Documentos, Downloads ou o apelido de um projeto).", "grafo")
    if kind == "git_commit":
        r = gittool.commit(d["path"], d["message"], d["push"])
        out = f"Commit feito: {d['message']}"
        if d["push"]:
            out += "\nPush: " + ("ok." if r["pushed"] else f"não concluído. {r['push_output']}")
        return Reply(out, "git")
    if kind == "git_push":
        name = d.get("name") or Path(d["path"]).name
        try:
            out = gittool.push(d["path"])
        except (gittool.GitError, subprocess.SubprocessError) as e:
            tail = " O commit continua salvo localmente." if d.get("after_commit") else ""
            return Reply(f"Push não concluído em {name}: {e}.{tail}", "git")
        branch = f" ({d['branch']})" if d.get("branch") else ""
        return Reply(f"Push feito em {name}{branch}: {out}", "git")
    if kind == "zip":
        return Reply(zip_text(d["path"]), "zip")
    if kind == "clean_pycache":
        n, size = actions.clean_pycache(d["path"])
        return Reply(f"Apaguei {n} pasta(s) __pycache__ e liberei {actions.fmt_size(size)}.", "acao")
    if kind == "kill_process":
        return Reply(system_tools.kill_process(d["pid"], d["name"]), "sistema")
    if kind == "organize_downloads":
        moved, skipped = system_tools.organize_downloads(d["root"], d["plan"])
        msg = f"Organização concluída: movi {len(moved)} arquivo(s)."
        if skipped: msg += f"\nIgnorei {len(skipped)} arquivo(s) que mudaram desde a prévia."
        return Reply(msg, "sistema")
    return Reply("Ação desconhecida.", "erro")


def confirm(token=None, accept=True):
    p = pending.take(token)
    if not p:
        return Reply("Não há nada pendente pra confirmar.", "confirmacao")
    if not accept:
        if p["kind"] in ("graph_save_ask", "graph_folder"):
            return Reply("Beleza, não salvei. O grafo continua disponível pra baixar na conversa.", "confirmacao")
        if p["kind"] == "git_push" and p["payload"].get("after_commit"):
            name = p["payload"].get("name") or Path(p["payload"]["path"]).name
            return Reply(
                f"Beleza, não publiquei. O commit ficou só local em {name}; quando quiser enviar: push {name}.",
                "confirmacao",
            )
        return Reply("Cancelado.", "confirmacao")
    return execute(p)


def wants_news(msg):
    f = text.fold(msg)
    toks = set(text.words(msg))
    if toks & FIN_TECH or any(p in f for p in FIN_PHRASES):
        return True
    return any(t in TICKERS for t in re.findall(r"\b[A-Z]{2,5}\b", msg)) or bool(B3.search(msg))


def has_news_word(msg):
    return bool(set(text.words(msg)) & NEWS_WORDS)


def news_query(msg):
    m = re.search(r"(?i)not[ií]cias?\s+(?:sobre|de|do|da|dos|das)\s+(.+)$", msg)
    return text.canon(m.group(1)) if m else text.canon(msg)


def stats_reply():
    s = brain.stats()
    lines = [f"Conheço {s['nodes']} conceitos e {s['edges']} relações."]
    if s["top"]:
        lines.append("Mais fortes:")
        lines += [f"  • {t['text']} (peso {t['weight']:.1f})" for t in s["top"][:5]]
    return Reply("\n".join(lines), "conhecimento")


def list_notes_reply():
    n = context.list_notes()
    return Reply(
        "Notas:\n" + "\n".join(f"  #{x['id']} {x['text']}" for x in n) if n else "Sem notas.", "notas"
    )


def list_reminders_reply():
    n = context.list_reminders()
    return Reply(
        "Lembretes:\n" + "\n".join(f"  #{x['id']} {context.when_label(x['due_at'])} — {x['text']}" for x in n)
        if n
        else "Sem lembretes pendentes.",
        "lembretes",
    )


def repos_reply():
    d = routines.dirty_repos()
    if not d:
        return Reply("Nenhum repositório cadastrado com mudanças pendentes.", "repos")
    return Reply("Repos com mudanças:\n" + "\n".join(f"  {n}: {c} arquivo(s)" for n, c in d), "repos")


def direct(intent):
    if intent == "ajuda":
        r = variant("ajuda")
        r.data = {"help": replies.HELP_CATEGORIES}
        return r
    if intent in replies.VARIANTS:
        return variant(intent)
    table = {
        "clima": lambda: Reply(context.weather_text(context.weather()), "clima"),
        "briefing": lambda: Reply(routines.briefing_text(), "briefing"),
        "disco": lambda: Reply(actions.disk_report(), "disco"),
        "clipboard": lambda: Reply(clipboard.analyze(clipboard.read_server()), "clipboard"),
        "notas": list_notes_reply,
        "lembretes": list_reminders_reply,
        "treinar": lambda: h_treinar(Cmd("", re.match("", ""))),
        "aliases": list_aliases,
        "repos": repos_reply,
        "conhecimento": stats_reply,
    }
    fn = table.get(intent)
    return fn() if fn else variant("desconhecido")


def fallback(msg):
    explicit = has_news_word(msg)
    hits = brain.search(msg, k=2, min_score=0.35)
    strong = bool(hits and hits[0]["score"] >= 0.6)
    if explicit or (wants_news(msg) and not strong):
        return news_reply(news_query(msg), "noticias")
    # Perguntas em linguagem natural não devem virar frases aleatórias do grafo.
    # Se nenhuma intenção foi reconhecida, peça esclarecimento em vez de fabricar contexto.
    normalized = text.norm(msg)
    question_starts = ("como ", "qual ", "quais ", "quem ", "onde ", "aonde ", "por que ", "porque ", "o que ", "oq ", "explique ", "descreva ", "qual a diferenca")
    if normalized.endswith("?") or normalized.startswith(question_starts):
        suggestion = classifier.closest_help(msg)
        return Reply(
            "Não consegui identificar exatamente o que você quer saber. Pode reformular ou dar um pouco mais de contexto? "
            "Se você queria ver os comandos disponíveis, tente '" + suggestion + "'. "
            "Prefiro pedir esclarecimento a montar uma resposta com relações do grafo que talvez não tenham relação com sua pergunta.",
            "esclarecimento",
        )
    if hits:
        body = " ".join(brain.fact_sentence(h) for h in hits)
        ids = [h["id"] for h in hits]
        return Reply(text.clip_sentences(body, 420), "memoria", edge_ids=ids, sources=edge_links(ids))
    return variant("desconhecido")


def normalize_route_input(message):
    """Normaliza antes de qualquer roteamento: minúsculas, sem acentos e pontuação."""
    folded = text.fold(message or "").lower()
    # Substitui pontuação por espaços sem alterar posições: os grupos do regex
    # continuam apontando para os mesmos trechos da mensagem original.
    folded = re.sub(r"[^a-z0-9\s]", " ", folded)
    return folded.strip()


def route(msg):
    if not msg:
        return variant("vazio")
    slash = parse_slash(msg)
    if slash:
        return h_generate_graph(slash[1])
    waiting = pending.latest("graph_folder")
    if waiting and graphgen.looks_like_folder_answer(msg):
        return graph_folder_answer(waiting, msg)
    f = normalize_route_input(msg)
    cog = cognitive_route(f, msg)
    if cog is not None:
        return cog
    result = understanding.calculate(msg)
    if result is not None:
        return Reply(f"Você terá {result}.", "calculo")
    if pending.has_any():
        if YES.match(f):
            return confirm(None, True)
        if NO.match(f):
            return confirm(None, False)
    contextual = h_followup(f)
    if contextual:
        return contextual
    for name, rx in COMMANDS:
        m = rx.match(f)
        if m and name in HANDLERS:
            return HANDLERS[name](Cmd(msg, m))
    cls = classifier.classify(f)
    if cls and cls["score"] < 0.85 and (wants_news(msg) or has_news_word(msg)):
        cls = None
    if cls and cls["intent"] == "identidade" and NAME_HINT.search(f):
        return h_nome_usuario(Cmd(msg, re.match("", "")))
    if cls:
        r = direct(cls["intent"])
        r.example_id = cls["example_id"]
        return r
    return fallback(msg)


def safe_route(msg):
    try:
        return route(msg)
    except gittool.GitError as e:
        return Reply(f"Git: {e}", "erro")
    except subprocess.TimeoutExpired:
        return Reply("O git demorou demais e foi interrompido. Tente de novo.", "erro")
    except actions.ActionError as e:
        return Reply(f"Não fiz: {e}", "erro")
    except system_tools.SystemToolError as e:
        return Reply(f"Não fiz: {e}", "erro")
    except graphgen.GraphError as e:
        return Reply(f"Não deu pra gerar o grafo: {e}", "erro")
    except Exception as e:
        return Reply(f"Deu erro interno ({type(e).__name__}). Tente de outro jeito.", "erro")


def finalize(query, reply):
    cur = db.run(
        "INSERT INTO replies(query,intent,text,variant_id,example_id,edge_ids,created_at) VALUES(?,?,?,?,?,?,?)",
        (
            query,
            reply.intent,
            reply.text,
            reply.variant_id,
            reply.example_id,
            json.dumps(reply.edge_ids),
            db.stamp(),
        ),
    )
    return {
        "id": cur.lastrowid,
        "text": reply.text,
        "intent": reply.intent,
        "pending": reply.pending,
        "data": reply.data,
        "sources": reply.sources,
    }


def handle(message):
    msg = (message or "").strip()
    return finalize(msg, safe_route(msg))


def handle_confirm(token, accept):
    try:
        reply = confirm(token, accept)
    except (gittool.GitError, actions.ActionError, system_tools.SystemToolError) as e:
        reply = Reply(f"Não fiz: {e}", "erro")
    except subprocess.TimeoutExpired:
        reply = Reply("O git demorou demais e foi interrompido. Tente de novo.", "erro")
    return finalize("confirmação", reply)


def handle_graph_upload(name, data, subject=""):
    """Documento enviado pelo botão 📎: lê, pesquisa e devolve o grafo."""
    try:
        reply = graph_reply(graphgen.from_document(name, data, subject))
    except graphgen.GraphError as e:
        reply = Reply(f"Não deu pra gerar o grafo: {e}", "erro")
    except Exception as e:
        reply = Reply(f"Deu erro interno ({type(e).__name__}). Tente de outro jeito.", "erro")
    return finalize(f"📎 {name}", reply)


def handle_clipboard(raw):
    text_in = raw if raw else clipboard.read_server()
    return finalize("clipboard", Reply(clipboard.analyze(text_in), "clipboard"))


def bootstrap():
    db.init()
    classifier.seed()
    replies.seed()
