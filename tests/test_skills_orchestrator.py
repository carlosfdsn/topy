import pytest

from topy import agents, brain, db, engine, memory, orchestrator, skills, study


def seed():
    brain.learn("Python", "é", "uma linguagem de programação interpretada", "wikipedia", 1.0)
    brain.learn("Python", "relaciona-se com", "automação", "wikipedia", 1.0)
    brain.learn("Go", "é", "uma linguagem compilada", "wikipedia", 1.0)
    brain.learn("Go", "relaciona-se com", "api", "usuario", 2.0)
    brain.learn("Go", "relaciona-se com", "concorrência", "wikipedia", 1.0)
    brain.learn("api", "relaciona-se com", "backend", "usuario", 2.0)


# ------------------------------------------------------------------ skills

def test_procedure_confidence_follows_real_outcomes(env):
    a = skills.learn_procedure("decisao", "direta", True, {"eco": "lead"})
    b = skills.learn_procedure("decisao", "direta", False, {"eco": "lead"})
    assert a["after"] > a["before"] and b["after"] < b["before"]
    sk = skills.by_signature(skills.proc_signature("decisao", "direta"))
    assert (sk["successes"], sk["failures"]) == (1, 1)
    assert [h["outcome"] for h in skills.history(sk["id"])] == ["falha", "sucesso"]


def test_adjust_can_undo_and_never_goes_negative(env):
    out = skills.learn_procedure("geral", "direta", True)
    skills.adjust(out["id"], success=-5)
    assert skills.get(out["id"])["successes"] == 0


def test_rank_strategies_prefers_what_worked_and_avoids_what_failed(env):
    cands = ["direta", "ampliar", "debater"]
    assert skills.rank_strategies("causal", cands) == cands  # sem histórico: ordem barata → cara
    skills.learn_procedure("causal", "direta", False)
    skills.learn_procedure("causal", "debater", True)
    assert skills.rank_strategies("causal", cands) == ["debater", "ampliar", "direta"]
    assert skills.rank_strategies("causal", cands, preferred="ampliar")[0] == "ampliar"
    assert skills.rank_strategies("causal", cands, avoid={"debater"})[-1] == "debater"


def test_solution_is_retrieved_by_meaning_and_shows_in_recall(env):
    skills.learn_solution("devo usar python ou go para api", "decisao", "ampliar", True, "Go para api", ["edge:1"], ["direta"])
    found = skills.suggest("devo usar python ou go para uma api", "decisao")
    assert found and found[0]["solution"]["strategy"] == "ampliar" and found[0]["solution"]["avoid"] == ["direta"]
    assert skills.suggest("receita de bolo de cenoura", "decisao") == []
    assert skills.suggest("devo usar python ou go para api", "codigo") == []
    assert any(i["type"] == "habilidade" for i in memory.recall("devo usar python ou go para api")["items"])


def test_archived_skill_leaves_retrieval_and_can_return(env):
    out = skills.learn_solution("devo usar python ou go para api", "decisao", "direta", True, "Go")
    skills.archive(out["id"])
    assert skills.suggest("devo usar python ou go para api", "decisao") == []
    skills.archive(out["id"], False)
    assert skills.suggest("devo usar python ou go para api", "decisao")


def test_failed_solution_is_remembered_as_something_to_avoid(env):
    skills.learn_solution("explique frobnicador quantico", "geral", None, False, "sem fonte", [], ["direta", "ampliar"])
    s = skills.suggest("explique frobnicador quantico", "geral")[0]
    assert s["solution"]["avoid"] == ["ampliar", "direta"] and s["failures"] == 1


def test_proficiency_is_per_agent_and_area(env):
    assert skills.proficiency("eco", "decisao") == 0.5
    skills.learn_procedure("decisao", "direta", True, {"eco": "lead"})
    skills.learn_procedure("decisao", "direta", True, {"eco": "lead"})
    skills.learn_procedure("decisao", "direta", False, {"nexo": "lead"})
    assert skills.proficiency("eco", "decisao") > 0.5 > skills.proficiency("nexo", "decisao")
    assert skills.proficiency("eco", "codigo") == 0.5


# ------------------------------------------------------------------ orquestrador: plano

def test_split_and_delegate_by_specialty(env):
    tasks = orchestrator.plan("compare python com go; crie uma função que calcule o fatorial e depois explique o que é api")
    assert [t["type"] for t in tasks] == ["comparacao", "codigo", "definicao"]
    assert [t["lead"] for t in tasks] == ["eco", "forja", "nexo"]
    assert all(t["validator"] != t["lead"] for t in tasks)
    assert tasks[1]["strategies"] == ["direta"]  # laboratório é determinístico


def test_chained_action_verbs_split_but_code_follow_up_does_not(env):
    assert len(orchestrator.split_tasks("compare python com go e explique o que é api")) == 2
    assert len(orchestrator.split_tasks("crie uma função que calcule o fatorial e escreva testes")) == 1


def test_proven_lead_replaces_default_lead(env):
    assert orchestrator.assign("decisao")[0] == "eco"
    for _ in range(6):
        skills.learn_procedure("decisao", "direta", False, {"eco": "lead"})
        skills.learn_procedure("decisao", "ampliar", True, {"faisca": "lead"})
    assert orchestrator.assign("decisao")[0] == "faisca"


# ------------------------------------------------------------------ orquestrador: execução

def test_run_delivers_evidence_trace_and_learns(env):
    seed()
    r = orchestrator.run("devo usar python ou go para api")
    assert r["status"] == "ok" and "go" in r["result"].lower()
    t = r["tasks"][0]
    assert t["lead"] == "eco" and t["validation"]["validator"] == "duvida" and t["validation"]["ok"]
    assert any(e["ref"].startswith("edge:") and e["origin"] and e["reliability"] > 0 for e in r["evidence"])
    assert {x["agent"] for x in r["trace"]} >= {"nexo", "faisca", "duvida", "eco", "orquestrador"}
    assert skills.by_signature(skills.proc_signature("decisao", "direta"))["successes"] == 1
    assert skills.catalog(kind="solucao")
    assert db.row("SELECT COUNT(*) AS c FROM agent_memory WHERE kind='habilidade'")["c"] == 5  # lição compartilhada


def test_code_task_is_validated_by_laboratory(env):
    r = orchestrator.run("crie uma função que calcule o fatorial")
    t = r["tasks"][0]
    assert r["status"] == "ok" and t["lead"] == "forja"
    assert any(e["ref"].startswith("lab:") for e in t["evidence"]) or t["experiments"]
    sol = skills.catalog(kind="solucao")[0]
    assert sol["origin"] == "laboratorio"


def test_retry_uses_a_different_strategy_and_next_run_starts_with_it(env, monkeypatch):
    seed()
    real = orchestrator._run_strategy

    def flaky(task, strategy, query, ctx, run_lab):
        if strategy == "direta":
            res = real(task, strategy, query, ctx, run_lab)
            res["confidence"] = 0.1  # reprovado na validação
            return res
        return real(task, strategy, query, ctx, run_lab)

    monkeypatch.setattr(orchestrator, "_run_strategy", flaky)
    r = orchestrator.run("devo usar python ou go para api")
    atts = r["tasks"][0]["attempts"]
    assert [a["strategy"] for a in atts] == ["direta", "ampliar"] and [a["ok"] for a in atts] == [False, True]
    assert "confianca" in atts[0]["issues"]
    assert any(x["action"] == "repetir" for x in r["trace"])
    r2 = orchestrator.run("devo usar python ou go para api")
    assert r2["plan"][0]["strategies"][0] == "ampliar"
    assert r2["skills"]["applied"] and r2["skills"]["applied"][0]["guidance"] == "seguir"


def test_agent_exception_is_a_failed_attempt_not_a_crash(env, monkeypatch):
    seed()
    real = orchestrator._run_strategy

    def boom(task, strategy, *a):
        if strategy == "direta":
            raise RuntimeError("agente caiu")
        return real(task, strategy, *a)

    monkeypatch.setattr(orchestrator, "_run_strategy", boom)
    r = orchestrator.run("devo usar python ou go para api")
    assert r["status"] == "ok" and "RuntimeError" in r["tasks"][0]["attempts"][0]["error"]


def test_total_failure_is_honest_and_recorded(env):
    r = orchestrator.run("explique frobnicador quantico")
    t = r["tasks"][0]
    assert r["status"] == "falhou" and r["confidence"] == 0 and len(t["attempts"]) == 3
    assert t["suggestions"] and "estude sobre" in t["suggestions"][0]
    assert "Não consegui" in r["result"]
    sol = skills.catalog(kind="solucao")[0]
    assert sol["failures"] == 1 and sol["solution"]["avoid"]


def test_no_network_unless_the_user_asked_to_study(env, monkeypatch):
    seed()
    monkeypatch.setattr(study, "study", lambda *a, **k: (_ for _ in ()).throw(AssertionError("rede")))
    assert orchestrator.run("devo usar python ou go para api")["status"] == "ok"
    assert orchestrator.run("explique frobnicador quantico")["status"] == "falhou"


def test_study_task_uses_researcher_then_reasons_with_dependency_context(env):
    calls = []

    def researcher(topic):
        calls.append(topic)
        brain.learn("energia solar", "é", "energia obtida da luz do sol", "wikipedia", 1.0)
        brain.learn("energia solar", "relaciona-se com", "painel fotovoltaico", "usuario", 2.0)
        return {"ok": True, "links": [{"label": "w", "url": "https://x"}]}

    r = orchestrator.run("estude sobre energia solar; explique o que é energia solar", researcher=researcher)
    assert calls == ["energia solar"]
    assert r["tasks"][0]["type"] == "estudo" and r["tasks"][0]["research"]["ok"]
    assert r["status"] == "ok"


def test_echo_of_own_conclusion_is_not_evidence(env):
    seed()
    first = orchestrator.run("devo usar python ou go para api")
    second = orchestrator.run("devo usar python ou go para api")
    exp_refs = [e["ref"] for e in second["evidence"] if e["ref"].startswith("exp:")]
    assert not exp_refs and second["status"] == first["status"]


def test_feedback_adjusts_and_flips_skill_confidence(env):
    seed()
    r = orchestrator.run("devo usar python ou go para api")
    sol = skills.catalog(kind="solucao")[0]
    base = (sol["successes"], sol["failures"])
    orchestrator.feedback(r["id"], 1)
    assert skills.get(sol["id"])["successes"] == base[0] + 1
    orchestrator.feedback(r["id"], -1)  # trocar o voto desfaz o anterior
    now = skills.get(sol["id"])
    assert (now["successes"], now["failures"]) == (base[0], base[1] + 1)
    orchestrator.feedback(r["id"], 0)
    now = skills.get(sol["id"])
    assert (now["successes"], now["failures"]) == base
    assert orchestrator.feedback(9999, 1) is None


def test_empty_problem_rejected(env):
    with pytest.raises(ValueError):
        orchestrator.run("   ")


# ------------------------------------------------------------------ chat e API

def test_chat_commands(env):
    seed()
    r = engine.handle("orquestre devo usar python ou go para api")
    assert r["intent"] == "orquestrador" and "Orquestração #1" in r["text"] and r["data"]["orchestration"]["evidence"]
    assert "#1" in engine.handle("orquestracoes")["text"]
    assert "Colaboração:" in engine.handle("orquestracao 1 detalhes")["text"]
    assert "👍" in engine.handle("orquestracao 1 boa")["text"]
    assert "Habilidades aprendidas" in engine.handle("habilidades")["text"]
    assert "Habilidades de" in engine.handle("habilidades do eco")["text"]
    assert "estratégia" in engine.handle("habilidade 1")["text"]
    assert "arquivada" in engine.handle("arquive habilidade 1")["text"]


def test_api(env):
    from fastapi.testclient import TestClient
    from topy.main import app

    seed()
    c = TestClient(app)
    r = c.post("/api/orchestrator/run", json={"problem": "devo usar python ou go para api"}).json()
    assert r["status"] == "ok"
    assert c.get(f"/api/orchestrator/runs/{r['id']}").json()["id"] == r["id"]
    assert c.get("/api/orchestrator/runs/999").status_code == 404
    assert c.post("/api/orchestrator/feedback", json={"id": r["id"], "vote": 1}).json()["feedback"] == 1
    items = c.get("/api/skills").json()
    assert items["items"] and items["stats"]["ativas"] >= 2
    sid = items["items"][0]["id"]
    assert c.get(f"/api/skills/{sid}").json()["history"]
    assert c.post(f"/api/skills/{sid}/archive", json={}).json()["status"] == "arquivada"
    assert c.get("/api/skills?agent=xx").status_code == 400
    assert c.post("/api/skills/suggest", json={"problem": "devo usar python ou go para api"}).status_code == 200
    ind = c.get("/api/cognition/indicators").json()
    assert ind["orquestrador"]["execucoes"] == 1 and ind["habilidades"]["total"] >= 2
