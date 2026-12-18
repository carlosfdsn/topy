import html
import re
import xml.etree.ElementTree as ET
from urllib.parse import quote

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


def wikipedia(topic):
    try:
        r = _get(
            "https://pt.wikipedia.org/w/api.php",
            {
                "action": "query",
                "generator": "search",
                "gsrsearch": topic,
                "gsrlimit": 1,
                "prop": "extracts|info",
                "exintro": 1,
                "explaintext": 1,
                "exlimit": 1,
                "inprop": "url",
                "redirects": 1,
                "format": "json",
            },
        )
        pages = (r.json().get("query") or {}).get("pages") or {}
        if not pages:
            return None
        page = next(iter(pages.values()))
        extract = page.get("extract") or ""
        if not extract.strip():
            return None
        return {"title": page.get("title", topic), "extract": extract, "url": page.get("fullurl", "")}
    except Exception:
        return None


def duckduckgo(topic):
    try:
        r = _get(
            "https://api.duckduckgo.com/",
            {"q": topic, "format": "json", "no_html": 1, "skip_disambig": 1, "kl": "br-pt"},
        )
        d = r.json()
        abstract = d.get("AbstractText") or ""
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


def gather(topic, feeds=None):
    return {
        "wikipedia": wikipedia(topic),
        "duckduckgo": duckduckgo(topic),
        "news": news(topic, 6),
        "rss": [i for u in (feeds or []) for i in feed(u, topic, 3)],
    }


def wiki_url(title):
    return "https://pt.wikipedia.org/wiki/" + quote(title.replace(" ", "_"))
