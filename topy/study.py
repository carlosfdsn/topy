import re

from . import brain, config, db, research, text

_IS = re.compile(r"^(?P<s>[^,.;:()]{2,60}?)\s+(?P<v>é|foi|são|era)\s+(?P<o>.{8,240})$")
_CREATED = re.compile(
    r"\b(?:fundad[oa]|criad[oa]|lançad[oa]|criou|fundou|lançou|desenvolvid[oa])\s+"
    r"(?P<p>em|por|pela|pelo)\s+(?P<o>[^,.;]{3,60})",
    re.I,
)


def _related(subject, topic):
    a, b = text.norm(subject), text.norm(topic)
    return bool(a) and (b in a or a in b)


def extract_facts(topic, sents):
    out = []
    for s in sents:
        m = _IS.match(s.rstrip(". "))
        if m and _related(m["s"], topic) and len(out) < 3:
            out.append((topic, "é", m["o"].strip()))
        c = _CREATED.search(s)
        if c:
            rel = "criado em" if c["p"].lower() == "em" else "criado por"
            out.append((topic, rel, c["o"].strip()))
    return out


def _cloze(sentence, keyword):
    pat = re.compile(re.escape(keyword), re.I)
    if not pat.search(sentence):
        return None
    return pat.sub("_____", sentence, count=1)


def flashcards(topic, definition, sents, keywords, limit=5):
    cards = []
    if definition:
        cards.append((f"O que é {topic}?", definition))
    for kw in keywords:
        for s in sents:
            if len(s) > 220 or text.norm(topic) in text.norm(s) and len(s) > 160:
                continue
            q = _cloze(s, kw)
            if q:
                cards.append((q, kw))
                break
        if len(cards) >= limit:
            break
    return cards[:limit]


def study(topic, gathered=None):
    topic = text.canon(topic)
    if not topic:
        return {"ok": False, "topic": topic, "error": "tema vazio"}
    feeds = db.get_setting("rss_feeds", config.DEFAULT_FEEDS)
    data = gathered if gathered is not None else research.gather(topic, feeds)
    wiki, ddg = data.get("wikipedia"), data.get("duckduckgo")
    news = list(data.get("news") or []) + list(data.get("rss") or [])
    pieces, sources = [], []
    if wiki:
        pieces.append(wiki["extract"])
        sources.append("wikipedia")
    if ddg and ddg.get("abstract"):
        pieces.append(ddg["abstract"])
        sources.append("duckduckgo")
    news_text = ". ".join(
        (n["title"].rstrip(".") + ". " + n["summary"]).strip() for n in news if n.get("title")
    )
    if news:
        sources.append(f"{len(news)} notícias")
    body = " ".join(pieces)
    if not body and not news_text:
        return {"ok": False, "topic": topic, "error": "sem fontes acessíveis agora"}

    ref_sents = text.sentences(body)
    news_sents = text.sentences(news_text, min_len=20)
    all_sents = ref_sents + news_sents
    source_tag = "wikipedia" if wiki else ("duckduckgo" if ddg else "noticias")

    definition = ""
    learned = 0
    if ref_sents:
        first = ref_sents[0]
        m = _IS.match(first.rstrip(". "))
        if m and _related(m["s"], topic):
            definition = f"{topic} é {m['o'].strip()}."
            brain.learn(topic, "é", m["o"].strip(), source_tag, 1.0)
        else:
            definition = first
            brain.learn(topic, "definição", first, source_tag, 1.0)
        learned += 1
    for s, r, o in extract_facts(topic, ref_sents[1:]):
        if brain.learn(s, r, o, source_tag, 1.0):
            learned += 1

    kws = text.top_keywords(all_sents, exclude=topic, k=8)
    for kw in kws:
        if brain.learn(topic, "relaciona-se com", kw, source_tag, 1.0):
            learned += 1
        db.save_knowledge("conceito", kw, f"Relacionado a {topic}.", topic)

    for n in news:
        if n.get("title"):
            db.save_knowledge("manchete", n["title"], text.norm(topic), n.get("source") or "rss")

    summary_sents = text.summarize(body or news_text, 3)
    summary = " ".join(summary_sents)
    if summary:
        db.save_knowledge("resumo", topic, summary, ", ".join(sources))

    cards = flashcards(topic, definition, ref_sents or all_sents, kws)
    for q, a in cards:
        db.save_knowledge("flashcard", q, a, topic)

    links = []
    if wiki:
        links.append({"label": "pt.wikipedia.org", "url": wiki.get("url") or research.wiki_url(wiki["title"]), "title": wiki["title"]})
    if ddg and ddg.get("url"):
        links.append({"label": "duckduckgo.com", "url": ddg["url"], "title": ddg.get("heading", topic)})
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
    }


def describe(result):
    if not result["ok"]:
        return f"Não consegui estudar '{result['topic']}': {result['error']}."
    lead = result["summary"] or result["definition"]
    lines = [text.clip(lead, 520)] if lead else []
    if result["concepts"]:
        lines.append("Conceitos: " + ", ".join(result["concepts"][:6]) + ".")
    lines.append(
        f"Registrei {result['learned']} fatos no grafo e {len(result['flashcards'])} flashcards."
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
