from topy import engine, history


def ask_and_record(message):
    reply = engine.handle(message)
    history.record(message, reply)
    return reply


def test_contextual_followups_for_blockchain(env):
    first = ask_and_record("O que é blockchain?")
    assert first["intent"] == "definir"
    purpose = ask_and_record("Para que ela serve?")
    assert purpose["intent"] == "pergunta_contextual"
    assert "transações" in purpose["text"].lower()
    example = engine.handle("Me dê um exemplo prático.")
    assert example["intent"] == "exemplo_contextual"
    assert "cooperativa" in example["text"].lower()


def test_contextual_comparison_python_and_go(env):
    ask_and_record("O que é Python?")
    result = engine.handle("E Go, é parecido?")
    assert result["intent"] == "comparar_contextual"
    assert "Python e Go" in result["text"]
    assert "compilada" in result["text"]


def test_high_level_language_definition_does_not_drift_to_python(env):
    result = engine.handle("O que é linguagem de programação de alto nível?")
    assert result["intent"] == "definir"
    assert result["text"].startswith("Uma linguagem de programação de alto nível")
    assert "processador" in result["text"]


def test_simple_word_problem_and_expression(env):
    result = engine.handle("Se tenho 3 maçãs e ganho mais 5, quantas tenho?")
    assert result["intent"] == "calculo"
    assert "8" in result["text"]
    assert engine.handle("3 + 5") ["text"].endswith("8.")


def test_where_am_i_now_matches_location_intent(env):
    result = engine.handle("Onde estou agora?")
    assert result["intent"] == "localizacao"


def test_definition_omits_random_graph_concepts(env):
    result = engine.handle("O que é blockchain?")
    assert "Conceitos relacionados" not in result["text"]
    assert "adicionados" not in result["text"].lower()
