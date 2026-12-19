from topy.proactive import ProactiveEngine, ProactiveStore


def test_proactive_respects_missing_location_and_question_limit(tmp_path):
    store = ProactiveStore(str(tmp_path / "test.db"))
    store.upsert_preference("gostos", "FastAPI")

    engine = ProactiveEngine(
        store=store,
        research_fn=lambda q: [{"title": f"Artigo {q}", "summary": "Resumo", "url": "https://example.com"}],
        location_fn=lambda: None,
    )
    r1 = engine.run_cycle()
    r2 = engine.run_cycle()

    assert r1["local_checked"] is False
    assert r1["question_created"] is True
    assert r2["question_created"] is False
    assert len(store.pending_questions()) == 1
