from fastapi.testclient import TestClient

from topy import agents
from topy.main import app


def test_agent_profiles_map_existing_image_filenames_in_order():
    profiles = agents.profiles()
    assert [item["id"] for item in profiles] == ["nexo", "duvida", "faisca", "forja", "eco"]
    assert [item["image"] for item in profiles] == [
        "agente1.jpeg", "agente2.jpeg", "agente3.jpeg", "agente4.jpeg", "agente5.jpeg"
    ]
    assert [item["color"] for item in profiles] == [
        "#7B84D6", "#5B657A", "#F5A623", "#2EC27E", "#E86F9A"
    ]


def test_agents_endpoint_exposes_profiles():
    response = TestClient(app).get("/api/agents")
    assert response.status_code == 200
    items = response.json()["items"]
    assert len(items) == 5
    assert items[0]["image"] == "agente1.jpeg"
    assert items[-1]["image"] == "agente5.jpeg"
