import threading

from fastapi.testclient import TestClient

from topy import autonomous, autonomy, brain, context, engine, research, text
from topy.main import _start_autonomy_loop, _stop_autonomy_loop, app


def test_dedupe_removes_near_duplicate_sentences():
    summary = text.dedupe_text(
        "Neymar é um futebolista brasileiro conhecido mundialmente. "
        "Neymar é um jogador de futebol brasileiro conhecido mundialmente. "
        "Ele atua como atacante."
    )
    assert summary.count("Neymar") == 1
    assert "atacante" in summary


def test_research_rejects_seo_snippets():
    assert research.clean_snippet("Veja seus indicadores e clique aqui para conferir") == ""
    assert research.clean_snippet("Python é uma linguagem de programação")


def test_status_do_pc(env):
    result = engine.handle("status do pc")
    assert result["intent"] == "status_pc"
    assert "Sistema:" in result["text"]
    assert "Disco principal:" in result["text"]


def test_quem_eu_sou_combines_saved_facts_and_location(env, monkeypatch):
    brain.learn("usuario", "ensinou", "estudo Análise e Desenvolvimento de Sistemas", "usuario", 2)
    monkeypatch.setattr(context, "reverse", lambda lat, lon: "Recife, Pernambuco")
    context.set_session_location(-8.05, -34.9, "Recife, Pernambuco", "gps")
    result = engine.handle("quem eu sou?")
    assert "Análise e Desenvolvimento de Sistemas" in result["text"]
    assert "Recife, Pernambuco" in result["text"]


def test_open_question_has_four_sections_and_is_not_graph_only(env, monkeypatch):
    brain.learn("Python", "é", "uma linguagem de programação", "wikipedia", 1)
    monkeypatch.setattr(research, "news", lambda *a, **k: [])
    monkeypatch.setattr(research, "wikipedia", lambda *a, **k: None)
    monkeypatch.setattr(research, "duckduckgo", lambda *a, **k: None)
    monkeypatch.setattr(research, "web", lambda *a, **k: [])
    result = engine.handle("como funciona Python?")
    for section in ("O que é Python", "O que tenho no grafo", "Resumo/notícias recentes", "Links"):
        assert section in result["text"]


def test_graph_endpoint_returns_nodes_edges_and_counts(env):
    c = TestClient(app)
    brain.learn("Python", "é", "uma linguagem", "teste", 1)
    response = c.get("/api/graph")
    assert response.status_code == 200
    data = response.json()
    assert data["stats"]["nodes"] >= 1
    assert data["stats"]["edges"] >= 1
    assert data["nodes"] and data["edges"]
    edge = data["edges"][0]
    assert edge["source_node"] == "python"
    assert edge["target_node"] == "uma linguagem"
    assert data["stats"]["total_edges"] >= data["stats"]["edges"]


def test_autonomy_loop_starts_immediately_and_stops_cleanly(env, monkeypatch):
    started = threading.Event()
    enabled = []
    monkeypatch.setattr(autonomy, "enable", lambda grant_defaults=True: enabled.append(grant_defaults))
    monkeypatch.setattr(autonomous, "tick_safe", lambda: started.set())
    try:
        _start_autonomy_loop()
        assert started.wait(timeout=2)
        assert enabled == [True]
    finally:
        _stop_autonomy_loop()
