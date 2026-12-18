"""Sala de Conversa dos Agentes (sem LLM).

Os cinco agentes conversam sobre um tema de forma lenta e visível, em três etapas:

1. **Pesquisa** — cada agente consulta fontes diferentes, de acordo com a sua personalidade:
   Nexo (Wikipedia, DuckDuckGo e grafo local), Dúvida (críticas, limitações e polêmicas),
   Faísca (conexões, conceitos relacionados e notícias), Forja (guias e usos práticos) e
   Eco (panorama geral e manchetes). As buscas rodam em paralelo e cada agente fala só
   depois de "ler" o que encontrou.
2. **Discussão** — as falas respondem umas às outras: a Dúvida confere se cada afirmação tem
   segunda fonte e contesta as que não têm; quem foi contestado faz uma nova pesquisa dirigida
   e responde com o que achou (ou admite que não achou); Nexo pesa a crítica com dados; Forja
   pergunta se dá para aplicar; Faísca liga com conceitos vizinhos.
3. **Fechamento** — Eco sintetiza o consenso (pontos confirmados por 2+ fontes independentes),
   o que ficou em aberto e a confiança, e o que foi aprendido entra no grafo de conhecimento.

Nada é sorteado no conteúdo: afirmações, fontes e links vêm das buscas; só a redação das
falas varia (modelos de frase por personalidade). Tudo é emitido como eventos em sequência,
com pausas proporcionais ao tamanho de cada fala (`pace` ajusta a velocidade).
"""

import json
import random
import re
import threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

from . import agents, db, research, study, text

ORDER = ("nexo", "duvida", "faisca", "forja", "eco")
NAMES = {p["id"]: p["nome"] for p in agents.PERSONAS}
PAPEL = {p["id"]: p["papel"] for p in agents.PERSONAS}
MAX_PACE = 3.0
MAX_FOLLOWUPS = 2
CLAIM_MAX = 200

PLAN = {
    "nexo": ["Wikipedia (pt)", "DuckDuckGo", "grafo de conhecimento"],
    "duvida": ["críticas e limitações na web", "notícias polêmicas"],
    "faisca": ["conceitos relacionados", "notícias recentes"],
    "forja": ["guias e tutoriais", "notícias de como fazer"],
    "eco": ["panorama na web", "manchetes recentes"],
}

CRIT = re.compile(
    r"\b(critic\w*|limitac\w*|problem\w*|risc\w*|polemic\w*|desvantag\w*|falh\w*|vulnerab\w*|"
    r"controvers\w*|crise|proibid\w*|insegur\w*|cuidado|erro\w*)\b"
)
PRAT = re.compile(
    r"\b(como|passo|usar|uso|usa|instal\w*|configur\w*|exemplo\w*|tutorial|guia|dica\w*|aprend\w*|"
    r"aplic\w*|implement\w*|comec\w*)\b"
)
NEG = re.compile(r"\b(nao|nunca|sem|nenhum\w*|jamais)\b")
NUM = re.compile(r"\d+(?:[.,]\d+)?")

# ----------------------------------------------------------------------------- vozes
# Cada agente fala do seu jeito. Os modelos só usam os campos de SLOTS; o conteúdo vem das buscas.
SLOTS = {
    "topic", "claim", "fonte", "fonte_c", "fonte2", "src", "extra", "dado", "alvo", "alvo_claim",
    "conc", "conc2", "resumo", "snip", "dom",
}

VOICE = {
    "nexo": {
        "achado": [
            "Olha, começo pelos dados. {fonte_c}: {claim}{extra}",
            "Então, a base primeiro: {claim} ({src}){extra}",
            "Tipo, o que eu consigo ancorar em fonte: {claim} ({src}){extra}",
        ],
        "extra": [" E tem um dado concreto: {dado}"],
        "vazio": [
            "Fui atrás de dados sobre {topic} e voltei quase de mãos vazias: nenhuma fonte relevante respondeu agora. "
            "Registro como lacuna, não como fato.",
        ],
        "responde_critica": [
            "{alvo}, sobre «{alvo_claim}»: procede em parte. Pelos dados: {claim} Peso isso ao lado da crítica, não no lugar dela.",
            "Olha, {alvo}, anotei a crítica («{alvo_claim}»). O que eu tenho pra balancear: {claim}",
        ],
        "responde_sem_critica": [
            "{alvo}, procurei contraponto no que eu tenho e não achei. Isso não prova que não exista, "
            "mas pelos dados a base se sustenta: {claim}",
        ],
        "resposta_ok": [
            "Então, fui conferir: {dom} traz algo compatível: {snip} Agora são dois pontos independentes, {alvo}.",
        ],
        "resposta_sem": [
            "Procurei uma segunda fonte pra isso, {alvo}, e não achei. Fica como dado de fonte única, "
            "com a etiqueta que isso merece.",
        ],
    },
    "duvida": {
        "achado": [
            "Pô, alguém tem que perguntar o que pode dar errado. {fonte_c}: {claim}",
            "Na moral, olhando o outro lado: {claim} ({src})",
            "Olha, antes de empolgar: {claim} ({src})",
        ],
        "achado_sem_critica": [
            "Procurei críticas e limitações de {topic} e só achei material genérico: {claim} ({src}) "
            "Ausência de crítica não é prova de que esteja tudo bem, hein.",
        ],
        "vazio": [
            "Procurei crítica e contraponto sobre {topic} e não veio nada utilizável. Desconfio do silêncio, "
            "mas também não posso inventar problema.",
        ],
        "contesta": [
            "Calma, {alvo}. {alvo_claim} Isso veio só de {fonte}; uma fonte não basta. Vai atrás de uma segunda?",
            "{alvo}, na moral: de onde mais isso vem? Só vi em {fonte}: {alvo_claim}",
        ],
        "corrobora": [
            "Conferi o que {alvo} trouxe: {alvo_claim} Bate com o que apareceu em {fonte2}. Esse eu deixo passar.",
        ],
        "veredito_ok": [
            "Pô, tá, agora são duas fontes ({fonte} e {fonte2}). Esse ponto eu aceito.",
        ],
        "veredito_sem": [
            "Então fica como hipótese. Não entra na conclusão enquanto não tiver segunda fonte.",
        ],
        "fecho": [
            "Minha ressalva final: {resumo} O resto eu aceito com a confiança que as fontes permitem.",
        ],
        "fecho_limpo": [
            "Não sobrou ressalva forte. Tentei derrubar os pontos e eles se sustentaram, pelo menos por ora.",
        ],
    },
    "faisca": {
        "achado": [
            "Massa, olha o que apareceu! {claim} ({src}){extra}",
            "Show, achei uma pista: {claim} ({src}){extra}",
            "Bora, isso é interessante: {claim} ({src}){extra}",
        ],
        "extra": [" Isso liga {topic} a {conc} e a {conc2}."],
        "vazio": [
            "Procurei conexões e notícias de {topic} e veio pouca coisa. Bora estudar mais depois pra encher o grafo?",
        ],
        "resposta_ok": [
            "Show, achei! {dom} também fala disso: {snip} Já são duas fontes, {alvo}.",
        ],
        "resposta_sem": [
            "Procurei de novo e não consegui uma segunda fonte, {alvo}. Então é hipótese mesmo, "
            "mas é uma hipótese interessante.",
        ],
        "conexao": [
            "Bora, {alvo}: isso casa com {conc}. Tem uma pista recente: {claim} E se a gente juntar com {conc2}, "
            "aparece um caminho novo.",
        ],
        "conexao_curta": [
            "Bora, {alvo}: eu ligaria {topic} a {conc}. Ainda é só uma conexão, mas abre porta.",
        ],
    },
    "forja": {
        "achado": [
            "Beleza, pé no chão: o que dá pra fazer com {topic}? {claim} ({src})",
            "De boa, o lado prático: {claim} ({src})",
        ],
        "vazio": [
            "Procurei material prático sobre {topic} (guia, tutorial, exemplo) e nada utilizável veio agora. "
            "Sem passo concreto pra propor ainda.",
        ],
        "pergunta": [
            "Bonito, {alvo}, mas dá pra aplicar? Do que eu achei: {claim} ({src}) Como isso vira teste?",
        ],
        "pergunta_vazia": [
            "Bonito, {alvo}, mas dá pra aplicar? Não achei exemplo prático, então preciso de ajuda pra testar isso.",
        ],
        "plano": [
            "De boa, proponho um experimento pequeno: 1) começar pelo que {src} descreve; 2) medir o resultado e "
            "anotar no grafo; 3) conferir com {conc}. Se falhar, a hipótese cai.",
        ],
        "plano_curto": [
            "De boa, proponho um experimento pequeno: 1) escolher um caso simples de {topic}; 2) medir o resultado; "
            "3) anotar no grafo. Se falhar, a hipótese cai.",
        ],
        "resposta_ok": [
            "Beleza, conferi: {dom} diz algo compatível: {snip} Duas fontes agora, {alvo}.",
        ],
        "resposta_sem": [
            "Fui atrás de uma segunda fonte, {alvo}, e não achei. Sem isso eu não aplicaria com segurança.",
        ],
    },
    "eco": {
        "achado": [
            "Então, ouvi os quatro ângulos: dados, crítica, conexões e prática. Do meu lado, o panorama: "
            "{claim} ({src}){extra}",
        ],
        "extra": [" E pra atualidade: {dado}"],
        "vazio": [
            "Ouvi os quatro ângulos. Do meu lado, o panorama geral de {topic} não trouxe nada novo agora.",
        ],
        "resposta_ok": [
            "Beleza, conferi: {dom} traz algo compatível: {snip} Dois pontos agora, {alvo}.",
        ],
        "resposta_sem": [
            "Procurei uma segunda fonte, {alvo}, e não achei. Entra na síntese como pendência.",
        ],
        "fecho": [
            "Então, fechando a rodada. {resumo}",
            "Show, resumindo tudo: {resumo}",
        ],
        "fecho_vazio": [
            "Fechando: não consegui fontes suficientes sobre {topic} pra concluir nada. "
            "Diga 'estude sobre {topic}' e tentamos de novo com mais material.",
        ],
    },
}


class _Voice:
    """Escolhe um modelo de frase por personalidade, evitando repetir o mesmo modelo."""

    def __init__(self, rng):
        self.rng = rng
        self.used = set()

    def say(self, agent, key, **slots):
        pool = VOICE[agent][key]
        fresh = [t for t in pool if (agent, key, t) not in self.used] or pool
        t = self.rng.choice(fresh)
        self.used.add((agent, key, t))
        out = t.format_map(defaultdict(str, slots)).strip()
        return out[0].upper() + out[1:] if out else out


# ----------------------------------------------------------------------------- utilidades de texto
def _short(s, n=CLAIM_MAX):
    s = " ".join((s or "").split())
    return text.clip_sentences(s, n, strict=True) or text.clip(s, n)


def _stem(w):
    return w if len(w) <= 5 else w[:5]


def _sig(s, skip=frozenset()):
    return {k for k in (_stem(w) for w in text.keywords(s)) if k not in skip}


def _agree(a, b, skip=frozenset()):
    """Duas afirmações tratam do mesmo ponto (ignorando as palavras do próprio tema)."""
    sa, sb = _sig(a, skip), _sig(b, skip)
    if not sa or not sb:
        return False
    inter = len(sa & sb)
    return inter >= 3 or (inter >= 2 and inter / min(len(sa), len(sb)) >= 0.34)


def _conflict(a, b, skip=frozenset()):
    """Mesmo ponto, mas um nega e o outro não, ou os números não coincidem."""
    sa, sb = _sig(a, skip), _sig(b, skip)
    if len(sa & sb) < 3:
        return False
    fa, fb = text.fold(a), text.fold(b)
    if bool(NEG.search(fa)) != bool(NEG.search(fb)):
        return True
    na, nb = set(NUM.findall(fa)), set(NUM.findall(fb))
    return bool(na and nb and not (na & nb))


def _fonte(c):
    src = c["src"]
    if src == "pt.wikipedia.org":
        return "na Wikipedia"
    if src == "grafo local":
        return "no grafo local"
    if src == "duckduckgo.com":
        return "no DuckDuckGo"
    if c["kind"] == "noticia":
        return f"numa notícia de {src}" if src and src != "notícia" else "numa notícia"
    return f"em {src}"


def _concept(name):
    """Nome de conceito no meio da frase: 'Painel fotovoltaico' vira minúsculo; 'Django' e 'Apache Kafka' ficam."""
    parts = name.split()
    return name[:1].lower() + name[1:] if len(parts) > 1 and parts[1][:1].islower() else name


def _cap(s):
    return s[:1].upper() + s[1:]


def _claim(agent, kind, body, src, url="", title=""):
    body = _short(body)
    if len(body) < 20:
        return None
    return {"agent": agent, "kind": kind, "text": body, "src": src or "web", "url": url or "",
            "title": title or src or "", "support": [], "hypothesis": False}


def _ref(c):
    return {"label": c["src"], "url": c["url"], "title": c["title"]}


def _snippet_sentence(raw):
    sents = text.sentences(raw, min_len=30, max_len=260)
    if sents:
        return sents[0]
    raw = " ".join((raw or "").split())
    return raw if len(raw) >= 30 else ""


def _uniq(claims):
    keep = set(text.dedupe([c["text"] for c in claims], threshold=0.6))
    seen, out = set(), []
    for c in claims:
        if c["text"] in keep and c["text"] not in seen:
            seen.add(c["text"])
            out.append(c)
    return out


# ----------------------------------------------------------------------------- fontes (um ponto só, fácil de simular)
def wiki_search(topic):
    return research.wikipedia(topic, [])


def ddg_search(topic):
    return research.duckduckgo(topic)


def web_search(topic, query, limit=5):
    """Busca na web com a consulta `query`, mas filtra a relevância pelo tema (não pela consulta)."""
    try:
        r = research._get("https://html.duckduckgo.com/html/", {"q": query, "kl": "br-pt"})
        return research.rank_web(topic, research.parse_web(r.text), limit)
    except Exception:
        return []


def news_search(query, limit=6):
    return research.news(query, limit)


class _Memo:
    """Cada consulta externa roda uma vez só, em paralelo; agentes que pedem o mesmo dado reaproveitam."""

    def __init__(self):
        self._pool = ThreadPoolExecutor(max_workers=6, thread_name_prefix="rt-io")
        self._f = {}
        self._lock = threading.Lock()

    @staticmethod
    def _safe(fn, args):
        try:
            return fn(*args)
        except Exception:
            return None

    def get(self, key, fn, *args):
        with self._lock:
            f = self._f.get(key)
            if f is None:
                f = self._f[key] = self._pool.submit(self._safe, fn, args)
        return f.result()

    def peek(self, key):
        f = self._f.get(key)
        return f.result() if f is not None and f.done() else None

    def close(self):
        self._pool.shutdown(wait=False, cancel_futures=True)


# ----------------------------------------------------------------------------- pesquisa de cada agente
def _web_claims(agent, items, kind_of, limit=2):
    out = []
    for it in items:
        s = _snippet_sentence(it.get("snippet", ""))
        c = s and _claim(agent, kind_of(s), s, it.get("domain"), it.get("url"), it.get("title"))
        if c:
            out.append(c)
    return out[:limit]


def _news_claims(agent, items, keep=lambda t: True, limit=2):
    out = []
    outlets = {n.get("source") for n in items if n.get("source")}
    for n in items:
        title = text.strip_outlets(n.get("title", ""), outlets)
        if title and keep(title):
            c = _claim(agent, "noticia", title.rstrip(".") + ".", n.get("source") or "notícia", n.get("link"), title)
            if c:
                out.append(c)
    return out[:limit]


def _r_nexo(memo, topic):
    claims = []
    wiki = memo.get(("wiki", topic), wiki_search, topic)
    ddg = memo.get(("ddg", topic), ddg_search, topic)
    if wiki and wiki.get("extract"):
        sents = text.sentences(wiki["extract"], min_len=30, max_len=260)
        url = wiki.get("url") or research.wiki_url(wiki.get("title", topic))
        if sents:
            claims.append(_claim("nexo", "definicao", sents[0], "pt.wikipedia.org", url, wiki.get("title")))
            data = next((s for s in sents[1:] if NUM.search(s)), None)
            if data:
                claims.append(_claim("nexo", "dado", data, "pt.wikipedia.org", url, wiki.get("title")))
    elif ddg and ddg.get("abstract"):
        s = _snippet_sentence(ddg["abstract"])
        claims.append(_claim("nexo", "definicao", s, "duckduckgo.com", ddg.get("url"), ddg.get("heading")))
    try:
        for _, s in agents.context(topic)["facts"][:2]:
            claims.append(_claim("nexo", "grafo", s, "grafo local", "", topic))
    except Exception:
        pass
    return {"claims": _uniq([c for c in claims if c]), "concepts": []}


def _r_duvida(memo, topic):
    items = []
    for q in (f"{topic} críticas limitações problemas", f"{topic} riscos desvantagens polêmica"):
        items += memo.get(("web", topic, q), web_search, topic, q, 5) or []
    found = _web_claims("duvida", items, lambda s: "critica" if CRIT.search(text.fold(s)) else "contexto", limit=8)
    q = f"{topic} polêmica"
    news = research.rank_news(topic, memo.get(("news", q), news_search, q, 6) or [], 3)
    found += _news_claims("duvida", news, keep=lambda t: bool(CRIT.search(text.fold(t))), limit=2)
    found = _uniq([c for c in found if c])
    found.sort(key=lambda c: 0 if c["kind"] == "critica" else 1)
    return {"claims": found[:3], "concepts": []}


def _r_faisca(memo, topic):
    claims, concepts = [], []
    ddg = memo.get(("ddg", topic), ddg_search, topic)
    for t in (ddg or {}).get("related", [])[:4]:
        name = re.split(r"\s[-–]\s", t, maxsplit=1)[0].strip()
        if 1 < len(name) <= 40 and not text.is_noise(name):
            concepts.append(name)
        claims.append(_claim("faisca", "associacao", t, "duckduckgo.com", (ddg or {}).get("url"), name))
    try:
        concepts = list(dict.fromkeys(concepts + list(agents.context(topic)["concepts"])))
    except Exception:
        pass
    news = research.rank_news(topic, memo.get(("news", topic), news_search, topic, 6) or [], 3)
    claims += _news_claims("faisca", news, limit=2)
    topic_norm = text.norm(topic)
    concepts = [c for c in concepts if text.norm(c) != topic_norm and not text.is_noise(c)]
    return {"claims": _uniq([c for c in claims if c])[:3], "concepts": concepts[:6]}


def _r_forja(memo, topic):
    q = f"{topic} como usar tutorial passo a passo"
    items = memo.get(("web", topic, q), web_search, topic, q, 6) or []
    items = sorted(items, key=lambda i: 0 if PRAT.search(text.fold(i.get("snippet", "") + " " + i.get("title", ""))) else 1)
    claims = _web_claims("forja", items, lambda s: "pratica", limit=2)
    q2 = f"como {topic}"
    guides = research.guide_news(topic, memo.get(("news", q2), news_search, q2, 8) or [], 3)
    claims += _news_claims("forja", guides, limit=1)
    return {"claims": _uniq([c for c in claims if c])[:3], "concepts": []}


def _r_eco(memo, topic):
    items = memo.get(("web", topic, topic), web_search, topic, topic, 4) or []
    claims = _web_claims("eco", items, lambda s: "panorama", limit=2)
    news = research.rank_news(topic, memo.get(("news", topic), news_search, topic, 6) or [], 3)
    claims += _news_claims("eco", news, limit=1)
    return {"claims": _uniq([c for c in claims if c])[:3], "concepts": []}


RESEARCH = {"nexo": _r_nexo, "duvida": _r_duvida, "faisca": _r_faisca, "forja": _r_forja, "eco": _r_eco}


# ----------------------------------------------------------------------------- sala
def _typing_secs(body, pace):
    return min(4.5, 0.6 + len(body) / 60) * pace


class _Room:
    def __init__(self, topic, search_topic, rng, pace, sleep):
        self.topic = topic
        self.search_topic = search_topic
        self.skip = {_stem(w) for w in text.keywords(search_topic)}
        self.pace = pace
        self.sleep = sleep
        self.voice = _Voice(rng)
        self.res = {}
        self.claims = []
        self.conflicts = []
        self.followups = 0
        self.n = 0
        self.memo = _Memo()

    # -- eventos
    def wait(self, secs):
        if secs > 0:
            self.sleep(secs)

    def speak(self, agent, kind, body, reply_to=None, claims=()):
        prof = agents.AGENT_AVATARS[agent]
        yield {"type": "typing", "agent": agent, "nome": prof["name"]}
        self.wait(_typing_secs(body, self.pace))
        seen, srcs = set(), []
        for c in claims:
            for s in [_ref(c), *c["support"]]:
                if s["url"] and s["url"] not in seen:
                    seen.add(s["url"])
                    srcs.append(s)
        self.n += 1
        yield {
            "type": "message", "n": self.n, "agent": agent, "nome": prof["name"], "codename": prof["codename"],
            "papel": PAPEL[agent], "avatar": prof["image"], "color": prof["color"], "kind": kind,
            "reply_to": reply_to, "text": body, "sources": srcs,
        }

    def status(self, agent, body):
        yield {"type": "status", "agent": agent, "nome": NAMES[agent], "text": body}
        self.wait(1.0 * self.pace)

    # -- análise
    def mine(self, agent, *kinds):
        return [c for c in self.res[agent]["claims"] if not kinds or c["kind"] in kinds]

    def best(self, agent, *kinds):
        found = self.mine(agent, *kinds)
        return found[0] if found else None

    def concepts(self):
        return self.res.get("faisca", {}).get("concepts", [])

    def link_support(self):
        """Duas afirmações de fontes independentes sobre o mesmo ponto se corroboram (o grafo local não conta:
        ele já vem de buscas anteriores)."""
        pool = [c for c in self.claims if c["src"] != "grafo local"]
        for a in pool:
            for b in pool:
                if a is b or a["src"] == b["src"] or any(s["label"] == b["src"] for s in a["support"]):
                    continue
                if _conflict(a["text"], b["text"], self.skip):
                    if (b, a) not in self.conflicts and (a, b) not in self.conflicts:
                        self.conflicts.append((a, b))
                elif _agree(a["text"], b["text"], self.skip):
                    a["support"].append(_ref(b))

    def sources(self):
        seen, out = set(), []
        for c in self.claims:
            for s in [_ref(c), *c["support"]]:
                if s["url"] and s["url"] not in seen:
                    seen.add(s["url"])
                    out.append(s)
        return out

    def followup(self, claim):
        """Nova busca dirigida por uma afirmação: tenta achar uma fonte diferente que diga algo compatível."""
        self.followups += 1
        kws = [w for w in text.keywords(claim["text"]) if _stem(w) not in self.skip][:2]
        query = " ".join([self.search_topic, *kws]).strip()
        items = self.memo.get(("web", self.search_topic, query), web_search, self.search_topic, query, 6) or []
        for it in items:
            if it.get("url") == claim["url"] or it.get("domain") == claim["src"]:
                continue
            snippet = _snippet_sentence(it.get("snippet", ""))
            if snippet and (_agree(claim["text"], snippet, self.skip) or
                            (kws and all(_stem(k) in _sig(snippet) for k in kws))):
                return query, it, snippet
        return query, None, ""

    def confidence(self):
        doms = {s["label"] for s in self.sources()}
        corro = sum(1 for c in self.claims if c["support"])
        hyp = sum(1 for c in self.claims if c["hypothesis"])
        value = 0.15 + 0.10 * min(len(doms), 5) + 0.08 * min(corro, 4) - 0.10 * len(self.conflicts) - 0.05 * min(hyp, 3)
        return round(max(0.05, min(0.95, value)), 2) if self.claims else 0.0

    def open_points(self):
        out = []
        for c in self.claims:
            if c["hypothesis"]:
                out.append(f"«{_short(c['text'], 110)}» ficou com uma fonte só ({c['src']}).")
        for c in self.claims:
            if c["kind"] == "critica" and c["agent"] == "duvida" and not c["support"]:
                out.append(f"a crítica «{_short(c['text'], 110)}» segue sem contraponto.")
                break
        for a, b in self.conflicts[:2]:
            out.append(f"Fontes divergem: {a['src']} e {b['src']} não dizem a mesma coisa sobre o mesmo ponto.")
        return out

    # -- etapas
    def opening(self, agent):
        res = self.res[agent]
        claims = res["claims"]
        v = self.voice
        if agent == "nexo":
            first = self.best("nexo", "definicao", "grafo")
            if not first:
                return "vazio", v.say(agent, "vazio", topic=self.topic), []
            data = self.best("nexo", "dado")
            extra = v.say(agent, "extra", dado=data["text"]) if data else ""
            body = v.say(agent, "achado", claim=first["text"], fonte=_fonte(first), fonte_c=_cap(_fonte(first)), src=first["src"], extra=" " + extra if extra else "")
            return "achado", body, [c for c in (first, data) if c]
        if agent == "duvida":
            crit = self.best("duvida", "critica")
            if crit:
                return "achado", v.say(agent, "achado", claim=crit["text"], fonte=_fonte(crit), fonte_c=_cap(_fonte(crit)), src=crit["src"]), [crit]
            ctx = self.best("duvida", "contexto", "noticia")
            if ctx:
                return "achado", v.say(agent, "achado_sem_critica", topic=self.topic, claim=ctx["text"], fonte=_fonte(ctx), src=ctx["src"]), [ctx]
            return "vazio", v.say(agent, "vazio", topic=self.topic), []
        if agent == "faisca":
            if not claims:
                return "vazio", v.say(agent, "vazio", topic=self.topic), []
            first = claims[0]
            c = self.concepts()
            extra = v.say(agent, "extra", topic=self.topic, conc=_concept(c[0]), conc2=_concept(c[1])) if len(c) >= 2 else ""
            body = v.say(agent, "achado", claim=first["text"], fonte=_fonte(first), src=first["src"], extra=" " + extra if extra else "")
            return "achado", body, [first]
        if agent == "forja":
            first = claims[0] if claims else None
            if not first:
                return "vazio", v.say(agent, "vazio", topic=self.topic), []
            return "achado", v.say(agent, "achado", topic=self.topic, claim=first["text"], fonte=_fonte(first), src=first["src"]), [first]
        first = claims[0] if claims else None
        if not first:
            return "vazio", v.say(agent, "vazio", topic=self.topic), []
        news = next((c for c in claims if c["kind"] == "noticia" and c is not first), None)
        extra = v.say(agent, "extra", dado=news["text"]) if news else ""
        return "achado", v.say(agent, "achado", claim=first["text"], fonte=_fonte(first), src=first["src"], extra=" " + extra if extra else ""), [c for c in (first, news) if c]

    def challenge(self):
        """Dúvida contesta a afirmação sem segunda fonte; o autor pesquisa de novo e responde."""
        v = self.voice
        order = ("faisca", "forja", "eco", "nexo")
        pool = [c for a in order for c in self.res[a]["claims"] if c["src"] != "grafo local"]
        weak = [c for c in pool if not c["support"] and not c["hypothesis"]]
        if not weak:
            strong = [c for c in pool if c["support"]]
            if strong:
                c = max(strong, key=lambda x: len(x["support"]))
                body = v.say("duvida", "corrobora", alvo=NAMES[c["agent"]], alvo_claim=c["text"], fonte2=c["support"][0]["label"])
                yield from self.speak("duvida", "veredito", body, reply_to=c["agent"], claims=[c])
            return
        target = weak[0]
        agent = target["agent"]
        body = v.say("duvida", "contesta", alvo=NAMES[agent], alvo_claim=target["text"], fonte=target["src"])
        yield from self.speak("duvida", "contesta", body, reply_to=agent, claims=[target])
        if self.followups >= MAX_FOLLOWUPS:
            target["hypothesis"] = True
            return
        yield from self.status(agent, f"{NAMES[agent]} foi conferir uma segunda fonte para isso…")
        query, item, snippet = self.followup(target)
        if item:
            target["support"].append({"label": item.get("domain", "web"), "url": item.get("url", ""), "title": item.get("title", "")})
            body = v.say(agent, "resposta_ok", alvo="Dúvida", dom=item.get("domain", "outra fonte"), snip=snippet)
            yield from self.speak(agent, "resposta", body, reply_to="duvida", claims=[target])
            body = v.say("duvida", "veredito_ok", fonte=target["src"], fonte2=item.get("domain", "outra fonte"))
            yield from self.speak("duvida", "veredito", body, reply_to=agent, claims=[target])
        else:
            target["hypothesis"] = True
            yield from self.speak(agent, "resposta", v.say(agent, "resposta_sem", alvo="Dúvida"), reply_to="duvida")
            yield from self.speak("duvida", "veredito", v.say("duvida", "veredito_sem"), reply_to=agent)

    def weigh_critique(self):
        """Nexo pesa a crítica da Dúvida com os dados que tem."""
        v = self.voice
        mine = self.best("nexo", "dado") or self.best("nexo", "definicao", "grafo")
        if not mine:
            return
        crit = self.best("duvida", "critica")
        key = "responde_critica" if crit else "responde_sem_critica"
        body = v.say("nexo", key, alvo="Dúvida", claim=mine["text"], alvo_claim=_short(crit["text"], 110).rstrip(".") if crit else "")
        yield from self.speak("nexo", "complemento", body, reply_to="duvida", claims=[mine] + ([crit] if crit else []))

    def ask_practice(self):
        v = self.voice
        target = "faisca" if self.res["faisca"]["claims"] else "nexo"
        c = self.best("forja", "pratica", "noticia")
        if c:
            body = v.say("forja", "pergunta", alvo=NAMES[target], claim=c["text"], fonte=_fonte(c), src=c["src"])
        else:
            body = v.say("forja", "pergunta_vazia", alvo=NAMES[target])
        yield from self.speak("forja", "pergunta", body, reply_to=target, claims=[c] if c else [])

    def connect(self):
        v = self.voice
        conc = self.concepts()
        if not conc:
            return
        recent = self.best("faisca", "noticia")
        if len(conc) >= 2 and recent:
            body = v.say("faisca", "conexao", alvo="Forja", conc=_concept(conc[0]), conc2=_concept(conc[1]), claim=recent["text"])
            claims = [recent]
        else:
            body = v.say("faisca", "conexao_curta", alvo="Forja", topic=self.topic, conc=_concept(conc[0]))
            claims = []
        yield from self.speak("faisca", "complemento", body, reply_to="forja", claims=claims)

    def plan(self):
        v = self.voice
        c = self.best("forja", "pratica", "noticia")
        conc = self.concepts()
        if c and conc:
            body = v.say("forja", "plano", fonte=_fonte(c), src=c["src"], conc=_concept(conc[0]))
        else:
            body = v.say("forja", "plano_curto", topic=self.topic)
        yield from self.speak("forja", "plano", body, reply_to="faisca", claims=[c] if c else [])

    def last_doubt(self):
        v = self.voice
        points = self.open_points()
        if points:
            body = v.say("duvida", "fecho", resumo=points[0])
        else:
            body = v.say("duvida", "fecho_limpo")
        yield from self.speak("duvida", "ressalva", body, reply_to="eco")

    def summary(self):
        doms = {s["label"] for s in self.sources()}
        n = len(self.sources())
        cons = []
        for c in self.claims:
            if c["support"] and all(_short(c["text"], 110) != x["text"] for x in cons):
                cons.append({"text": _short(c["text"], 110), "sources": [_ref(c), *c["support"]]})
        return {"consensus": cons[:3], "open": self.open_points()[:4], "sources": self.sources(),
                "n_sources": n, "n_domains": len(doms), "confidence": self.confidence()}

    def closing(self):
        v = self.voice
        s = self.summary()
        if not self.claims:
            body = v.say("eco", "fecho_vazio", topic=self.topic)
        else:
            parts = [f"consultamos {text.plural(s['n_sources'], 'fonte', 'fontes')} em {text.plural(s['n_domains'], 'domínio', 'domínios')}."]
            if s["consensus"]:
                parts.append("Consenso (2+ fontes independentes): «" + s["consensus"][0]["text"] + "»")
            else:
                parts.append("Nenhum ponto foi confirmado por duas fontes independentes.")
            parts.append("Em aberto: " + s["open"][0] if s["open"] else "Sem pendências fortes.")
            parts.append(f"Confiança geral: {round(s['confidence'] * 100)}%.")
            body = v.say("eco", "fecho", resumo=_cap(" ".join(parts)))
        yield from self.speak("eco", "sintese", body, claims=[c for c in self.claims if c["support"]][:2])
        return s

    def learn(self):
        """O que foi lido entra no grafo (mesmo caminho do comando 'estude sobre')."""
        topic = self.topic
        data = {
            "wikipedia": self.memo.peek(("wiki", self.search_topic)),
            "duckduckgo": self.memo.peek(("ddg", self.search_topic)),
            "web": self.memo.peek(("web", self.search_topic, self.search_topic)) or [],
            "news": self.memo.peek(("news", self.search_topic)) or [],
            "rss": [],
        }
        if not any((data["wikipedia"], data["duckduckgo"], data["web"], data["news"])):
            return 0
        try:
            res = study.study(topic, gathered=data)
            return res.get("learned", 0) if res.get("ok") else 0
        except Exception:
            return 0


def run(topic, rounds=3, pace=1.0, context_topic="", rng=None, sleep=time.sleep, learn=True):
    """Gera os eventos da conversa. Tipos: start, phase, status, typing, message, end, error."""
    topic = text.canon(topic)
    context_topic = text.canon(context_topic)
    rounds = max(1, min(int(rounds), 3))
    pace = max(0.0, min(float(pace), MAX_PACE))
    search_topic = f"{context_topic} {topic}".strip() if context_topic else topic
    room = _Room(topic, search_topic, rng or random.Random(), pace, sleep)
    yield {"type": "start", "topic": topic, "context": context_topic, "rounds": rounds, "pace": pace,
           "agents": agents.profiles()}
    try:
        # 1. Pesquisa: tudo começa em paralelo; cada agente só fala depois de "ler" o que achou
        yield {"type": "phase", "name": "pesquisa", "label": "Rodada 1 · Cada um pesquisa a sua parte"}
        pool = ThreadPoolExecutor(max_workers=5, thread_name_prefix="rt-agent")
        futures = {a: pool.submit(RESEARCH[a], room.memo, search_topic) for a in ORDER}
        try:
            for a in ORDER:
                yield from room.status(a, f"{NAMES[a]} está pesquisando: " + ", ".join(PLAN[a]) + "…")
                try:
                    res = futures[a].result()
                except Exception:
                    res = {"claims": [], "concepts": []}
                room.res[a] = res
                room.claims += res["claims"]
                room.link_support()
                kind, body, used = room.opening(a)
                yield from room.speak(a, kind, body, claims=used)
            # 2. Discussão
            if rounds >= 2:
                yield {"type": "phase", "name": "debate", "label": "Rodada 2 · Discussão: conferindo as fontes"}
                yield from room.challenge()
                yield from room.weigh_critique()
            if rounds >= 3:
                yield {"type": "phase", "name": "aplicacao", "label": "Rodada 3 · Dá pra aplicar?"}
                yield from room.ask_practice()
                yield from room.connect()
                yield from room.plan()
                yield from room.last_doubt()
            # 3. Fechamento
            yield {"type": "phase", "name": "fechamento", "label": "Fechamento · Eco sintetiza"}
            summary = yield from room.closing()
            learned = room.learn() if learn and not context_topic and room.claims else 0
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
        yield {"type": "end", "topic": topic, "learned": learned, **summary}
    except Exception as e:  # nunca derruba o stream sem avisar a interface
        yield {"type": "error", "detail": f"{type(e).__name__}: {e}"[:200]}
    finally:
        room.memo.close()


# ----------------------------------------------------------------------------- persistência
def stream(topic, rounds=3, pace=1.0, context_topic="", **kw):
    """Como `run`, mas grava a conversa (mesmo se a pessoa fechar a aba no meio)."""
    context_topic = text.canon(context_topic)
    rid = db.run(
        "INSERT INTO roundtable(topic,context,events,complete,created_at) VALUES(?,?,?,?,?)",
        (text.canon(topic), context_topic, "[]", 0, db.stamp()),
    ).lastrowid
    events, complete = [], False
    try:
        for ev in run(topic, rounds, pace, context_topic, **kw):
            if ev["type"] == "start":
                ev["id"] = rid
            events.append(ev)
            yield ev
        complete = bool(events) and events[-1]["type"] == "end"
    finally:
        db.run("UPDATE roundtable SET events=?, complete=? WHERE id=?",
               (json.dumps(events, ensure_ascii=False), int(complete), rid))


def history(limit=20):
    out = []
    for r in db.rows("SELECT id, topic, context, events, complete, created_at FROM roundtable ORDER BY id DESC LIMIT ?", (limit,)):
        events = json.loads(r["events"] or "[]")
        out.append({"id": r["id"], "topic": r["topic"], "context": r["context"], "complete": bool(r["complete"]),
                    "created_at": r["created_at"], "messages": sum(1 for e in events if e.get("type") == "message")})
    return out


def get(rid):
    r = db.row("SELECT * FROM roundtable WHERE id=?", (rid,))
    if not r:
        return None
    return {"id": r["id"], "topic": r["topic"], "context": r["context"], "complete": bool(r["complete"]),
            "created_at": r["created_at"], "events": json.loads(r["events"] or "[]")}
