import random

from fastapi.testclient import TestClient

from topy import agents, brain, context, db, engine, history, research, study, text
from topy.main import app

PYTHON_WIKI = {
    "title": "Python",
    "extract": "Python é uma linguagem de programação de alto nível, interpretada e de propósito geral. "
    "Foi criada por Guido van Rossum e lançada em 1991 com foco em legibilidade.",
    "url": "",
}


class FakeResp:
    def __init__(self, data=None, body=""):
        self._d, self.text, self.content = data, body, body.encode()

    def json(self):
        return self._d


def wiki_payload(*pages):
    return {"query": {"pages": {str(i): {**p, "index": i + 1} for i, p in enumerate(pages)}}}


# ---------- relevância (item 2) ----------
def test_relevance_rejects_generic_articles():
    assert not research.relevant("FastAPI", "Python", PYTHON_WIKI["extract"])
    assert not research.relevant("segurança de APIs", "Gerenciamento de API", "Gerenciamento de API é o processo de publicar APIs.")
    assert research.relevant("FastAPI", "FastAPI", "FastAPI é um framework web moderno para construir APIs com Python.")
    assert research.relevant("segurança de APIs", "Segurança de API", "A segurança de APIs protege interfaces expostas.")
    assert research.relevant("redes neurais", "Rede neural artificial", "Uma rede neural artificial é um modelo computacional.")
    assert research.relevant("Python", "Python", PYTHON_WIKI["extract"])
    assert not research.relevant("API", "Apicultura", "Apicultura é a criação de abelhas.")


def test_wikipedia_picks_first_relevant_candidate(monkeypatch):
    pages = wiki_payload(
        {"title": "Python", "extract": PYTHON_WIKI["extract"], "fullurl": "u1"},
        {"title": "FastAPI", "extract": "FastAPI é um framework web para APIs em Python.", "fullurl": "u2"},
    )
    monkeypatch.setattr(research, "_get", lambda url, params=None: FakeResp(pages))
    rejected = []
    page = research.wikipedia("FastAPI", rejected)
    assert page["title"] == "FastAPI" and rejected == ["Python"]
    only_python = wiki_payload({"title": "Python", "extract": PYTHON_WIKI["extract"], "fullurl": "u1"})
    monkeypatch.setattr(research, "_get", lambda url, params=None: FakeResp(only_python))
    rej = []
    assert research.wikipedia("FastAPI", rej) is None and rej == ["Python"]


def test_study_never_uses_wrong_wikipedia_article(env):
    gathered = {"wikipedia": PYTHON_WIKI, "duckduckgo": None, "web": [], "rejected": [], "news": [], "rss": []}
    res = study.study("FastAPI", gathered)
    assert not res["ok"] and "Python" in res["error"]
    assert not db.row("SELECT 1 AS x FROM edges WHERE subject='fastapi'")


def test_study_combines_filtered_web_snippets(env):
    web = [
        {"title": "FastAPI", "snippet": "FastAPI é um framework web moderno e rápido para construir APIs com Python.", "url": "https://fastapi.tiangolo.com/", "domain": "fastapi.tiangolo.com"},
        {"title": "Receitas de bolo", "snippet": "Bolo de cenoura fofinho com cobertura de chocolate.", "url": "https://bolos.example/", "domain": "bolos.example"},
    ]
    res = study.study("FastAPI", {"wikipedia": PYTHON_WIKI, "duckduckgo": None, "web": web, "rejected": ["Python"], "news": [], "rss": []})
    assert res["ok"] and "web" in res["sources"] and "wikipedia" not in res["sources"]
    assert res["definition"].startswith("FastAPI é um framework")
    assert [l["label"] for l in res["links"]] == ["fastapi.tiangolo.com"]
    assert "Obs.: a Wikipedia só trouxe 'Python'" in study.describe(res)
    assert db.row("SELECT source FROM edges WHERE subject='fastapi' LIMIT 1")["source"] == "web"


def test_web_ranking_prefers_official_sources():
    items = [
        {"title": "FastAPI tutorial", "snippet": "FastAPI para iniciantes.", "url": "https://blog.example/a", "domain": "blog.example"},
        {"title": "FastAPI", "snippet": "Documentação do FastAPI.", "url": "https://fastapi.tiangolo.com/", "domain": "fastapi.tiangolo.com"},
        {"title": "Pinterest FastAPI", "snippet": "FastAPI ideias.", "url": "https://pinterest.com/x", "domain": "pinterest.com"},
        {"title": "Outro assunto", "snippet": "Nada a ver.", "url": "https://x.example/", "domain": "x.example"},
    ]
    ranked = research.rank_web("FastAPI", items)
    assert ranked[0]["domain"] == "fastapi.tiangolo.com"
    assert "x.example" not in [i["domain"] for i in ranked] and ranked[-1]["domain"] == "pinterest.com"


def test_parse_web_decodes_redirects():
    html = (
        '<div class="result results_links"><a rel="nofollow" class="result__a" '
        'href="//duckduckgo.com/l/?uddg=https%3A%2F%2Ffastapi.tiangolo.com%2F&amp;rut=1">FastAPI</a>'
        '<a class="result__snippet" href="x">Framework <b>web</b> moderno.</a></div>'
        '<div class="result"><a class="result__a" href="javascript:alert(1)">x</a><a class="result__snippet">y</a></div>'
    )
    out = research.parse_web(html)
    assert out == [{"title": "FastAPI", "snippet": "Framework web moderno.", "url": "https://fastapi.tiangolo.com/", "domain": "fastapi.tiangolo.com"}]


def test_pesquise_shows_top_headlines_in_text(env, monkeypatch):
    items = [
        {"title": "Bitcoin passa de US$ 100 mil", "summary": "", "link": "https://a.example/1", "source": "Valor", "date": ""},
        {"title": "Mercado de café sobe", "summary": "", "link": "https://a.example/2", "source": "Folha", "date": ""},
        {"title": "ETF de bitcoin recebe aprovação", "summary": "", "link": "https://a.example/3", "source": "InfoMoney", "date": ""},
        {"title": "Bitcoin: analistas veem nova alta", "summary": "", "link": "https://a.example/4", "source": "Exame", "date": ""},
        {"title": "Receita de bolo", "summary": "", "link": "https://a.example/5", "source": "Cozinha", "date": ""},
    ]
    monkeypatch.setattr(research, "news", lambda q, limit=6: items)
    r = engine.handle("pesquise bitcoin")
    lines = r["text"].splitlines()
    assert len(lines) == 3 and all(l.startswith("• ") and "itcoin" in l for l in lines)
    assert "Mais " not in r["text"] and "café" not in r["text"]
    assert len(r["sources"]) >= 3


# ---------- ruído (item 3) ----------
def test_outlets_and_headline_words_are_noise():
    for t in ("Suno - Investimentos Inteligentes", "Clube FII News", "InfoMoney", "Valor Econômico", "anuncia", "descubra", "saiba", "veja",
              "novos", "novo", "divulga", "inteligentes", "valor", "milhões", "bilhão"):
        assert text.is_noise(t), t
    for t in ("Python", "FII", "fundos imobiliários", "investimentos"):
        assert not text.is_noise(t), t


def test_strip_outlets():
    assert text.strip_outlets("Bitcoin sobe 5% - Suno - Investimentos Inteligentes") == "Bitcoin sobe 5%"
    assert text.strip_outlets("Clube FII News: FIIs pagam dividendos") == "FIIs pagam dividendos"
    assert text.strip_outlets("IPCA acelera Portal X", sources=["Portal X"]) == "IPCA acelera"


def test_study_news_outlets_and_headline_filler_never_stored(env):
    news = [
        {"title": "FIIs anunciam novos dividendos - Suno - Investimentos Inteligentes", "summary": "Descubra quanto vai pagar. Clube FII News", "link": "", "source": "Suno", "date": ""},
        {"title": "Saiba como os FIIs divulgam milhões em dividendos", "summary": "Veja o valor de bilhão. Clube FII News", "link": "", "source": "Clube FII News", "date": ""},
    ]
    gathered = {"wikipedia": {"title": "Fundo de investimento imobiliário", "extract": "Fundo de investimento imobiliário é um fundo que investe em imóveis e recebíveis. Os FIIs distribuem rendimentos mensais aos cotistas.", "url": ""},
                "duckduckgo": None, "web": [], "rejected": [], "news": news, "rss": []}
    study.study("fundo de investimento imobiliário", gathered)
    bad = ("suno", "clube", "anunciam", "novos", "descubra", "saiba", "veja", "milhoes", "bilhao", "valor", "inteligentes", "divulgam")
    stored = [r["name"] for r in db.rows("SELECT name FROM nodes")] + [r["term"] for r in db.list_knowledge("conceito")] + [
        r["object"] for r in db.rows("SELECT object FROM edges WHERE relation='relaciona-se com'")]
    assert stored and not [t for t in stored if any(b in text.fold(t).split() or b in text.fold(t) for b in bad)]


def test_limpar_ruido_removes_outlets_and_headline_words(env):
    now = db.stamp()
    for n in ("Suno - Investimentos Inteligentes", "Clube FII News", "anuncia", "valor", "Python"):
        db.run("INSERT INTO nodes(norm,name,created_at) VALUES(?,?,?)", (text.norm(n), n, now))
        db.run("INSERT INTO edges(subject,relation,object,source,updated_at) VALUES(?,?,?,?,?)", (text.norm(n), "relaciona-se com", "novos", "estudo", now))
    db.run("INSERT INTO knowledge(kind,term,text,source,created_at) VALUES('conceito','divulga','x','t',?)", (now,))
    r = engine.handle("limpar ruído")
    assert "Limpei 4 nó(s)" in r["text"]
    assert {x["norm"] for x in db.rows("SELECT norm FROM nodes")} == {"python"}
    assert not db.list_knowledge("conceito")
    assert not db.row("SELECT 1 AS x FROM edges WHERE object='novos'")


# ---------- agentes (item 4) ----------
def test_train_researches_and_agents_use_only_clean_material(env):
    brain.learn("Python", "é", "uma linguagem de programação de alto nível", "wikipedia", 1.0)
    for i, f in enumerate(("foi criada por Guido van Rossum", "foi lançada em 1991", "tem tipagem dinâmica")):
        brain.learn("Python", "relaciona-se com" if i == 99 else "é", f"uma coisa {i} sobre linguagem de programação interpretada", "wikipedia", 1.0)
    for c in ("interpretador", "legibilidade", "massa", "2026", "Suno", "novos"):
        db.run("INSERT OR IGNORE INTO nodes(norm,name,created_at) VALUES(?,?,?)", (text.norm(c), c, db.stamp()))
        db.run("INSERT OR IGNORE INTO edges(subject,relation,object,source,updated_at) VALUES('python','relaciona-se com',?,'estudo',?)", (c, db.stamp()))
    db.save_knowledge("manchete", "Python 3.14 traz melhorias de desempenho - Suno - Investimentos Inteligentes", "python", "Suno")
    db.save_knowledge("manchete", "Saiba", "python", "x")
    calls = []

    def researcher(topic):
        calls.append(topic)
        return {"ok": True, "links": [{"label": "pt.wikipedia.org", "url": "https://pt.wikipedia.org/wiki/Python", "title": "Python"}]}

    res = agents.train("Python", rounds=3, rng=random.Random(7), researcher=researcher)
    assert calls == ["Python"] and res["studied"] and res["links"][0]["label"] == "pt.wikipedia.org"
    ctx = agents.context("Python")
    assert not [c for c in ctx["concepts"] if text.is_noise(c)] and "interpretador" in ctx["concepts"]
    assert ctx["headlines"] == []  # sem conceito do grafo na manchete, ela não entra no debate
    assert res["turns"] and not res.get("empty")
    spoken = " ".join(t["text"] for t in res["turns"])
    for bad in ("Suno", "2026", "novos", "…"):
        assert bad not in spoken, bad
    assert not [r for r in db.list_knowledge("conceito") if text.is_noise(r["term"])] and not db.list_knowledge("giria")
    assert all(any(k in t["text"] for k in ("Python", "linguagem", "interpretador", "legibilidade")) for t in res["turns"])
    agents.train("Python", rounds=1, rng=random.Random(1), researcher=researcher)
    assert calls == ["Python"]  # pesquisa recente: não repete


# ---------- histórico (item 5) ----------
def test_history_persists_clears_and_reopens(env):
    c = TestClient(app)
    assert c.get("/api/chat/history").json()["messages"] == []
    c.post("/api/chat", json={"message": "oi"})
    ajuda = c.post("/api/chat", json={"message": "ajuda"}).json()
    msgs = c.get("/api/chat/history").json()["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant", "user", "assistant"]
    assert msgs[0]["text"] == "oi" and msgs[1]["extra"]["id"] and msgs[3]["extra"]["data"]["help"][0]["title"] == "Estudo & Memória"
    assert msgs[3]["extra"]["id"] == ajuda["id"] and msgs[0]["time"][:4].isdigit()
    first = c.get("/api/chat/history").json()["conversation_id"]

    new = c.post("/api/conversations/new", json={}).json()["conversation_id"]
    assert new != first and c.get("/api/chat/history").json()["messages"] == []
    assert c.post("/api/conversations/new", json={}).json()["conversation_id"] == new  # vazia: reaproveita
    lst = c.get("/api/conversations").json()
    assert [i["id"] for i in lst["items"]] == [first] and lst["items"][0]["count"] == 4 and lst["items"][0]["title"] == "oi"

    reopened = c.post("/api/conversations/open", json={"id": first}).json()
    assert len(reopened["messages"]) == 4 and c.get("/api/chat/history").json()["conversation_id"] == first
    c.post("/api/chat", json={"message": "tchau"})
    assert len(c.get("/api/chat/history").json()["messages"]) == 6

    assert c.post("/api/conversations/open", json={"id": 9999}).status_code == 404
    assert c.post("/api/conversations/delete", json={"id": first}).json() == {"ok": True}
    assert c.get("/api/conversations").json()["items"] == []
    assert c.get("/api/chat/history").json()["messages"] == []
    assert c.post("/api/conversations/delete", json={"id": first}).status_code == 404


def test_history_guard_and_notifications(env):
    from topy import routines

    c = TestClient(app)
    assert c.post("/api/conversations/new", content="{}", headers={"content-type": "text/plain"}).status_code == 415
    assert c.post("/api/conversations/new", json={}, headers={"origin": "https://evil.com"}).status_code == 403
    routines.push("lembrete", "Lembrete", "beber água")
    assert c.get("/api/notifications").json()["items"]
    assert history.messages()[-1]["text"] == "Lembrete\nbeber água"


# ---------- localização na memória (item 6) ----------
def test_onde_estou_uses_detected_location_unless_saved_manually(env, monkeypatch):
    monkeypatch.setattr(context, "reverse", lambda lat, lon: "Jaboatão dos Guararapes, Pernambuco")
    assert "Ainda não sei onde você está" in engine.handle("onde estou?")["text"]
    context.set_session_location(-8.11, -35.01)
    r = engine.handle("onde estou?")["text"]
    assert r == "Pela sua localização atual, você está em Jaboatão dos Guararapes, Pernambuco (pelo GPS do navegador)."
    context.set_session_location(-8.11, -35.01, "Olinda, PE", "ip")
    assert "Olinda, PE (pelo seu IP (aproximado))" in engine.handle("onde estou")["text"]
    assert engine.handle("qual minha cidade?")["intent"] == "localizacao"
    engine.handle("aprenda que eu moro em Caruaru")  # fato salvo manualmente vence a detecção
    assert "Pelo que você me ensinou: eu moro em Caruaru." == engine.handle("onde eu moro?")["text"]
    monkeypatch.setattr(context, "geocode", lambda c: {"name": "Sobral, Ceará", "lat": -3.7, "lon": -40.3})
    engine.handle("minha cidade é Sobral")
    assert "Você me disse que sua cidade é Sobral, Ceará." == engine.handle("onde estou?")["text"]


# ---------- marca (item 1) ----------
def test_brand_colors_in_ui():
    css = (__import__("pathlib").Path(__file__).parents[1] / "topy" / "static" / "index.html").read_text(encoding="utf-8")
    for token in ("#7B84D6", "#6670C7", "rgba(123,132,214,.14)", "#FF4D6D"):
        assert token in css, token
