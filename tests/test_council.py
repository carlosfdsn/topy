import json

from fastapi.testclient import TestClient

from topy import agents, brain, council, db, engine
from topy.main import app


def _seed():
    brain.learn("Python", "é", "uma linguagem de programação interpretada", "wikipedia", 1.0)
    brain.learn("Python", "relaciona-se com", "automação", "wikipedia", 1.0)
    brain.learn("Go", "é", "uma linguagem compilada", "wikipedia", 1.0)
    brain.learn("Go", "relaciona-se com", "api", "usuario", 2.0)
    brain.learn("Go", "relaciona-se com", "concorrência", "wikipedia", 1.0)
    brain.learn("api", "relaciona-se com", "backend", "usuario", 2.0)


PROBLEM = "devo usar python ou go para api"


def test_council_conversation_has_questions_answers_and_evidence(env):
    _seed()
    d = council.convene(PROBLEM, force=True)
    t = d["transcript"]
    kinds = {x["kind"] for x in t}
    assert {"abertura", "objetivo", "relato", "posicao", "pergunta", "resposta", "reacao", "conclusao"} <= kinds
    questions = [x for x in t if x["kind"] == "pergunta"]
    assert questions and all(q["to"] in agents.AGENT_AVATARS and q["agent"] != q["to"] for q in questions)
    # cada resposta aponta para a pergunta que respondeu e vem do agente perguntado
    for a in (x for x in t if x["kind"] == "resposta"):
        q = t[a["reply_to"]]
        assert q["kind"] == "pergunta" and q["to"] == a["agent"] and a["to"] == q["agent"]
    # evidências com referência real e confiabilidade
    refs = [e for x in t for e in x["evidence"]]
    assert refs and all(e["ref"].split(":")[0] in ("edge", "exp", "lab") and 0 <= e["reliability"] <= 1 for e in refs)
    assert "go" in d["decision"].lower()


def test_goals_depend_on_the_situation(env):
    _seed()
    dec = council.convene(PROBLEM, force=True)
    code = council.convene("crie uma função que calcule o fatorial", force=True)
    unknown = council.convene("devo usar rust ou zig para jogos", force=True)
    goals = lambda d: {g["agent"]: g["goal"] for g in d["goals"]}  # noqa: E731
    assert goals(dec)["forja"] != goals(code)["forja"]
    assert goals(unknown)["eco"] != goals(dec)["eco"]
    assert "sem_conhecimento" in unknown["situacao"] and unknown["confidence"] == 0.0
    assert all(set(g) >= {"agent", "goal", "met", "why"} for g in dec["goals"])


def test_personality_changes_strategy_not_only_text(env):
    _seed()
    board = council._board(PROBLEM, False, False, [], "primeira")
    from topy import reasoning
    reasoning.tgreen(board, run_lab=False)
    reasoning.compare(board)
    r = council.Run(PROBLEM, board, [])
    h = board["hypotheses"][0]
    # sem evidência direta, o cético desconta bem mais que a curiosa
    h["evidence"] = []
    h["objections"] = ["nenhuma evidência direta", "fonte única (x)"]
    reasoning.score(h)
    assert r.personal_score("duvida", h) < r.personal_score("faisca", h)
    assert council.PERSONALITY["duvida"]["abster"] > council.PERSONALITY["faisca"]["abster"]
    assert council.PERSONALITY["duvida"]["perguntas"][0] == "fonte" and council.PERSONALITY["forja"]["perguntas"][0] == "aplicar"


def test_individual_memory_and_feedback_shift_trust(env):
    _seed()
    d = council.convene(PROBLEM, force=True)
    for a in council.AGENT_ORDER:
        mem = council.profile(a)["memoria"]
        assert any(m["kind"] == "posicao" and m["decision_id"] == d["id"] for m in mem)
        assert council.stats(a)["debates"] == 1
    before = council.trust("nexo")
    council.feedback(d["id"], 1)
    assert council.trust("nexo") > before
    council.feedback(d["id"], -1)  # trocar o voto desfaz o anterior
    assert council.trust("nexo") < before
    assert db.row("SELECT feedback FROM council_decisions WHERE id=?", (d["id"],))["feedback"] == -1
    # na próxima discussão, quem errou lembra e desconta aquela posição
    d2 = council.convene(PROBLEM, force=True)
    assert any(t["kind"] == "memoria" and "deu errado" in t["text"] for t in d2["transcript"])


def test_quality_is_evaluated_and_weak_answers_trigger_second_analysis(env):
    _seed()
    good = council.convene(PROBLEM, force=True)
    assert set(good["quality"]["componentes"]) == set(council.QUALITY_WEIGHTS)
    assert 0 <= good["quality"]["score"] <= 1 and good["quality"]["label"] in ("alta", "média", "baixa")
    weak = council.convene("devo usar rust ou zig para jogos", force=True)
    assert weak["quality"]["label"] == "baixa" and weak["second"]
    assert weak["second"]["pedido_por"] in agents.AGENT_AVATARS and weak["second"]["lacuna"] in council.QUALITY_WEIGHTS
    assert weak["second"]["melhorou"] is False and "sem evidência nova" in weak["guard"]["parada"]
    assert any(t["kind"] == "pedido" for t in weak["transcript"])
    assert any(t["phase"] == "segunda" for t in weak["transcript"])


def test_second_analysis_by_user_does_not_repeat_questions(env):
    _seed()
    first = council.convene(PROBLEM, force=True)
    asked_before = {(t["agent"], t["to"], t["text"]) for t in first["transcript"] if t["kind"] == "pergunta"}
    second = council.second_analysis(first["id"])
    assert second["second_of"] == first["id"] and "anterior" in second["meta"]
    again = {(t["agent"], t["to"], t["text"]) for t in second["transcript"] if t["kind"] == "pergunta"}
    assert not (asked_before & again)
    assert council.second_analysis()["second_of"]  # sem id: reanalisa a última


def test_repeated_problem_reuses_the_decision(env):
    _seed()
    first = council.convene(PROBLEM)
    again = council.convene(PROBLEM)
    assert again["repeated"] and again["previous_id"] == first["id"] and len(again["transcript"]) == 1
    assert db.row("SELECT COUNT(*) AS c FROM council_decisions")["c"] == 1
    reopened = council.convene(PROBLEM, force=True)
    assert not reopened.get("repeated") and reopened["id"] != first["id"]
    # fora da janela, só reabre se a memória mudou
    db.run("UPDATE council_decisions SET created_at='2000-01-01T00:00:00'")
    assert council.convene(PROBLEM)["repeated"]
    brain.learn("Go", "relaciona-se com", "microsserviços", "usuario", 2.0)
    brain.learn("Go", "é", "uma linguagem criada pelo Google", "usuario", 2.0)
    assert not council.convene(PROBLEM).get("repeated")


def test_guard_blocks_repeated_text_and_limits_rounds(env):
    _seed()
    r = council.Run(PROBLEM, {"hypotheses": [], "turns": [], "analysis": {"type": "geral"}}, [])
    assert r.say("nexo", "pergunta", "qual é a fonte desta evidência no grafo?", guard=True) is not None
    assert r.say("duvida", "pergunta", "qual é a fonte desta evidência no grafo?", guard=True) is None
    assert r.blocked == 1
    d = council.convene(PROBLEM, force=True)
    assert d["rounds"] <= council.MAX_ROUNDS and d["stop_reason"]
    qs = [(t["agent"], t["to"], t["text"].split(":", 1)[-1]) for t in d["transcript"] if t["kind"] == "pergunta"]
    assert len(qs) == len(set(qs))


def test_decision_history_has_justification_votes_and_dissent(env):
    _seed()
    d = council.convene(PROBLEM, force=True)
    row = council.decision(d["id"])
    assert row["justification"] and row["votes"] and len(row["votes"]) == 5 and isinstance(row["dissent"], list)
    assert council.decisions(5)[0]["id"] == d["id"]


def test_chat_commands_and_api(env):
    _seed()
    r = engine.handle("conselho " + PROBLEM)
    assert r["intent"] == "conselho" and r["data"]["council"]["transcript"] and "Decisão #" in r["text"]
    sec = engine.handle("segunda analise")
    assert sec["data"]["council"]["second_of"] and sec["text"].startswith("🔁 Segunda análise")
    assert "Últimas decisões" in engine.handle("decisoes")["text"]
    assert "Estratégia" in engine.handle("memoria do duvida")["text"]
    help_text = engine.handle("ajuda")["text"]
    assert "conselho <problema>" in help_text
    c = TestClient(app)
    out = c.post("/api/council", json={"problem": PROBLEM, "force": True}).json()
    assert out["transcript"] and out["quality"]["score"] >= 0
    assert c.get("/api/council/decisions").json()["items"]
    assert c.get(f"/api/council/decisions/{out['id']}").json()["decision"] == out["decision"]
    assert c.get("/api/council/decisions/9999").status_code == 404
    assert c.post("/api/council/second", json={"id": out["id"]}).json()["second_of"] == out["id"]
    fb = c.post("/api/council/feedback", json={"id": out["id"], "vote": 1}).json()
    assert fb["feedback"] == 1 and len(fb["agents"]) == 5
    assert len(c.get("/api/council/agents").json()["items"]) == 5
