from fastapi.testclient import TestClient

from topy.main import app


def test_api_flow(env):
    c = TestClient(app)
    r = c.post("/api/chat", json={"message": "oi"})
    assert r.status_code == 200 and r.json()["intent"] == "saudacao"
    rid = r.json()["id"]
    assert c.post("/api/feedback", json={"reply_id": rid, "vote": 1}).json() == {"ok": True}
    assert c.get("/").status_code == 200
    assert "items" in c.get("/api/knowledge").json()
    assert c.get("/api/notes").json()["notes"] == []
    assert c.get("/api/notifications").json()["items"] == []


def test_guard_blocks_foreign_host_and_origin(env):
    c = TestClient(app)
    assert c.get("/api/notes", headers={"host": "evil.com"}).status_code == 403
    r = c.post("/api/chat", json={"message": "oi"}, headers={"origin": "https://evil.com"})
    assert r.status_code == 403
    r = c.post("/api/chat", content='{"message":"oi"}', headers={"content-type": "text/plain"})
    assert r.status_code == 415
    ok = c.post("/api/chat", json={"message": "oi"}, headers={"origin": "http://localhost:8000"})
    assert ok.status_code == 200


def test_static_logo_and_favicon(env):
    c = TestClient(app)
    assert c.get("/static/index.html").status_code == 200
    logo = c.get("/static/logo.png")
    assert logo.status_code == 200 and logo.headers["content-type"] == "image/png"
    assert c.get("/favicon.ico").status_code == 200
