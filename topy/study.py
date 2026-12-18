import re

from . import brain, config, db, research, text

_IS = re.compile(r"^(?P<s>[^,.;:()]{2,60}?)\s+(?P<v>é|foi|são|era)\s+(?P<o>.{8,240})$")
_ORPHAN_START = re.compile(r"^(?:sendo|pois|alem|mas)\b", re.I)
_CREATED = re.compile(
    r"\b(?:fundad[oa]|criad[oa]|lançad[oa]|criou|fundou|lançou|desenvolvid[oa])\s+"
    r"(?P<p>em|por|pela|pelo)\s+(?P<o>(?:(?!\s+e\s+\w+(?:ad|id)[oa]s?\b)[^,.;]){3,60})",
    re.I,
)


def _related(subject, topic):
    a, b = text.norm(subject), text.norm(topic)
    return bool(a) and (b in a or a in b)


_DATE = re.compile(r"^(?:\d{1,2}\s+de\s+\w+\s+de\s+\d{4}|\w+\s+de\s+\d{4}|\d{4})", re.I)


def _when(o):
    m = _DATE.match(o.strip())
    return m.group(0) if m else o.strip()


_WHO_END = re.compile(r"\s+(?:e\s+(?=\w+(?:ad[oa]s?|id[oa]s?)\b)|com\s|em\s|que\s|para\s|onde\s)", re.I)


def _who(o):
    return _WHO_END.split(o.strip(), maxsplit=1)[0].strip()


def extract_facts(topic, sents):
    out = []
    for s in sents:
        if _ORPHAN_START.match(s.strip()):
            continue
        m = _IS.match(s.rstrip(". "))
        if m and _related(m["s"], topic) and len(out) < 3:
            out.append((topic, "é", m["o"].strip()))
        for c in _CREATED.finditer(s):
            rel = "criado em" if c["p"].lower() == "em" else "criado por"
            out.append((topic, rel, _when(c["o"]) if rel == "criado em" else _who(c["o"])))
    return out


def _cloze(sentence, keyword):
    pat = re.compile(re.escape(keyword), re.I)
    if not pat.search(sentence):
        return None
    return pat.sub("_____", sentence, count=1)


def flashcards(topic, definition, sents, keywords, facts=(), limit=5, minimum=3):
    """Cartões de pergunta e resposta (3 a 5 quando há material)."""
    cards, seen = [], set()

    def add(q, a):
        a = (a or "").strip()
        if q and a and text.norm(a) not in seen and len(cards) < limit:
            seen.add(text.norm(a))
            cards.append((q, a))

    if definition:
        add(f"O que é {topic}?", text.clip_sentences(definition, 300))
    for _, rel, obj in facts:
        if rel == "criado por":
            add(f"Quem criou {topic}?", obj)
        elif rel == "criado em":
            add(f"Quando {topic} foi criado?", obj)
    for kw in keywords:
        for s in sents:
            if len(s) <= 220 and re.search(re.escape(kw), s, re.I) and text.norm(s) not in seen:
                add(f"Qual é a relação entre {kw} e {topic}?", s)
                break
    for kw in keywords:  # reforço: lacunas (cloze) se ainda faltar cartão
        if len(cards) >= minimum:
            break
        for s in sents:
            q = _cloze(s, kw) if len(s) <= 220 else None
            if q and text.norm(kw) not in seen:
                add(q, kw)
                break
    for s in sents:  # último recurso: fatos soltos
        if len(cards) >= minimum:
            break
        if len(s) <= 220:
            add(f"Cite um fato sobre {topic}.", s)
    return cards


def study(topic, gathered=None, include_news=True):
    topic = text.canon(topic)
    if not topic:
        return {"ok": False, "topic": topic, "error": "tema vazio"}
    feeds = db.get_setting("rss_feeds", config.DEFAULT_FEEDS)
    if gathered is not None:
        data = gathered
    elif include_news:
        data = research.gather(topic, feeds)
    else:
        data = research.gather(topic, feeds, include_news=False)
    wiki, ddg = data.get("wikipedia"), data.get("duckduckgo")
    rejected = list(data.get("rejected") or [])
    # defesa em profundidade: só aceita resumo cujo artigo realmente trata do tema
    if wiki and not research.relevant(topic, wiki.get("title", ""), wiki.get("extract", "")):
        rejected.append(wiki.get("title", ""))
        wiki = None
    if ddg and not (ddg.get("abstract") and research.relevant(topic, ddg.get("heading", ""), ddg["abstract"])):
        ddg = None
    web = []
    for w in (data.get("web") or []):
        snippet = research.clean_snippet(w.get("snippet", ""))
        if snippet and research.relevant(topic, w.get("title", ""), snippet, head=10**6):
            web.append(dict(w, snippet=snippet))
    web = web[:4]
    news = research.rank_news(topic, list(data.get("news") or []) + list(data.get("rss") or []), 10) if include_news else []
    pieces, sources = [], []
    if wiki:
        pieces.append(wiki["extract"])
        sources.append("wikipedia")
    if ddg:
        pieces.append(ddg["abstract"])
        sources.append("duckduckgo")
    if web and not wiki:  # trechos da web só entram quando a Wikipedia não bateu com o tema
        pieces.append(" ".join(w["snippet"].rstrip(".") + "." for w in web))
        sources.append("web")
    outlets = {n["source"] for n in news if n.get("source")}
    news_text = ". ".join(
        (text.strip_outlets(n["title"], outlets).rstrip(".") + ". " + text.strip_outlets(n.get("summary", ""), outlets)).strip()
        for n in news
        if n.get("title")
    )
    if news:
        sources.append(f"{len(news)} notícias")
    body = " ".join(pieces)
    if not body and not news_text:
        why = f" (a Wikipedia só trouxe '{rejected[0]}', que não trata de '{topic}')" if rejected else ""
        return {"ok": False, "topic": topic, "error": "sem fonte relevante acessível agora" + why, "rejected": rejected}

    ref_sents = text.sentences(body)
    if wiki and wiki.get("extract"):
        first_paragraph = re.split(r"\n\s*\n", wiki["extract"].strip(), maxsplit=1)[0]
        wiki_lead = text.sentences(first_paragraph, min_len=12, max_len=500)
        if wiki_lead:
            ref_sents = wiki_lead + [s for s in ref_sents if text.norm(s) not in {text.norm(x) for x in wiki_lead}]
    news_sents = text.sentences(news_text, min_len=20)
    all_sents = ref_sents + news_sents
    source_tag = "wikipedia" if wiki else ("duckduckgo" if ddg else ("web" if web else "noticias"))

    definition = ""
    learned = 0
    if ref_sents:
        # sem Wikipedia, a definição é o 1º trecho que realmente cita o tema
        first = next((s for s in ref_sents if research.relevant(topic, "", s, head=10**6)), ref_sents[0])
        ref_sents = [first] + [s for s in ref_sents if s is not first]
        m = _IS.match(first.rstrip(". "))
        if m and _related(m["s"], topic):
            definition = f"{topic} é {m['o'].strip()}."
            brain.learn(topic, "é", m["o"].strip(), source_tag, 1.0)
        else:
            definition = first
            brain.learn(topic, "definição", first, source_tag, 1.0)
        learned += 1
    facts = extract_facts(topic, ref_sents[1:])
    for s, r, o in facts:
        if brain.learn(s, r, o, source_tag, 1.0):
            learned += 1

    # termos técnicos vêm primeiro das definições (Wikipedia/DuckDuckGo); notícias só completam
    kws = text.top_keywords(ref_sents, exclude=topic, k=8)
    if len(kws) < 8:
        have = {text.norm(k) for k in kws}
        kws += [k for k in text.top_keywords(news_sents, exclude=topic, k=8) if text.norm(k) not in have][: 8 - len(kws)]
    for kw in kws:
        if brain.learn(topic, "relaciona-se com", kw, source_tag, 1.0):
            learned += 1
        db.save_knowledge("conceito", kw, f"Relacionado a {topic}.", topic)

    for n in news:
        if n.get("title"):
            db.save_knowledge("manchete", n["title"], text.norm(topic), n.get("source") or "rss")

    summary_sents = text.summarize(body or news_text, 3)
    summary = text.dedupe_text(" ".join(summary_sents))
    if summary:
        db.save_knowledge("resumo", topic, summary, ", ".join(sources))

    cards = flashcards(topic, definition, ref_sents or all_sents, kws, facts)
    for q, a in cards:
        db.save_knowledge("flashcard", q, a, topic)

    links = []
    if wiki:
        links.append({"label": "pt.wikipedia.org", "url": wiki.get("url") or research.wiki_url(wiki["title"]), "title": wiki["title"]})
    if ddg and ddg.get("url"):
        links.append({"label": "duckduckgo.com", "url": ddg["url"], "title": ddg.get("heading", topic)})
    for w in web[:3]:
        links.append({"label": w["domain"], "url": w["url"], "title": w["title"]})
    for n in news[:3]:
        if n.get("link"):
            links.append({"label": n.get("source") or "notícia", "url": n["link"], "title": n.get("title", "")})

    return {
        "ok": True,
        "topic": topic,
        "links": links,
        "definition": definition,
        "summary": summary,
        "flashcards": cards,
        "concepts": kws,
        "learned": learned,
        "sources": sources,
        "rejected": rejected,
    }


def describe(result):
    if not result["ok"]:
        return f"Não consegui estudar '{result['topic']}': {result['error']}."
    lead = text.dedupe_text(result["summary"] or result["definition"])
    lines = [text.clip_sentences(lead, 520)] if lead else []
    if result["concepts"]:
        lines.append("Conceitos: " + ", ".join(result["concepts"][:6]) + ".")
    lines.append(
        f"Registrei {text.plural(result['learned'], 'fato', 'fatos')} no grafo e "
        f"{text.plural(len(result['flashcards']), 'flashcard', 'flashcards')}."
    )
    if result.get("rejected") and "wikipedia" not in result["sources"]:
        lines.append(
            f"Obs.: a Wikipedia só trouxe '{result['rejected'][0]}', que não trata de '{result['topic']}'; "
            "usei outras fontes."
        )
    return "\n".join(lines)


def queue():
    return list(db.get_setting("study_topics", []))


def queue_add(topic):
    topic = text.canon(topic)
    items = queue()
    if text.norm(topic) not in [text.norm(i) for i in items]:
        items.append(topic)
        db.set_setting("study_topics", items)
        return True
    return False


def queue_remove(topic):
    key = text.norm(text.canon(topic))
    items = queue()
    kept = [i for i in items if text.norm(i) != key]
    db.set_setting("study_topics", kept)
    return len(kept) != len(items)


def run_queue():
    return [study(t) for t in queue()]
