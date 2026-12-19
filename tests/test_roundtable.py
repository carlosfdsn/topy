import json
import random
import string

import pytest
from fastapi.testclient import TestClient

from topy import db, roundtable, text
from topy.main import app

TOPIC = "energia solar"
WIKI = {
    "title": "Energia solar",
    "extract": (
        "A energia solar é a energia obtida pela luz e pelo calor do Sol, aproveitada por painéis fotovoltaicos. "
        "Em 2022, a capacidade instalada no mundo passou de 1.000 gigawatts. "
        "Os painéis convertem a radiação solar em eletricidade."
    ),
    "url": "https://pt.wikipedia.org/wiki/Energia_solar",
}
DDG = {
    "heading": "Energia solar",
    "abstract": "",
    "related": [
        "Painel fotovoltaico - dispositivo que converte luz em eletricidade",
        "Energia eólica - energia obtida do vento",
    ],
    "url": "https://duckduckgo.com/Energia_solar",
}
CRITICA = [{
    "title": "Limitações da energia solar",
    "snippet": "A energia solar tem limitações importantes: depende do clima e exige baterias caras para uso noturno.",
    "url": "https://exemplo.org/limites", "domain": "exemplo.org",
}]
PRATICA = [{
    "title": "Como instalar energia solar em casa",
    "snippet": "Para instalar energia solar em casa, faça o dimensionamento do consumo e escolha painéis certificados.",
    "url": "https://guia.com.br/instalar", "domain": "guia.com.br",
}]
GERAL = [{
    "title": "Energia solar no Brasil",
    "snippet": "A energia solar cresce no Brasil e já é uma das principais fontes de geração distribuída do país.",
    "url": "https://panorama.com.br/solar", "domain": "panorama.com.br",
}]
SEGUNDA = [{
    "title": "O que é energia eólica",
    "snippet": "A energia eólica é a energia obtida a partir da força do vento, captada por turbinas.",
    "url": "https://segunda.fonte.org/eolica", "domain": "segunda.fonte.org",
}]
NEWS = [{"title": "Energia solar bate recorde no Brasil", "summary": "", "link": "https://noticias.exemplo/solar",
         "source": "Exemplo News", "date": ""}]


@pytest.fixture
def fonts(env, monkeypatch):
    """Fontes simuladas: nenhuma chamada de rede."""
    calls = {"web": [], "followup": True}

    def web(topic, query, limit=5):
        calls["web"].append(query)
        q = query.lower()
        if "críticas" in q or "riscos" in q:
            return CRITICA
        if "tutorial" in q:
            return PRATICA
        if q.strip() == topic.lower():
            return GERAL
        return SEGUNDA if calls["followup"] else []

    monkeypatch.setattr(roundtable, "wiki_search", lambda t: WIKI)
    monkeypatch.setattr(roundtable, "ddg_search", lambda t: DDG)
    monkeypatch.setattr(roundtable, "web_search", web)
    monkeypatch.setattr(roundtable, "news_search", lambda q, limit=6: NEWS)
    return calls


def play(topic=TOPIC, **kw):
    sleeps = []
    kw.setdefault("pace", 0)
    kw.setdefault("learn", False)
    events = list(roundtable.run(topic, sleep=sleeps.append, **kw))
    return events, sleeps


def messages(events):
    return [e for e in events if e["type"] == "message"]


def test_conversation_has_research_debate_and_closing(fonts):
    events, _ = play()
    types = [e["type"] for e in events]
    assert types[0] == "start" and types[-1] == "end"
    assert [e["name"] for e in events if e["type"] == "phase"] == ["pesquisa", "debate", "aplicacao", "fechamento"]
    msgs = messages(events)
    # as cinco primeiras falas são os achados, na ordem oficial dos agentes
    assert [m["agent"] for m in msgs[:5]] == ["nexo", "duvida", "faisca", "forja", "eco"]
    # há discussão de verdade: falas que respondem a outro agente
    assert any(m["reply_to"] for m in msgs[5:])
    assert len(msgs) >= 10
    assert msgs[-1]["agent"] == "eco" and msgs[-1]["kind"] == "sintese"
    assert {"contesta", "resposta", "veredito", "pergunta", "plano"} <= {m["kind"] for m in msgs}


def test_each_agent_researches_their_own_sources(fonts):
    events, _ = play()
    first = {m["agent"]: m for m in messages(events)[:5]}
    urls = {a: {s["url"] for s in m["sources"]} for a, m in first.items()}
    assert "https://pt.wikipedia.org/wiki/Energia_solar" in urls["nexo"]
    assert "https://exemplo.org/limites" in urls["duvida"]           # crítica e limitações
    assert "https://duckduckgo.com/Energia_solar" in urls["faisca"]  # conceitos relacionados
    assert "https://guia.com.br/instalar" in urls["forja"]           # uso prático
    assert "https://panorama.com.br/solar" in urls["eco"]            # panorama
    assert "limitações" in first["duvida"]["text"] or "baterias" in first["duvida"]["text"]
    # cada um fala do seu jeito
    assert len({m["text"].split()[0] for m in first.values()}) >= 3


def test_agents_announce_what_they_are_searching(fonts):
    events, _ = play()
    status = [e for e in events if e["type"] == "status"]
    assert {e["agent"] for e in status} >= {"nexo", "duvida", "faisca", "forja", "eco"}
    assert "Wikipedia" in next(e for e in status if e["agent"] == "nexo")["text"]
    assert "críticas" in next(e for e in status if e["agent"] == "duvida")["text"]
    # sempre há uma pausa visível (typing) antes de cada fala
    typed = [i for i, e in enumerate(events) if e["type"] == "typing"]
    assert all(events[i + 1]["type"] == "message" and events[i + 1]["agent"] == events[i]["agent"] for i in typed)
    assert len(typed) == len(messages(events))


def test_duvida_challenges_single_source_and_target_searches_again(fonts):
    events, _ = play()
    msgs = messages(events)
    contest = next(m for m in msgs if m["kind"] == "contesta")
    assert contest["agent"] == "duvida" and contest["reply_to"] == "faisca"
    reply = next(m for m in msgs if m["kind"] == "resposta")
    assert reply["agent"] == "faisca" and reply["reply_to"] == "duvida"
    assert "segunda.fonte.org" in reply["text"]
    assert any("eolica" in q for q in fonts["web"])   # busca dirigida pela afirmação contestada
    verdict = next(m for m in msgs if m["kind"] == "veredito")
    assert "duas fontes" in verdict["text"]
    assert "https://segunda.fonte.org/eolica" in {s["url"] for s in reply["sources"]}


def test_without_second_source_claim_stays_hypothesis(fonts):
    fonts["followup"] = False
    events, _ = play()
    msgs = messages(events)
    verdict = next(m for m in msgs if m["kind"] == "veredito")
    assert "hipótese" in verdict["text"]
    end = events[-1]
    assert any("uma fonte só" in p for p in end["open"])


def test_hypothesis_lowers_confidence(fonts):
    ok_end = play()[0][-1]
    fonts["followup"] = False
    weak_end = play()[0][-1]
    assert weak_end["confidence"] < ok_end["confidence"]
    assert 0 < weak_end["confidence"] < 1


def test_closing_summarizes_sources_and_confidence(fonts):
    events, _ = play()
    end, last = events[-1], messages(events)[-1]
    assert end["n_sources"] >= 4 and end["n_domains"] >= 4
    assert {s["url"] for s in end["sources"]} >= {"https://pt.wikipedia.org/wiki/Energia_solar", "https://guia.com.br/instalar"}
    assert "Confiança geral" in last["text"] and "fontes" in last["text"]
    assert end["consensus"] and all(len(c["sources"]) >= 2 for c in end["consensus"])


def test_pace_controls_speed(fonts):
    _, none = play(pace=0, rng=random.Random(1))
    _, normal = play(pace=1, rng=random.Random(1))
    _, slow = play(pace=2, rng=random.Random(1))
    assert sum(none) == 0                       # pace 0 = instantâneo (usado em testes)
    assert sum(normal) > 20                     # no ritmo normal a conversa leva dezenas de segundos
    assert sum(slow) == pytest.approx(2 * sum(normal))
    long = max(normal)
    assert 1 <= long <= 4.5                     # nenhuma fala trava a tela por muito tempo


def test_rounds_control_depth(fonts):
    shallow = messages(play(rounds=1)[0])
    mid = messages(play(rounds=2)[0])
    deep = messages(play(rounds=3)[0])
    assert len(shallow) == 6                    # 5 achados + síntese
    assert len(shallow) < len(mid) < len(deep)
    assert all(m["agent"] == "eco" for m in shallow[-1:])


def test_no_sources_is_honest_and_does_not_crash(env, monkeypatch):
    monkeypatch.setattr(roundtable, "wiki_search", lambda t: None)
    monkeypatch.setattr(roundtable, "ddg_search", lambda t: None)
    monkeypatch.setattr(roundtable, "web_search", lambda t, q, limit=5: [])
    monkeypatch.setattr(roundtable, "news_search", lambda q, limit=6: [])
    events, _ = play("assunto inexistente xyz")
    end = events[-1]
    assert end["type"] == "end" and end["confidence"] == 0 and end["sources"] == []
    last = messages(events)[-1]
    assert last["agent"] == "eco" and "estude sobre" in last["text"]
    assert all(m["agent"] in roundtable.ORDER for m in messages(events))


def test_failing_source_does_not_stop_the_conversation(fonts, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("rede caiu")

    monkeypatch.setattr(roundtable, "wiki_search", boom)
    events, _ = play()
    assert events[-1]["type"] == "end"
    assert messages(events)[0]["kind"] == "vazio"  # Nexo admite que não achou dados


def test_followup_question_keeps_context(fonts):
    events, _ = play("e os custos?", context_topic=TOPIC)
    assert events[0]["context"] == TOPIC
    assert any(q.startswith("energia solar e os custos") for q in fonts["web"])
    assert events[-1]["type"] == "end"


def test_learning_goes_to_the_graph(fonts):
    events, _ = play(learn=True)
    assert events[-1]["learned"] > 0
    assert any(k["term"] == TOPIC for k in db.list_knowledge("resumo"))


def test_voice_templates_only_use_known_slots():
    fmt = string.Formatter()
    for agent, keys in roundtable.VOICE.items():
        assert agent in roundtable.ORDER
        for key, pool in keys.items():
            for t in pool:
                used = {f for _, f, _, _ in fmt.parse(t) if f}
                assert used <= roundtable.SLOTS, (agent, key, used - roundtable.SLOTS)


def test_agree_and_conflict_helpers():
    skip = {roundtable._stem(w) for w in text.keywords(TOPIC)}
    assert roundtable._agree(
        "Painel fotovoltaico converte luz em eletricidade.",
        "Um painel fotovoltaico transforma a luz do sol em eletricidade.", skip)
    assert not roundtable._agree("A energia solar é limpa.", "O mercado de ações fechou em alta.", skip)
    assert roundtable._conflict(
        "A capacidade instalada passou de 1.000 gigawatts em painéis fotovoltaicos no mundo.",
        "A capacidade instalada ficou em 300 gigawatts em painéis fotovoltaicos no mundo.", skip)
    assert not roundtable._conflict("Painéis fotovoltaicos geram eletricidade no mundo todo.",
                                    "Painéis fotovoltaicos geram eletricidade no mundo inteiro.", skip)


# ---------------------------------------------------------------- API
def stream(client, **body):
    body = {"topic": TOPIC, "pace": 0, **body}
    r = client.post("/api/roundtable/stream", json=body)
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/x-ndjson")
    return [json.loads(line) for line in r.text.splitlines() if line.strip()]


def test_stream_endpoint_persists_and_replays(fonts):
    c = TestClient(app)
    events = stream(c)
    assert events[0]["type"] == "start" and events[-1]["type"] == "end"
    rid = events[0]["id"]
    hist = c.get("/api/roundtable/history").json()["items"]
    assert hist[0]["id"] == rid and hist[0]["complete"] and hist[0]["messages"] == len(messages(events))
    saved = c.get(f"/api/roundtable/{rid}").json()
    assert saved["topic"] == TOPIC and saved["complete"]
    assert [e["type"] for e in saved["events"]] == [e["type"] for e in events]
    assert c.get("/api/roundtable/99999").status_code == 404


def test_stream_validates_input_and_guard(fonts):
    c = TestClient(app)
    assert c.post("/api/roundtable/stream", json={"topic": "x"}).status_code == 422
    assert c.post("/api/roundtable/stream", json={"topic": TOPIC, "rounds": 9}).status_code == 422
    assert c.post("/api/roundtable/stream", json={"topic": TOPIC, "pace": 99}).status_code == 422
    r = c.post("/api/roundtable/stream", content=json.dumps({"topic": TOPIC}), headers={"content-type": "text/plain"})
    assert r.status_code == 415
    r = c.post("/api/roundtable/stream", json={"topic": TOPIC}, headers={"origin": "https://evil.com"})
    assert r.status_code == 403


def test_interrupted_conversation_is_saved_as_incomplete(fonts):
    gen = roundtable.stream(TOPIC, 3, 0, "", sleep=lambda s: None, learn=False)
    for _ in range(6):
        next(gen)
    gen.close()
    row = db.row("SELECT * FROM roundtable ORDER BY id DESC LIMIT 1")
    assert row["complete"] == 0 and len(json.loads(row["events"])) == 6


def test_roundtable_backend_is_not_exposed_as_a_ui_section(env):
    html = TestClient(app).get("/").text
    assert 'data-tab="room"' not in html
    assert 'id="roomform"' not in html
    assert "/api/roundtable/stream" not in html
    assert 'data-tab="graph"' in html


def test_nexo_weighs_the_critique_with_data(fonts):
    events, _ = play()
    reply = next(m for m in messages(events) if m["agent"] == "nexo" and m["reply_to"] == "duvida")
    assert "baterias caras" in reply["text"]            # cita a crítica da Dúvida
    assert "1.000 gigawatts" in reply["text"]           # e responde com o dado concreto
    assert {"https://exemplo.org/limites", "https://pt.wikipedia.org/wiki/Energia_solar"} <= {s["url"] for s in reply["sources"]}


def test_concept_names_read_naturally_mid_sentence():
    assert roundtable._concept("Painel fotovoltaico") == "painel fotovoltaico"
    assert roundtable._concept("Django") == "Django"
    assert roundtable._concept("Apache Kafka") == "Apache Kafka"
