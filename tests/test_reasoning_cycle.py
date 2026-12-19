from fastapi.testclient import TestClient

from topy import agents, brain, cognition, db, engine, memory, oplog, reasoning
from topy.main import app


def _seed():
    brain.learn("Python", "é", "uma linguagem de programação interpretada", "wikipedia", 1.0)
    brain.learn("Python", "relaciona-se com", "automação", "wikipedia", 1.0)
    brain.learn("Go", "é", "uma linguagem compilada", "wikipedia", 1.0)
    brain.learn("Go", "relaciona-se com", "api", "usuario", 2.0)
    brain.learn("Go", "relaciona-se com", "concorrência", "wikipedia", 1.0)
    brain.learn("api", "relaciona-se com", "backend", "usuario", 2.0)


# ---------------------------------------------------------------- análise e decomposição

def test_analyze_detects_problem_types():
    cases = {
        "qual a diferença entre python e go": "comparacao",
        "devo usar python ou go para api": "decisao",
        "é verdade que rust é uma linguagem segura": "verificacao",
        "crie uma função f(2)=4, f(3)=9": "codigo",
        "implemente o fatorial": "codigo",
        "por que o céu é azul": "causal",
        "o que é python": "definicao",
    }
    for problem, kind in cases.items():
        assert reasoning.analyze(problem)["type"] == kind, problem
    a = reasoning.analyze("devo usar python ou go para api")
    assert a["options"] == ["python", "go"] and a["goal"] == "api"
    v = reasoning.analyze("é verdade que rust não é uma linguagem segura")["claim"]
    assert v == {"subject": "rust", "relation": "não é", "object": "uma linguagem segura"}


def test_decompose_splits_complex_tasks():
    a = reasoning.analyze("compare python com go; depois diga qual usar para api")
    steps = reasoning.decompose(a)
    kinds = [s["kind"] for s in steps]
    assert kinds.count("recuperar") == 2 and "concluir" in kinds and "subtarefa" in kinds
    assert all(s["status"] == "pendente" for s in steps)
    assert {s["agent"] for s in steps} <= set(agents.AGENT_AVATARS)


# ---------------------------------------------------------------- agentes e conclusões

def test_all_five_agents_contribute_with_codenames(env):
    _seed()
    board = reasoning.reason("devo usar python ou go para api")
    codes = [t["codename"] for t in board["turns"]]
    assert {"TBlue", "TYellow", "TGray", "TGreen", "TPink"} <= set(codes)
    assert codes[0] == "TBlue" and codes[-1] == "TPink"
    assert all(s["status"] == "concluida" for s in board["steps"])
    assert board["session_id"] and db.row("SELECT * FROM reasoning_sessions WHERE id=?", (board["session_id"],))


def test_decision_compares_options_and_recommends_with_evidence(env):
    _seed()
    board = reasoning.reason("devo usar python ou go para api")
    assert len(board["comparison"]) == 2
    best = board["comparison"][0]
    assert best["about"] == "go"
    assert best["total"] > board["comparison"][1]["total"]
    assert set(reasoning.WEIGHTS) <= set(best)
    assert "go" in board["conclusion"].lower() and 0 < board["confidence"] <= 1
    assert any("Go se relaciona com api" in j for j in board["justification"])


def test_verification_uses_reliability_and_flags_contradiction(env):
    brain.learn("Rust", "é", "uma linguagem segura", "usuario", 2.0)
    brain.learn("Rust", "não é", "uma linguagem segura", "noticias", 1.0)
    board = reasoning.reason("é verdade que rust é uma linguagem segura")
    assert "verdadeira" in board["conclusion"]
    gray = next(t for t in board["turns"] if t["codename"] == "TGray")
    assert "contradição" in gray["text"]
    assert memory.list_contradictions("aberta")


def test_definition_prefers_definitional_fact(env):
    _seed()
    board = reasoning.reason("o que é python")
    assert board["conclusion"].startswith("Python é uma linguagem de programação interpretada")


def test_unknown_problem_is_honest(env):
    board = reasoning.reason("o que é quasar")
    assert board["confidence"] == 0 and "Não tenho conhecimento suficiente" in board["conclusion"]


def test_code_problem_is_validated_in_lab(env):
    board = reasoning.reason("crie uma função f(1)=2, f(2)=4, f(5)=10")
    green = next(t for t in board["turns"] if t["codename"] == "TGreen")
    assert "passou" in green["text"]
    best = next(h for h in board["hypotheses"] if h["id"] == board["best"])
    assert best["validation"] is True and "def f(x)" in best["code"]
    assert board["experiments"][0]["status"] == "sucesso"


# ---------------------------------------------------------------- ciclo integrado

def test_cycle_runs_all_phases_and_learns(env):
    _seed()
    res = cognition.cycle("devo usar python ou go para api")
    assert [p["phase"] for p in res["phases"]] == list(cognition.PHASES)
    assert res["learned"]["experience_id"]
    exp = db.row("SELECT * FROM experiences WHERE id=?", (res["learned"]["experience_id"],))
    assert exp["kind"] == "conclusao" and exp["origin"] == "raciocinio"
    assert db.row("SELECT COUNT(*) AS c FROM cycles")["c"] == 1
    # o ciclo associou as duas opções no grafo
    assert memory.path("python", "go")
    # a próxima recuperação já encontra a conclusão como experiência
    found = memory.recall("python ou go para api", context=[])
    assert any(i["type"] == "experiencia" for i in found["items"])


def test_cycle_with_code_validates_and_reuses_learning(env):
    first = cognition.cycle("crie uma função que calcule o fatorial")
    assert first["board"]["experiments"][0]["status"] == "sucesso"
    assert first["learned"]["summary"]
    second = cognition.cycle("implemente o fatorial")
    assert second["board"]["experiments"][0]["method"] == "memoria"
    blue = next(t for t in second["board"]["turns"] if t["codename"] == "TBlue")
    assert blue["data"]["evidencias"] >= 1  # TBlue encontrou o experimento anterior como evidência
    assert second["confidence"] >= first["confidence"]


def test_cycle_reinforces_evidence_edges(env):
    brain.learn("Go", "é", "uma linguagem compilada", "usuario", 3.0)
    eid = db.row("SELECT id FROM edges WHERE subject='go'")["id"]
    before = db.row("SELECT weight FROM edges WHERE id=?", (eid,))["weight"]
    res = cognition.cycle("o que é go")
    assert res["confidence"] >= 0.5
    assert eid in res["learned"]["reinforced"]
    assert db.row("SELECT weight FROM edges WHERE id=?", (eid,))["weight"] > before


def test_operations_history_and_indicators(env):
    _seed()
    cognition.cycle("o que é python")
    ops = oplog.history()
    modules = {o["module"] for o in ops}
    assert {"memoria", "ciclo"} <= modules
    ind = oplog.indicators()
    assert ind["ciclo"]["execucoes"] == 1 and ind["memoria"]["experiencias"] >= 1
    assert ind["operacoes"]["por_modulo"]["ciclo"] == 1


# ---------------------------------------------------------------- chat e API

def test_chat_commands(env):
    _seed()
    assert engine.handle("raciocine sobre devo usar python ou go para api")["intent"] == "ciclo"
    r = engine.handle("recupere linguagem compilada")
    assert r["intent"] == "memoria_recuperar" and "Go é uma linguagem compilada" in r["text"]
    assert "backend" in engine.handle("associações de go")["text"]
    assert engine.handle("relacione rust com go")["intent"] == "memoria_relacionar"
    assert "→" in engine.handle("qual a relação entre rust e api")["text"]
    r = engine.handle("crie f(2)=4, f(3)=9")
    assert r["intent"] == "laboratorio" and "x * x" in r["text"]
    r = engine.handle("experimente def f(x): return x + 1\nassert f(1) == 2")
    assert "sucesso" in r["text"]
    assert engine.handle("experimentos")["intent"] == "laboratorio"
    assert "Laboratório" in engine.handle("indicadores")["text"]
    assert engine.handle("historico cognitivo")["intent"] == "historico_ops"


def test_chat_contradiction_flow(env):
    engine.handle("aprenda que Python foi criado em 1991")
    engine.handle("aprenda que Python foi criado em 1989")
    r = engine.handle("contradicoes")
    assert r["intent"] == "contradicoes" and "1989" in r["text"]
    cid = memory.list_contradictions()[0]["id"]
    assert "resolvida" in engine.handle(f"resolva contradicao {cid} mantendo a")["text"]
    assert "Nenhuma contradição" in engine.handle("contradicoes")["text"]


def test_existing_routes_still_work(env):
    assert engine.handle("2 + 2")["text"] == "Você terá 4."
    assert engine.handle("oi")["intent"] == "saudacao"
    assert engine.handle("lembre-me de beber água amanhã às 9h")["intent"] != "ciclo"
    assert engine.handle("crie um lembrete de pagar conta amanhã às 10h")["intent"] != "laboratorio"


def test_api_endpoints(env):
    _seed()
    c = TestClient(app)
    ind = c.get("/api/cognition/indicators").json()
    assert {"memoria", "raciocinio", "laboratorio", "ciclo", "operacoes"} <= set(ind)
    cyc = c.post("/api/cognition/cycle", json={"problem": "devo usar python ou go para api"}).json()
    assert [p["phase"] for p in cyc["phases"]] == list(cognition.PHASES) and cyc["turns"] and cyc["text"]
    assert c.get("/api/cognition/cycles").json()["items"]
    rs = c.post("/api/reason", json={"problem": "o que é python"}).json()
    assert rs["session_id"] and c.get(f"/api/reason/sessions/{rs['session_id']}").status_code == 200
    assert c.get("/api/reason/sessions/99999").status_code == 404
    rec = c.post("/api/memory/recall", json={"query": "linguagem compilada"}).json()
    assert rec["items"]
    assert c.get("/api/memory/associations", params={"term": "go"}).json()["items"]
    assert c.post("/api/memory/relate", json={"a": "docker", "b": "kubernetes"}).json()["edge_id"]
    brain.learn("Python", "criado em", "1991", "wikipedia", 1.0)
    brain.learn("Python", "criado em", "1989", "web", 1.0)
    items = c.get("/api/memory/contradictions").json()["items"]
    assert items
    assert c.post("/api/memory/contradictions/resolve", json={"id": items[0]["id"], "keep": "auto"}).status_code == 200
    assert c.post("/api/memory/contradictions/resolve", json={"id": items[0]["id"]}).status_code == 404
    run = c.post("/api/lab/run", json={"code": "def f(x)\n    return x\n", "tests": "assert f(1) == 1"}).json()
    assert run["status"] == "corrigido"
    blocked = c.post("/api/lab/run", json={"code": "import socket\n", "tests": []}).json()
    assert blocked["status"] == "bloqueado"
    created = c.post("/api/lab/create", json={"spec": "fibonacci"}).json()
    assert created["status"] == "sucesso"
    assert c.get("/api/lab/experiments").json()["items"]
    hist = c.get("/api/cognition/history", params={"module": "laboratorio"}).json()["items"]
    assert hist and all(h["module"] == "laboratorio" for h in hist)
    assert c.get("/api/cognition/history", params={"module": "xyz"}).status_code == 400
    assert c.get("/api/memory/experiences").json()["items"]


def test_ui_removes_agent_and_cognition_sections_but_keeps_core_views(env):
    html = TestClient(app).get("/").text
    for tab in ('data-tab="chat"', 'data-tab="know"', 'data-tab="graph"', 'data-tab="notes"', 'data-tab="auto"'):
        assert tab in html
    for tab in ('data-tab="agents"', 'data-tab="room"', 'data-tab="cog"'):
        assert tab not in html
    for label in ("Painel de agentes", "Capacidades ativas", "Colaboração ao vivo", "Iniciar debate agora", "Memória contínua"):
        assert label not in html
    assert "cytoscape@3.35.1" in html
    for control in ("graph-orphans", "graph-arrows", "graph-node-size", "graph-link-thickness", "graph-label-threshold", "graph-repel-force", "graph-link-distance", "graph-local-depth"):
        assert f'id="{control}"' in html
    assert '"shape": "ellipse"' in html
    assert "hover-dim" in html and "graph-local" in html


def test_agent_profiles_expose_codenames():
    codes = {p["id"]: p["codename"] for p in agents.profiles()}
    assert codes == {"nexo": "TBlue", "duvida": "TGray", "faisca": "TYellow", "forja": "TGreen", "eco": "TPink"}
