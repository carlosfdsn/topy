from topy import brain, context, engine, research


def test_topy_personality_is_not_routed_to_graph(env):
    r = engine.handle("Como você descreveria sua personalidade?")
    assert r["intent"] == "personalidade_topy"
    assert "direto" in r["text"]
    assert "sentimentos" in r["text"]
    assert "net se relaciona" not in r["text"].lower()
    assert env == []


def test_user_personality_uses_saved_facts_or_admits_insufficient_memory(env):
    r = engine.handle("Como você descreveria minha personalidade?")
    assert r["intent"] == "personalidade_usuario"
    assert "informações pessoais suficientes" in r["text"]
    brain.learn("usuario", "gosta de", "aprender programação", "usuario", 2.0)
    r2 = engine.handle("Como você descreveria minha personalidade?")
    assert "aprender programação" in r2["text"]
    assert "avaliação psicológica" in r2["text"]


def test_where_i_live_does_not_confuse_ip_location_with_residence(env):
    context.set_session_location(-8.05, -34.9, "Recife, Pernambuco", source="ip")
    r = engine.handle("Aonde eu moro?")
    assert r["intent"] == "onde_moro"
    assert "não sei onde você mora" in r["text"].lower()
    assert "não comprova sua residência" in r["text"]


def test_where_i_am_still_uses_current_location(env):
    context.set_session_location(-8.05, -34.9, "Recife, Pernambuco", source="ip")
    r = engine.handle("Onde estou?")
    assert r["intent"] == "localizacao"
    assert "localização atual" in r["text"].lower() or "localização atual" in r["text"].lower()


def test_compare_intelligence_and_knowledge_builds_explanation(env, monkeypatch):
    definitions = {
        "inteligencia": {
            "title": "Inteligência",
            "extract": "Inteligência é a capacidade de aprender, compreender e resolver problemas.",
            "url": "https://pt.wikipedia.org/wiki/Intelig%C3%AAncia",
        },
        "conhecimento": {
            "title": "Conhecimento",
            "extract": "Conhecimento é a familiaridade, consciência ou compreensão de alguém ou algo.",
            "url": "https://pt.wikipedia.org/wiki/Conhecimento",
        },
    }
    monkeypatch.setattr(research, "wikipedia", lambda topic, rejected=None: definitions.get(topic))
    monkeypatch.setattr(research, "duckduckgo", lambda topic: None)
    monkeypatch.setattr(research, "web", lambda topic: [])
    r = engine.handle("Qual é a diferença entre inteligência e conhecimento?")
    assert r["intent"] == "comparar"
    assert "Diferença principal" in r["text"]
    assert "Conhecimento é" in r["text"]
    assert "Inteligência é" in r["text"]
    assert "o que se sabe" in r["text"]
    assert env == []


def test_unrecognized_question_does_not_return_random_graph_edges(env):
    brain.learn("net", "relaciona-se com", "você", "test", 2.0)
    r = engine.handle("Como você descreveria uma situação complexa?")
    assert r["intent"] == "esclarecimento"
    assert "net se relaciona" not in r["text"].lower()


def test_definition_includes_study_summary_and_concepts_without_news(env, monkeypatch):
    monkeypatch.setattr(research, "wikipedia", lambda topic, rejected=None: {
        "title": "Blockchain",
        "extract": (
            "Blockchain é uma tecnologia de registro distribuído. "
            "Os dados são agrupados em blocos conectados por criptografia. "
            "A estrutura dificulta alterações retroativas sem consenso da rede."
        ),
        "url": "https://pt.wikipedia.org/wiki/Blockchain",
    })
    monkeypatch.setattr(research, "duckduckgo", lambda topic: None)
    monkeypatch.setattr(research, "web", lambda topic: [])
    r = engine.handle("O que é blockchain?")
    assert r["intent"] == "definir"
    assert r["text"].startswith("Blockchain é")
    assert "Conceitos relacionados" not in r["text"]
    assert r["sources"] and r["sources"][0]["url"].endswith("/wiki/Blockchain")
    assert env == []
