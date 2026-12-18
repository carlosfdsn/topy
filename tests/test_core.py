import random

from topy import agents, brain, db, engine, replies, study, text, timeparse
from datetime import datetime


def test_learn_increments_weight(env):
    a = brain.learn("Python", "é", "uma linguagem de programação", "t", 1.0)
    b = brain.learn("python", "é", "Uma Linguagem de Programação", "t", 1.0)
    assert a == b
    assert db.row("SELECT weight FROM edges WHERE id=?", (a,))["weight"] == 2.0


def test_define_from_memory_never_calls_news(env):
    brain.learn("Python", "é", "uma linguagem de programação", "t", 2.0)
    r = engine.handle("o que é python?")
    assert r["text"].startswith("Python é uma linguagem")
    assert r["intent"] == "definir"
    r2 = engine.handle("o que é blockchain")
    assert "Ainda não tenho" in r2["text"]
    assert env == []


def test_direct_intents_never_call_news(env):
    cases = {"oi": "saudacao", "quem é você": "identidade", "ajuda": "ajuda", "tchau": "despedida", "obrigado": "agradecimento", "e ai": "saudacao"}
    for msg, intent in cases.items():
        assert engine.handle(msg)["intent"] == intent, msg
    assert env == []


def test_news_only_when_expected(env):
    engine.handle("pesquise bitcoin")
    engine.handle("PETR4 hoje")
    engine.handle("como está o dólar")
    assert len(env) == 3
    before = len(env)
    engine.handle("banana azul")
    engine.handle("qual a capital da França")
    assert len(env) == before


def test_teach_and_reinforce(env):
    r1 = engine.handle("aprenda que Rust é uma linguagem focada em segurança")
    assert r1["text"].startswith("Anotado")
    r2 = engine.handle("aprenda que Rust é uma linguagem focada em segurança")
    assert r2["text"].startswith("Reforcei")
    assert "segurança" in engine.handle("o que é rust")["text"]


def test_feedback_adjusts_weights_and_examples(env):
    brain.learn("Go", "é", "uma linguagem compilada", "t", 1.0)
    r = engine.handle("o que é go")
    eid = db.row("SELECT id FROM edges WHERE subject='go'")["id"]
    before = db.row("SELECT weight FROM edges WHERE id=?", (eid,))["weight"]
    replies.feedback(r["id"], -1)
    assert db.row("SELECT weight FROM edges WHERE id=?", (eid,))["weight"] < before
    g = engine.handle("opaaa")
    assert g["intent"] == "saudacao"
    replies.feedback(g["id"], 1)
    assert db.row("SELECT 1 AS x FROM intent_examples WHERE text='opaaa'")


def test_timeparse():
    now = datetime(2026, 12, 17, 22, 58)
    body, due = timeparse.parse_when("ligar pro João amanhã às 9h", now)
    assert body == "ligar pro João" and due == datetime(2026, 12, 18, 9, 0)
    assert timeparse.parse_when("beber água em 30 minutos", now)[1] == datetime(2026, 12, 17, 23, 28)
    assert timeparse.parse_when("treinar às 8h", now)[1] == datetime(2026, 12, 18, 8, 0)
    assert timeparse.parse_when("reunião sexta às 14:30", now)[1] == datetime(2026, 12, 18, 14, 30)
    assert timeparse.parse_when("comprar pão", now)[1] is None


def test_reminder_flow(env):
    r = engine.handle("lembre-me de pagar a conta amanhã às 10h")
    assert "Lembrete #1" in r["text"]
    assert "pagar a conta" in engine.handle("meus lembretes")["text"]
    assert "salva" in engine.handle("anote que a senha do wifi está na geladeira")["text"]


GATHERED = {
    "wikipedia": {
        "title": "Python",
        "extract": (
            "Python é uma linguagem de programação de alto nível e de propósito geral. "
            "Foi criada por Guido van Rossum e lançada em 1991 com foco em legibilidade. "
            "A linguagem suporta programação orientada a objetos, funcional e imperativa. "
            "O interpretador Python possui bibliotecas padrão extensas para dados e redes."
        ),
        "url": "",
    },
    "duckduckgo": None,
    "news": [{"title": "Python ganha novo recurso de desempenho", "summary": "Interpretador mais rápido.", "link": "", "source": "Teste", "date": ""}],
    "rss": [],
}


def test_study_extracts_facts_summary_cards(env):
    res = study.study("Python", GATHERED)
    assert res["ok"] and res["learned"] >= 3
    assert res["summary"] and res["flashcards"]
    assert brain.define("python")[0].startswith("Python é uma linguagem")
    assert db.list_knowledge("flashcard")
    assert db.list_knowledge("resumo")
    assert db.row("SELECT 1 AS x FROM edges WHERE relation='criado por'")
    out = engine.handle("o que é python")["text"]
    assert out.count("Python é") == 1 and "Manchete" not in out


def test_study_command_uses_research(env, monkeypatch):
    from topy import research

    monkeypatch.setattr(research, "gather", lambda t, feeds=None: GATHERED)
    r = engine.handle("estude sobre Python")
    assert r["intent"] == "estudar" and r["text"].startswith("Python é uma linguagem")
    assert r["sources"] and r["sources"][0]["url"].startswith("https://pt.wikipedia.org/")


def test_study_without_sources(env):
    res = study.study("Nada", {"wikipedia": None, "duckduckgo": None, "news": [], "rss": []})
    assert not res["ok"]


def test_debate_uses_graph_slots(env):
    study.study("Python", GATHERED)
    res = agents.debate("Python", rounds=2, rng=random.Random(3))
    assert not res["empty"] and len(res["turns"]) >= 6
    assert len({t["agent"] for t in res["turns"]}) == 5
    assert all("{" not in t["text"] for t in res["turns"])
    assert len({t["text"] for t in res["turns"]}) == len(res["turns"])
    assert db.list_knowledge("conceito")
    assert db.row("SELECT COUNT(*) AS c FROM debates")["c"] == 1


def test_debate_empty_topic(env):
    res = agents.debate("assunto desconhecido")
    assert res["empty"]
    assert "estude sobre" in agents.render(res)


def test_summarize_and_keywords():
    t = ("Redes neurais aprendem padrões em dados. Elas usam camadas de neurônios artificiais conectados. "
         "O treinamento ajusta pesos com gradiente descendente. Aplicações incluem visão e linguagem natural.")
    assert 1 <= len(text.summarize(t, 2)) <= 2
    assert text.top_keywords(text.sentences(t), exclude="redes neurais", k=3)


def test_noise_filter():
    for t in ("2026", "2027", "1991", "12,5%", "massa", "mano", "tipo", "cara", "número", "escola", "regional", "caso", "coisa", "porta", "de boa"):
        assert text.is_noise(t), t
    for t in ("Python", "redes neurais", "B3", "gpt4", "Guido van Rossum"):
        assert not text.is_noise(t), t


def test_study_and_agents_never_save_noise(env):
    gathered = dict(GATHERED)
    gathered["wikipedia"] = dict(
        GATHERED["wikipedia"],
        extract=GATHERED["wikipedia"]["extract"] + " Em 2026 e 2027 o caso da escola regional virou coisa de porta em porta, tipo massa, mano.",
    )
    study.study("Python", gathered)
    agents.debate("Python", rounds=2, rng=random.Random(3))
    terms = [r["term"] for r in db.list_knowledge("conceito")]
    assert terms and not [t for t in terms if text.is_noise(t)]
    assert not db.list_knowledge("giria")
    assert not [r for r in db.rows("SELECT name FROM nodes") if text.is_noise(r["name"])]
    assert not [r for r in db.rows("SELECT object FROM edges WHERE relation='relaciona-se com'") if text.is_noise(r["object"])]


def test_limpar_ruido_command_and_api(env):
    from fastapi.testclient import TestClient

    from topy.main import app

    now = db.stamp()
    for n in ("2026", "massa", "escola", "Python"):
        db.run("INSERT INTO nodes(norm,name,created_at) VALUES(?,?,?)", (text.norm(n), n, now))
    db.run("INSERT INTO edges(subject,relation,object,source,updated_at) VALUES('python','relaciona-se com','mano','wikipedia',?)", (now,))
    db.run("INSERT INTO edges(subject,relation,object,source,updated_at) VALUES('massa','é','algo','wikipedia',?)", (now,))
    db.run("INSERT INTO edges(subject,relation,object,source,updated_at) VALUES('fantasma','é','algo','wikipedia',?)", (now,))
    db.run("INSERT INTO edges(subject,relation,object,source,updated_at) VALUES('escola','é','um lugar','usuario',?)", (now,))
    db.save_knowledge("giria", "massa", "legal", "debate")
    db.run("INSERT INTO knowledge(kind,term,text,source,created_at) VALUES('conceito','2026','x','t',?)", (now,))
    r = engine.handle("limpar ruído")
    assert r["intent"] == "limpeza" and "Limpei" in r["text"]
    assert {x["norm"] for x in db.rows("SELECT norm FROM nodes")} == {"python", "escola"}  # 'escola' tem fato do usuário
    assert db.row("SELECT 1 AS x FROM edges WHERE subject='escola'")
    assert not db.row("SELECT 1 AS x FROM edges WHERE subject IN ('massa','fantasma') OR object='mano'")
    assert not db.list_knowledge("giria") and not db.list_knowledge("conceito")
    assert "sem ruído" in engine.handle("limpe ruido")["text"]
    c = TestClient(app)
    assert c.post("/api/knowledge/clean", json={}).json()["removed"] == {"nodes": 0, "edges": 0, "knowledge": 0}


def test_direct_replies_and_sources(env):
    brain.learn("Python", "é", "uma linguagem", "wikipedia", 1.0)
    d = engine.handle("o que é python")
    assert d["text"].startswith("Python é") and d["sources"][0]["url"].endswith("/wiki/Python")
    n = engine.handle("pesquise bitcoin")
    assert n["text"].startswith("Manchete sobre bitcoin") and "Notícias sobre" not in n["text"]
    assert all(s["url"].startswith(("http://", "https://")) for s in n["sources"])
    assert engine.link("x", "javascript:alert(1)") is None
    assert not engine.handle("ajuda")["text"].startswith("Eu sou")
