from topy import brain, db, engine, history, memory, oplog


def _seed():
    brain.learn("Python", "é", "uma linguagem de programação interpretada", "wikipedia", 1.0)
    brain.learn("Python", "relaciona-se com", "automação", "wikipedia", 1.0)
    brain.learn("Python", "relaciona-se com", "api", "wikipedia", 1.0)
    brain.learn("Go", "é", "uma linguagem compilada", "wikipedia", 1.0)
    brain.learn("Go", "relaciona-se com", "api", "wikipedia", 2.0)
    brain.learn("api", "relaciona-se com", "backend", "usuario", 2.0)


def test_reliability_depends_on_origin_and_confirmations(env):
    assert memory.edge_reliability("usuario", 2) > memory.edge_reliability("noticias", 2)
    assert memory.edge_reliability("wikipedia", 5) > memory.edge_reliability("wikipedia", 1)
    assert memory.beta_reliability("raciocinio", 5, 0) > memory.beta_reliability("raciocinio", 0, 0)
    assert memory.beta_reliability("raciocinio", 0, 5) < memory.beta_reliability("raciocinio", 0, 0)
    assert 0 < memory.beta_reliability("web", 0, 0) < 1


def test_experience_with_origin_and_bayesian_update(env):
    eid = memory.store_experience("experimento", "fatorial", "Validado 4/4", "laboratorio", outcome="sucesso", signature="s1")
    row = db.row("SELECT * FROM experiences WHERE id=?", (eid,))
    assert row["origin"] == "laboratorio" and row["successes"] == 1
    first = row["reliability"]
    # mesma assinatura atualiza em vez de duplicar
    same = memory.store_experience("experimento", "fatorial", "Falhou 2/4", "laboratorio", outcome="falha", signature="s1")
    assert same == eid
    assert db.row("SELECT COUNT(*) AS c FROM experiences")["c"] == 1
    after_failure = db.row("SELECT reliability FROM experiences WHERE id=?", (eid,))["reliability"]
    assert after_failure < first
    assert memory.reinforce(eid, True) > after_failure
    assert "fatorial" in memory.links_of(eid)


def test_spreading_activation_and_path(env):
    _seed()
    assoc = memory.associations("go")
    names = [a["concept"] for a in assoc]
    assert "api" in names and "backend" in names  # backend é alcançado em 2 saltos (go → api → backend)
    backend = next(a for a in assoc if a["concept"] == "backend")
    api = next(a for a in assoc if a["concept"] == "api")
    assert api["activation"] > backend["activation"]
    assert backend["path"] == ["go", "api", "backend"]
    hops = memory.path("python", "go")
    assert hops and [h["to"] for h in hops][-1].lower() == "go"
    assert memory.path("python", "inexistente") is None


def test_associate_reuses_graph(env):
    eid = memory.associate("Docker", "Kubernetes")
    row = db.row("SELECT * FROM edges WHERE id=?", (eid,))
    assert row["relation"] == "relaciona-se com" and row["subject"] == "docker"
    assert memory.path("docker", "kubernetes")


def test_recall_by_meaning_context_and_association(env):
    _seed()
    # n-gramas de caracteres: 'programar' ~ 'programação'
    res = memory.recall("programar interpretado", context=[])
    assert res["items"] and "interpretada" in res["items"][0]["text"]
    assert {"type", "origin", "reliability", "score", "reasons"} <= set(res["items"][0])
    # contexto da conversa: a pergunta não cita python, mas a conversa sim
    res = memory.recall("e para que mais serve", context=["python"])
    assert any(i["subject"] == "python" and "contexto" in i["reasons"] for i in res["items"])
    # associação: consulta sobre go expande para api/backend
    res = memory.recall("go", context=[])
    assert "api" in res["expansion"]


def test_recall_uses_conversation_history(env):
    _seed()
    history.add("user", "o que é python?")
    assert "python" in memory.conversation_context()


def test_detects_negation_numeric_and_single_value_contradictions(env):
    brain.learn("Rust", "é", "uma linguagem segura", "usuario", 2.0)
    brain.learn("Rust", "não é", "uma linguagem segura", "web", 1.0)
    brain.learn("Python", "criado em", "1991", "wikipedia", 1.0)
    brain.learn("Python", "criado em", "1989", "web", 1.0)
    brain.learn("Linux", "criado por", "Linus Torvalds", "wikipedia", 1.0)
    brain.learn("Linux", "criado por", "Richard Stallman", "web", 1.0)
    brain.learn("Go", "relaciona-se com", "api", "wikipedia", 1.0)
    brain.learn("Go", "relaciona-se com", "backend", "wikipedia", 1.0)
    memory.detect_contradictions()
    kinds = {(c["subject"], c["kind"]) for c in memory.list_contradictions()}
    assert ("rust", "negacao") in kinds
    assert ("python", "numerica") in kinds
    assert ("linux", "valor_unico") in kinds
    assert not any(s == "go" for s, _ in kinds)  # várias associações não são contradição
    # detectar de novo não duplica
    before = db.row("SELECT COUNT(*) AS c FROM contradictions")["c"]
    memory.detect_contradictions()
    assert db.row("SELECT COUNT(*) AS c FROM contradictions")["c"] == before


def test_resolve_contradiction_keeps_most_reliable(env):
    a = brain.learn("Python", "criado em", "1991", "usuario", 2.0)
    b = brain.learn("Python", "criado em", "1989", "noticias", 1.0)
    cid = memory.detect_contradictions("python")[0]
    c = next(x for x in memory.list_contradictions() if x["id"] == cid)
    kept_ref = c["a_ref"] if c["suggestion"] == "a" else c["b_ref"]
    assert kept_ref == f"edge:{a}"
    w_before = db.row("SELECT weight FROM edges WHERE id=?", (b,))["weight"]
    r = memory.resolve_contradiction(cid)
    assert "1991" in r["text"]
    assert db.row("SELECT weight FROM edges WHERE id=?", (b,))["weight"] < w_before
    assert memory.list_contradictions("aberta") == []
    assert memory.resolve_contradiction(cid) is None


def test_teaching_warns_about_contradiction(env):
    engine.handle("aprenda que Rust é uma linguagem segura")
    r = engine.handle("aprenda que Rust não é uma linguagem segura")
    assert r["text"].startswith("Anotado")
    assert "contradiz" in r["text"] and "resolva contradicao" in r["text"]
    assert db.row("SELECT relation FROM edges WHERE subject='rust' AND relation LIKE 'não%'")


def test_memory_operations_are_logged(env):
    _seed()
    memory.recall("python")
    memory.associate("a1b2", "c3d4")
    ops = oplog.history("memoria")
    assert {o["action"] for o in ops} >= {"recuperar", "associar"}
    assert all(o["duration_ms"] >= 0 for o in ops)
