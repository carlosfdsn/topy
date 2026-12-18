import pytest

from topy import classifier, config, context, db, replies, research


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ZIP_DIR", tmp_path / "zips")
    monkeypatch.setattr(config, "SCHEDULER", False)
    db.init(tmp_path / "t.db")
    context.reset_session()
    classifier.seed()
    replies.seed()
    calls = []

    def fake_news(query, limit=6):
        calls.append(query)
        return [{"title": f"Manchete sobre {query}", "summary": "", "link": "", "source": "Teste", "date": ""}]

    monkeypatch.setattr(research, "news", fake_news)
    return calls
