import html
import math
import re
import xml.etree.ElementTree as ET
from urllib.parse import parse_qs, quote, urlparse

import httpx

from . import config, text

MAX_BYTES = 2_000_000


def _get(url, params=None):
    with httpx.Client(
        timeout=config.HTTP_TIMEOUT,
        headers={"User-Agent": config.USER_AGENT},
        follow_redirects=True,
    ) as c:
        r = c.get(url, params=params)
        r.raise_for_status()
        if len(r.content) > MAX_BYTES:
            raise ValueError("resposta grande demais")
        return r


def _strip_html(s):
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", s or "")).split())


def topic_tokens(topic):
    return [w for w in text.words(topic) if w not in text.STOP and len(w) >= 2]


def _hit(token, word):
    stem = token[:-1] if len(token) > 3 and token.endswith("s") else token
    if len(stem) <= 3:  # siglas curtas (api, ia, go): só palavra inteira ou plural
        return word in (stem, stem + "s")
    return word.startswith(stem[:5])


def relevant(topic, title, extract, head=200):
    """O tema precisa aparecer no título ou nos primeiros `head` caracteres (todos os termos
    de temas curtos; ao menos ~2/3 nos longos). Evita FastAPI -> Python, segurança de APIs -> API."""
    toks = topic_tokens(topic)
    if not toks:
        return True
    words = text.words(f"{title} {(extract or '')[:head]}")
    hits = sum(any(_hit(t, w) for w in words) for t in toks)
    return hits >= (len(toks) if len(toks) <= 2 else max(2, math.ceil(len(toks) * 0.67)))


def wikipedia(topic, rejected=None):
    """Melhor artigo da Wikipedia (pt) que realmente trata do tema; None se nenhum servir.
    Títulos descartados vão para `rejected` (se for uma lista)."""
    try:
        r = _get(
            "https://pt.wikipedia.org/w/api.php",
            {
                "action": "query",
                "generator": "search",
                "gsrsearch": topic,
                "gsrlimit": 5,
                "prop": "extracts|info",
                "exintro": 1,
                "explaintext": 1,
                "exlimit": 5,
                "inprop": "url",
                "redirects": 1,
                "format": "json",
            },
        )
        pages = (r.json().get("query") or {}).get("pages") or {}
    except Exception:
        return None
    for page in sorted(pages.values(), key=lambda p: p.get("index", 99)):
        extract = page.get("extract") or ""
        title = page.get("title", topic)
        if not extract.strip():
            continue
        if relevant(topic, title, extract):
            return {"title": title, "extract": extract, "url": page.get("fullurl", "")}
        if rejected is not None and title not in rejected:
            rejected.append(title)
    return None


def duckduckgo(topic):
    try:
        r = _get(
            "https://api.duckduckgo.com/",
            {"q": topic, "format": "json", "no_html": 1, "skip_disambig": 1, "kl": "br-pt"},
        )
        d = r.json()
        abstract = d.get("AbstractText") or ""
        if abstract and not relevant(topic, d.get("Heading", ""), abstract):
            abstract = ""
        related = [t["Text"] for t in d.get("RelatedTopics", []) if isinstance(t, dict) and t.get("Text")]
        if not abstract and not related:
            return None
        return {"heading": d.get("Heading", topic), "abstract": abstract, "related": related[:6], "url": d.get("AbstractURL", "")}
    except Exception:
        return None


def _parse_feed(content, limit):
    root = ET.fromstring(content)
    out = []
    for item in root.iter("item"):
        title = _strip_html(item.findtext("title") or "")
        source = ""
        src = item.find("source")
        if src is not None and src.text:
            source = src.text.strip()
        if source and title.endswith(" - " + source):
            title = title[: -len(source) - 3]
        out.append(
            {
                "title": title,
                "summary": _strip_html(item.findtext("description") or ""),
                "link": (item.findtext("link") or "").strip(),
                "source": source,
                "date": (item.findtext("pubDate") or "").strip(),
            }
        )
        if len(out) >= limit:
            break
    return out


def news(query, limit=6):
    try:
        r = _get(
            "https://news.google.com/rss/search",
            {"q": query, "hl": "pt-BR", "gl": "BR", "ceid": "BR:pt-419"},
        )
        return _parse_feed(r.content, limit)
    except Exception:
        return []


def feed(url, topic=None, limit=6):
    try:
        items = _parse_feed(_get(url).content, 60)
    except Exception:
        return []
    if topic:
        wanted = set(text.keywords(topic))
        items = [
            i
            for i in items
            if wanted and wanted <= set(text.keywords(i["title"] + " " + i["summary"]))
        ]
    return items[:limit]


OFFICIAL_HINTS = (
    "docs.", "developer.", "developers.", "readthedocs", "github.com", "gitlab.com", "wikipedia.org",
    "owasp.org", ".gov", ".edu", "mozilla.org", "python.org", "microsoft.com", "kubernetes.io",
    "w3.org", "ietf.org", "rfc-editor.org", "arxiv.org", "ibm.com", "aws.amazon.com",
    "cloud.google.com", "oracle.com", "redhat.com", "stackoverflow.com",
)
LOW_QUALITY = ("pinterest", "quora", "facebook", "instagram", "tiktok", "twitter.com", "x.com", "reddit.com")
SEO_NOISE = re.compile(r"\b(?:veja\s+(?:seus|os|as)|clique\s+aqui|confira|acesse|saiba\s+mais|leia\s+mais|conheça|descubra|inscreva-se|assine)\b", re.I)


def clean_snippet(value):
    """Rejeita chamadas de SEO e remove resíduos promocionais do texto indexado."""
    value = _strip_html(value)
    if not value or SEO_NOISE.search(value):
        return ""
    return value


def source_score(topic, domain):
    """Fontes técnicas/oficiais primeiro: docs, órgãos, e sites cujo domínio leva o nome do tema."""
    d = (domain or "").lower()
    score = 0
    if any(h in d for h in OFFICIAL_HINTS):
        score += 2
    squashed = re.sub(r"[^a-z0-9]", "", d)
    if any(len(t) >= 3 and t in squashed for t in topic_tokens(topic)):
        score += 3
    if any(l in d for l in LOW_QUALITY):
        score -= 3
    return score


def rank_web(topic, items, limit=4):
    """Filtra snippets que não falam do tema e ordena por qualidade da fonte (máx. 2 por domínio)."""
    scored = []
    for pos, i in enumerate(items):
        snippet = clean_snippet(i.get("snippet", ""))
        if not snippet or not relevant(topic, i.get("title", ""), snippet, head=10**6):
            continue
        item = dict(i, snippet=snippet)
        scored.append((-source_score(topic, i.get("domain", "")), pos, item))
    out, per = [], {}
    for _, _, i in sorted(scored, key=lambda t: (t[0], t[1])):
        if per.get(i["domain"], 0) >= 2:
            continue
        per[i["domain"]] = per.get(i["domain"], 0) + 1
        out.append(i)
        if len(out) >= limit:
            break
    return out


def _result_url(href):
    href = html.unescape(href or "")
    if href.startswith("//"):
        href = "https:" + href
    q = parse_qs(urlparse(href).query)
    url = q.get("uddg", [href])[0]
    return url if urlparse(url).scheme in ("http", "https") else ""


def parse_web(markup):
    out = []
    for block in re.split(r'<div[^>]+class="[^"]*\bresult\b[^"]*"', markup or "")[1:]:
        a = re.search(r'<a[^>]*class="[^"]*result__a[^"]*"[^>]*>(.*?)</a>', block, re.S)
        tag = re.search(r'<a[^>]*class="[^"]*result__a[^"]*"[^>]*>', block)
        sn = re.search(r'<a[^>]*class="[^"]*result__snippet[^"]*"[^>]*>(.*?)</a>', block, re.S)
        href = re.search(r'href="([^"]+)"', tag.group(0)) if tag else None
        if not (a and href and sn):
            continue
        url = _result_url(href.group(1))
        if url:
            out.append(
                {
                    "title": _strip_html(a.group(1)),
                    "snippet": _strip_html(sn.group(1)),
                    "url": url,
                    "domain": (urlparse(url).hostname or "").removeprefix("www."),
                }
            )
    return out


def web(topic, limit=4):
    try:
        r = _get("https://html.duckduckgo.com/html/", {"q": topic, "kl": "br-pt"})
        return rank_web(topic, parse_web(r.text), limit)
    except Exception:
        return []


def rank_news(query, items, limit=3):
    """Manchetes mais relevantes pro termo (título pesa mais), sem repetidas."""
    toks = topic_tokens(query)

    def score(i):
        t, s = text.words(i.get("title", "")), text.words(i.get("summary", ""))
        return sum(2 for k in toks if any(_hit(k, w) for w in t)) + sum(1 for k in toks if any(_hit(k, w) for w in s))

    ranked = sorted(enumerate(items), key=lambda p: (-score(p[1]), p[0]))
    ranked = [i for _, i in ranked]
    if any(score(i) > 0 for i in ranked):
        ranked = [i for i in ranked if score(i) > 0]
    keep = set(text.dedupe([i["title"] for i in ranked]))
    return [i for i in ranked if i["title"] in keep][:limit]


def gather(topic, feeds=None, include_news=True):
    rejected = []
    wiki = wikipedia(topic, rejected)
    return {
        "wikipedia": wiki,
        "duckduckgo": duckduckgo(topic),
        "web": [] if wiki else web(topic),
        "rejected": rejected,
        "news": news(topic, 6) if include_news else [],
        "rss": [i for u in (feeds or []) for i in feed(u, topic, 3)] if include_news else [],
    }


def wiki_url(title):
    return "https://pt.wikipedia.org/wiki/" + quote(title.replace(" ", "_"))


# Manchetes opinativas ou de mercado fora do foco de perguntas "como/onde <ação>".
_OFF_FOCUS = re.compile(
    r"\b(opiniao|opine|editorial|colunista|coluna|artigo|analise|analistas?|ibovespa|b3|bolsa|acoes|"
    r"dolar|cotacao|cotacoes|fecha|fechamento|dispara|despenca|sobe|cai|preco alvo|recomendacao|"
    r"projecao|previsao|vale a pena|bilhoes|milhoes)\b"
)
_GUIDE_HINT = re.compile(r"\b(como|onde|aonde|passo a passo|guia|tutorial|dicas?|aprenda|ensina|veja onde)\b")


def guide_news(topic, items, limit=4):
    """Filtra manchetes puramente opinativas/de bolsa (a menos que o próprio tema seja isso)
    e põe primeiro as que parecem guia prático (como/onde/passo a passo)."""
    topic_words = set(text.words(topic))
    kept = []
    for pos, item in enumerate(items):
        folded = text.fold(item.get("title", ""))
        if set(_OFF_FOCUS.findall(folded)) - topic_words:
            continue
        kept.append((0 if _GUIDE_HINT.search(folded) else 1, pos, item))
    ranked = [i for _, _, i in sorted(kept, key=lambda t: (t[0], t[1]))]
    return rank_news(topic, ranked, limit) if ranked else []
