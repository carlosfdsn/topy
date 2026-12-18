from datetime import datetime

from topy import agents, brain, context, db, engine, study, text, classifier


def test_router_normalizes_accent_case_and_punctuation(env):
    result = engine.handle("QUE HORAS SÃO?!")
    assert result["intent"] == "hora_data"
    assert "Agora são" in result["text"]
    assert engine.handle("qual a hora?")["intent"] == "hora_data"
    today = engine.handle("que dia é hoje?")
    assert today["intent"] == "hora_data"
    assert str(datetime.now().year) in today["text"]


def test_location_aliases_use_real_location_handler(env):
    context.set_session_location(-8.05, -34.9, "Recife, Pernambuco", source="ip")
    for phrase in ("aonde eu estou", "onde estou atualmente", "minha localização"):
        result = engine.handle(phrase)
        assert result["intent"] == "localizacao"
        assert "Recife" in result["text"]


def test_fallback_suggests_help_using_tfidf(env):
    suggestion = classifier.closest_help("qual o caminho para iniciar?")
    assert suggestion in classifier.SEEDS["ajuda"]
    result = engine.fallback("qual o caminho para iniciar?")
    assert result.intent == "esclarecimento"
    assert "tente '" in result.text.lower()


def test_where_live_uses_manual_city_as_provisional(env, monkeypatch):
    db.set_setting("location", {"name": "Olinda, Pernambuco", "lat": -8.0, "lon": -34.8})
    result = engine.handle("onde eu moro?")
    assert result["intent"] == "onde_moro"
    assert "Olinda" in result["text"]
    assert "provisória" in result["text"].lower()
    assert "aprenda que eu moro em <cidade>" in result["text"]


def test_where_live_uses_gps_or_ip_as_provisional_not_residence(env):
    context.set_session_location(-8.05, -34.9, "Recife, Pernambuco", source="gps")
    result = engine.handle("aonde eu moro")
    assert "Recife" in result["text"]
    assert "GPS do navegador" in result["text"]
    assert "não comprova sua residência" in result["text"]


def test_concept_extraction_filters_noise_and_keeps_bigrams():
    assert text.is_noise("comumente")
    for word in ("inclusive", "geralmente", "tipicamente", "moderna", "tópicos", "prática"):
        assert text.is_noise(word)
    concepts = text.top_keywords(
        ["A variável aleatória possui distribuição conhecida.",
         "A variável aleatória é usada em estatística.",
         "O erro padrão estima a variação.",
         "O desvio médio resume a dispersão."],
        k=30,
    )
    normalized = {text.norm(item) for item in concepts}
    assert "variavel aleatoria" in normalized
    assert "erro padrao" in normalized
    assert "desvio medio" in normalized
    assert not any(item.endswith("mente") for item in normalized)


def test_study_discards_orphan_connector_facts():
    facts = study.extract_facts("Estatística", [
        "Estatística é uma área da matemática aplicada.",
        "Sendo usada em pesquisas, ela ajuda na análise.",
        "Pois permite interpretar dados com rigor.",
        "Além disso, oferece métodos de inferência.",
        "Mas depende da qualidade dos dados.",
    ])
    assert facts == [("Estatística", "é", "uma área da matemática aplicada")]


def test_debate_only_keeps_headlines_with_topic_and_graph_concept(env):
    brain.learn("Estatística", "é", "uma área de estudo", "wikipedia", 1)
    brain.learn("Estatística", "relaciona-se com", "variável aleatória", "wikipedia", 1)
    db.save_knowledge("manchete", "Estatística e variável aleatória em pesquisas", "estatistica", "teste")
    db.save_knowledge("manchete", "Bolsa sobe após anúncio de juros", "estatistica", "teste")
    assert agents.context("Estatística")["headlines"] == ["Estatística e variável aleatória em pesquisas"]


def test_pick_topic_prefers_least_debated_topic(env):
    db.save_knowledge("resumo", "Tema A", "Resumo do tema A", "teste")
    db.save_knowledge("resumo", "Tema B", "Resumo do tema B", "teste")
    db.run("INSERT INTO debates(topic,transcript,created_at) VALUES(?,?,?)", ("Tema A", "{}", "2026-12-17T10:00:00"))
    assert agents.pick_topic() == "Tema B"


def test_definition_sections_remove_overlapping_sentences(env):
    brain.learn("Erro padrão", "é", "uma medida de variabilidade de uma estimativa", "usuario", 1)
    db.save_knowledge(
        "resumo", "Erro padrão",
        "Erro padrão é uma medida de variabilidade de uma estimativa. "
        "Essa medida descreve a precisão da estimativa.", "teste",
    )
    result = engine.handle("o que é erro padrão?")
    assert result["intent"] == "definir"
    assert result["text"].count("medida de variabilidade de uma estimativa") == 1


def test_study_uses_first_wikipedia_sentence_as_definition(env):
    gathered = {
        "wikipedia": {
            "title": "Probabilidade",
            "extract": "Probabilidade é uma medida de chance de um evento ocorrer. "
                       "Ela varia de zero a um.\n\nOutro parágrafo complementar.",
            "url": "https://pt.wikipedia.org/wiki/Probabilidade",
        },
        "duckduckgo": None, "web": [], "rejected": [], "news": [], "rss": [],
    }
    result = study.study("Probabilidade", gathered)
    assert result["definition"].startswith("Probabilidade é uma medida de chance")
