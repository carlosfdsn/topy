from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from topy import autocmd, autonomous, autonomy, context, council, curiosity, db, discovery, engine, research, routines, study, userprofile
from topy.main import app

NOON = datetime(2026, 12, 18, 12, 0)
NIGHT = datetime(2026, 12, 18, 23, 30)


def news_item(title, source="Fonte A", link=None, summary="", date="Fri, 18 Dec 2026 09:00:00 GMT"):
    return {"title": title, "summary": summary, "link": link or f"https://{source.lower().replace(' ', '')}.com/{abs(hash(title))}", "source": source, "date": date}


@pytest.fixture
def auto(env, monkeypatch):
    monkeypatch.setattr(autonomy, "now_", lambda: NOON)
    monkeypatch.setattr(userprofile, "now_", lambda: NOON)
    monkeypatch.setattr(curiosity, "now_", lambda: NOON)
    monkeypatch.setattr(autonomous, "now_", lambda: NOON)
    monkeypatch.setattr(autonomous.config, "now", lambda: NOON)
    monkeypatch.setattr(discovery.config, "now", lambda: NOON)
    monkeypatch.setattr(research, "news", lambda q, limit=6: [])
    monkeypatch.setattr(discovery, "_get_json", lambda *a, **k: {"elements": []})
    monkeypatch.setattr(context, "weather", lambda loc=None: None)
    return env


def enable(**perms):
    autonomy.enable(True)
    for k, v in perms.items():
        autonomy.grant(k, v)


def test_default_is_off_and_gates_everything(auto):
    assert not autonomy.enabled()
    assert not autonomy.allowed("aprender")
    assert userprofile.observe("eu gosto de calistenia", NOON) == []
    assert db.rows("SELECT * FROM profile_signals") == []
    assert autonomous.tick(NOON)["ran"] == []


def test_enable_grants_defaults_but_not_location(auto):
    autonomy.enable(True)
    s = autonomy.settings()["permissions"]
    assert s["pesquisar"] and s["aprender"] and s["perguntar"] and s["notificar"]
    assert not s["localizacao"]
    assert not autonomy.allowed("localizacao")


def test_pause_and_resume(auto):
    enable()
    autonomy.pause(60)
    assert autonomy.paused(NOON) and not autonomy.allowed("aprender", NOON)
    autonomy.resume()
    assert autonomy.allowed("aprender", NOON)


def test_quiet_hours_wrap_midnight(auto):
    assert autonomy.in_quiet_hours(NIGHT)
    assert autonomy.in_quiet_hours(datetime(2026, 12, 18, 3, 0))
    assert not autonomy.in_quiet_hours(NOON)
    autonomy.update({"quiet_start": "13:00", "quiet_end": "14:00"})
    assert not autonomy.in_quiet_hours(NOON)
    assert autonomy.in_quiet_hours(datetime(2026, 12, 18, 13, 30))


def test_update_validates_input(auto):
    _, errors = autonomy.update({"quiet_start": "25:99", "radius_m": "abc"})
    assert len(errors) == 2


@pytest.mark.parametrize("msg,expected", [
    ("eu gosto de calistenia", [("interesse", "calistenia")]),
    ("adoro cibersegurança e Go", [("interesse", "cibersegurança"), ("interesse", "Go")]),
    ("meu hobby é jogar bola", [("hobby", "jogar bola")]),
    ("meu objetivo é ser pentester", [("objetivo", "ser pentester")]),
    ("quero aprender Rust", [("objetivo", "aprender Rust")]),
    ("não gosto de futebol", [("aversao", "futebol")]),
    ("eu treino de manhã", [("habito", "treino de manhã")]),
    ("eu corro", [("hobby", "corrida")]),
])
def test_extract_patterns(msg, expected):
    got = [(d, l) for d, l, _ in userprofile.extract(msg)]
    assert got == expected


def test_extract_ignores_sensitive_and_secrets():
    assert userprofile.extract("eu gosto de política e religião") == []
    assert userprofile.extract("gosto de usar a chave sk-abcdefghijklmnop1234") == []
    assert userprofile.extract("gosto de enviar para joao@example.com") == []
    assert userprofile.extract("meu cpf é 123.456.789-09 e gosto de café") == []
    assert userprofile.extract("tenho depressão mas gosto de música") == []


def test_observe_learns_and_never_stores_message(auto):
    enable()
    learned = userprofile.observe("eu gosto de calistenia e estudo cedo", NOON)
    assert {x["label"] for x in learned} >= {"calistenia"}
    stored = " ".join(str(r) for r in db.rows("SELECT * FROM profile_signals"))
    assert "estudo cedo" not in stored or "habito" in stored
    assert db.rows("SELECT * FROM chat_messages") == []


def test_observe_respects_aprender_permission(auto):
    enable(aprender=False)
    assert userprofile.observe("eu gosto de calistenia", NOON) == []


def test_command_topics_become_observed_interests(auto):
    enable()
    userprofile.observe("estude sobre redes neurais", NOON)
    row = db.row("SELECT * FROM profile_signals WHERE dimension='interesse'")
    assert row["label"] == "redes neurais" and row["source"] == "observado"
    assert row["confidence"] < 0.6


def test_reinforcement_raises_weight_and_confidence(auto):
    first = userprofile.signal("interesse", "python", "observado", now=NOON)
    again = first
    for i in range(1, 6):
        again = userprofile.signal("interesse", "python", "observado", now=NOON + timedelta(minutes=i))
    assert again["weight"] > first["weight"]
    assert again["confidence"] > first["confidence"]
    assert again["evidence"] == 6


def test_declared_beats_observed_confidence(auto):
    a = userprofile.signal("interesse", "go", "observado", now=NOON)
    b = userprofile.signal("interesse", "rust", "declarado", now=NOON)
    assert b["confidence"] > a["confidence"]
    c = userprofile.signal("interesse", "go", "declarado", now=NOON)
    assert c["source"] == "declarado"


def test_weight_decays_over_time(auto):
    row = userprofile.signal("interesse", "xadrez", "declarado", now=NOON)
    later = NOON + timedelta(days=120)
    assert userprofile.current_weight(row, later) < row["weight"] / 3
    assert userprofile.maintain(NOON + timedelta(days=700)) == 1
    assert userprofile.active(now=NOON + timedelta(days=700)) == []


def test_aversion_supersedes_interest_and_back(auto):
    userprofile.signal("interesse", "futebol", "observado", now=NOON)
    userprofile.signal("aversao", "futebol", "declarado", now=NOON)
    assert db.row("SELECT active FROM profile_signals WHERE dimension='interesse'")["active"] == 0
    userprofile.signal("interesse", "futebol", "declarado", now=NOON)
    assert db.row("SELECT active FROM profile_signals WHERE dimension='aversao'")["active"] == 0


def test_declared_signal_syncs_graph_and_forget_removes_it(auto):
    userprofile.signal("interesse", "calistenia", "resposta", now=NOON)
    edge = db.row("SELECT * FROM edges WHERE subject='usuario' AND relation='perfil'")
    assert edge and "calistenia" in edge["object"].lower() and edge["source"] == "perfil"
    assert userprofile.forget_label("calistenia") == 1
    assert db.row("SELECT * FROM edges WHERE subject='usuario' AND relation='perfil'") is None


def test_observed_only_signal_does_not_touch_graph(auto):
    userprofile.signal("interesse", "xadrez", "observado", now=NOON)
    assert db.row("SELECT * FROM edges WHERE subject='usuario' AND relation='perfil'") is None


def test_fit_scores_matches_and_aversions(auto):
    userprofile.signal("interesse", "calistenia", "declarado", now=NOON)
    userprofile.signal("aversao", "futebol", "declarado", now=NOON)
    assert userprofile.fit("novo parque de calistenia abre na cidade", NOON) > 0.3
    assert userprofile.fit("campeonato de futebol", NOON) == 0
    assert userprofile.fit("receita de bolo", NOON) == 0


def test_activity_histogram_and_peak_period(auto):
    enable()
    for i in range(30):
        userprofile.record_activity(datetime(2026, 12, 1 + i % 10, 21, 0))
    assert userprofile.peak_period()[0] == "de noite"
    row = userprofile.derive_habits(NOON)
    assert row and row["label"] == "mais ativo de noite"
    assert userprofile.derive_habits(NOON) is None
    assert not userprofile.good_hour(datetime(2026, 12, 18, 6, 0))
    assert userprofile.good_hour(datetime(2026, 12, 18, 21, 0))


def test_seed_history_uses_studied_topics_once(auto):
    enable()
    db.save_knowledge("resumo", "Golang", "Go é uma linguagem.", "wikipedia")
    assert userprofile.seed_history(NOON) == ["Golang"]
    assert userprofile.seed_history(NOON) == []


def test_first_question_targets_interests_then_other_gaps(auto):
    enable()
    r = curiosity.ask(NOON)
    assert r["asked"]
    assert r["question"]["dimension"] == "interesse" and r["question"]["agent"] == "faisca"
    notif = db.row("SELECT * FROM notifications WHERE kind='pergunta'")
    assert notif and "Faísca" in notif["title"]


def test_question_limits_and_gaps(auto):
    enable()
    assert curiosity.ask(NOON)["asked"]
    assert curiosity.ask(NOON)["reason"] == "intervalo mínimo entre perguntas"
    later = NOON + timedelta(hours=7)
    assert curiosity.ask(later)["asked"]
    assert curiosity.ask(later + timedelta(hours=7))["reason"] == "há perguntas esperando resposta"


def test_question_respects_quiet_hours_and_permission(auto):
    enable()
    assert curiosity.ask(NIGHT)["reason"] == "horário de silêncio"
    assert curiosity.ask(NIGHT, force=True)["asked"]
    autonomy.grant("perguntar", False)
    assert curiosity.ask(NOON, force=True)["reason"] == "sem permissão"


def test_answer_creates_resposta_signals(auto):
    enable()
    q = curiosity.ask(NOON)["question"]
    r = curiosity.answer(q["id"], "calistenia, programação e xadrez", NOON)
    assert r["status"] == "respondida" and len(r["learned"]) == 3
    rows = {x["label"]: x for x in db.rows("SELECT * FROM profile_signals")}
    assert rows["calistenia"]["source"] == "resposta" and rows["calistenia"]["confidence"] >= 0.85
    assert db.row("SELECT status FROM auto_questions WHERE id=?", (q["id"],))["status"] == "respondida"
    assert council.stats("faisca")["hits"] == 1 and council.stats("faisca")["questions"] == 1


def test_answer_sensitive_or_skip_stores_nothing(auto):
    enable()
    q = curiosity.ask(NOON)["question"]
    r = curiosity.answer(q["id"], "minha religião e minha política", NOON)
    assert r["status"] == "ignorada" and db.rows("SELECT * FROM profile_signals") == []
    q2 = curiosity.ask(NOON + timedelta(hours=7))["question"]
    assert curiosity.skip(q2["id"])["status"] == "ignorada"


def test_never_ask_blocks_question_key(auto):
    enable()
    q = curiosity.ask(NOON)["question"]
    curiosity.skip(q["id"], never=True)
    assert q["qkey"] in curiosity.blocked()
    keys = {c["qkey"] for c in curiosity.candidates(NOON)}
    assert q["qkey"] not in keys


def test_followup_and_confirm_questions(auto):
    enable()
    userprofile.signal("interesse", "calistenia", "declarado", now=NOON)
    userprofile.signal("hobby", "xadrez", "declarado", now=NOON)
    kinds = {c["kind"] for c in curiosity.candidates(NOON)}
    assert "follow" in kinds
    old = NOON + timedelta(days=100)
    confirm = [c for c in curiosity.candidates(old) if c["kind"] == "confirm"]
    assert confirm and confirm[0]["agent"] == "duvida"
    q = curiosity.deliver(curiosity.create(confirm[0], old), old)
    r = curiosity.answer(q["id"], "não", old)
    assert r["status"] == "respondida"
    assert db.row("SELECT active FROM profile_signals WHERE key=?", (confirm[0]["qkey"].split(":")[1],))["active"] == 0


def test_habit_answer_maps_period(auto):
    enable()
    userprofile.signal("interesse", "astronomia", "declarado", now=NOON)
    userprofile.signal("interesse", "biologia", "declarado", now=NOON)
    userprofile.signal("interesse", "culinária", "declarado", now=NOON)
    userprofile.signal("interesse", "design", "declarado", now=NOON)
    userprofile.signal("interesse", "eletrônica", "declarado", now=NOON)
    userprofile.signal("hobby", "xadrez", "declarado", now=NOON)
    userprofile.signal("hobby", "leitura", "declarado", now=NOON)
    userprofile.signal("hobby", "corrida", "declarado", now=NOON)
    userprofile.signal("objetivo", "ser dev", "declarado", now=NOON)
    userprofile.signal("objetivo", "ser pentester", "declarado", now=NOON)
    q = curiosity.ask(NOON)["question"]
    assert q["dimension"] == "habito"
    r = curiosity.answer(q["id"], "mais à noite", NOON)
    assert "habito: disponível de noite" in r["learned"]


def test_preference_answer_lowers_notification_limit(auto):
    enable()
    c = {"priority": 1, "agent": "eco", "dimension": "preferencia", "kind": "gap", "qkey": "gap:preferencia:0", "topic": "",
         "question": curiosity.BANK["preferencia"][0], "target": "preferencia"}
    q = curiosity.deliver(curiosity.create(c, NOON), NOON)
    curiosity.answer(q["id"], "poucos avisos, só um resumo", NOON)
    assert autonomy.settings()["max_notifications_day"] == 2


def test_news_candidates_filter_and_rank(auto, monkeypatch):
    monkeypatch.setattr(research, "news", lambda q, limit=6: [
        news_item("Calistenia ganha espaço em academias", "Fonte A"),
        news_item("Ibovespa dispara com calistenia", "Fonte B"),
    ])
    out = discovery.news_candidates("calistenia", 5, NOON)
    assert out and out[0]["kind"] == "novidade" and out[0]["agent"] == "faisca"
    assert out[0]["age_days"] is not None and out[0]["age_days"] < 1


def test_duvida_rejects_bad_candidates(auto):
    userprofile.signal("interesse", "calistenia", "declarado", now=NOON)
    userprofile.signal("aversao", "futebol", "declarado", now=NOON)
    base = {"agent": "faisca", "kind": "novidade", "topic": "calistenia", "body": "", "date": "", "age_days": 1.0}
    cands = [
        dict(base, title="Calistenia: guia completo para iniciantes", url="https://a.com/1", source="A"),
        dict(base, title="Você não vai acreditar nesse segredo da calistenia", url="https://a.com/2", source="B"),
        dict(base, title="Calistenia viral", url="https://www.pinterest.com/x", source="Pinterest"),
        dict(base, title="Receita de bolo de cenoura", url="https://a.com/3", source="C"),
        dict(base, title="Calistenia em notícia velha", url="https://a.com/4", source="D", age_days=40.0),
        dict(base, title="Calistenia e futebol no mesmo treino", url="https://a.com/5", source="E"),
    ]
    kept, dropped = autonomous.duvida_validate(cands, NOON)
    assert [c["title"] for c in kept] == ["Calistenia: guia completo para iniciantes"]
    reasons = {r for _, r in dropped}
    assert {"caça-clique", "fonte de baixa qualidade", "não trata do tema", "notícia velha", "assunto que você disse não curtir"} <= reasons
    assert kept[0]["evidence"] == {"fontes": 1, "confirmado": False, "validado_por": "duvida"}


def test_duvida_counts_independent_sources(auto):
    base = {"agent": "faisca", "kind": "novidade", "topic": "calistenia", "body": "", "date": "", "age_days": 1.0}
    cands = [
        dict(base, title="Parque de calistenia abre em Recife", url="https://a.com/1", source="A"),
        dict(base, title="Recife ganha parque de calistenia", url="https://b.com/1", source="B"),
    ]
    kept, _ = autonomous.duvida_validate(cands, NOON)
    assert all(c["evidence"]["fontes"] == 2 and c["evidence"]["confirmado"] for c in kept)


def test_eco_scores_profile_fit_and_trust(auto):
    userprofile.signal("interesse", "calistenia", "declarado", now=NOON)
    good = {"agent": "faisca", "kind": "novidade", "topic": "calistenia", "title": "Calistenia em alta", "age_days": 0.5,
            "evidence": {"confirmado": True}}
    other = dict(good, topic="culinária", title="Culinária em alta")
    assert autonomous.score(good, NOON) > autonomous.score(other, NOON)
    before = autonomous.score(good, NOON)
    council._bump("faisca", hits=8)
    assert autonomous.score(good, NOON) > before


def test_eco_store_dedupes_and_applies_threshold(auto):
    userprofile.signal("interesse", "calistenia", "declarado", now=NOON)
    c = {"agent": "faisca", "kind": "novidade", "topic": "calistenia", "title": "Calistenia em alta", "body": "", "url": "https://a.com/x",
         "source": "A", "age_days": 0.5, "evidence": {"confirmado": True}}
    assert len(autonomous.eco_store([c], NOON)) == 1
    assert autonomous.eco_store([c], NOON) == []
    assert autonomous.reject_reason(c, NOON) == "já enviada antes"
    weak = dict(c, topic="algo aleatório", title="Algo aleatório sem relação", age_days=13.5, evidence={"confirmado": False})
    assert autonomous.eco_store([weak], NOON) == []


def test_delivery_budget_gap_quiet_and_digest(auto):
    enable()
    userprofile.signal("interesse", "calistenia", "declarado", now=NOON)
    for i in range(5):
        autonomous.eco_store([{"agent": "faisca", "kind": "novidade", "topic": "calistenia", "title": f"Calistenia novidade {i}", "body": "",
                               "url": f"https://a.com/{i}", "source": "A", "age_days": 0.2, "evidence": {"confirmado": True}}], NOON)
    assert autonomous.eco_deliver(NIGHT) == []
    sent = autonomous.eco_deliver(NOON)
    assert len(sent) == 3
    notif = db.row("SELECT * FROM notifications WHERE kind='autonomia'")
    assert "Eco juntou 3" in notif["title"]
    assert autonomous.eco_deliver(NOON + timedelta(minutes=10)) == []
    assert len(autonomous.eco_deliver(NOON + timedelta(hours=3))) == 1
    assert autonomous.eco_deliver(NOON + timedelta(hours=8)) == []
    assert autonomy.notified_today(NOON + timedelta(hours=8)) == 4


def test_delivery_requires_notify_permission(auto):
    enable(notificar=False)
    autonomous.eco_store([{"agent": "faisca", "kind": "novidade", "topic": "x", "title": "Algo x", "url": "u", "source": "A",
                           "age_days": 0, "fit_override": 0.9, "evidence": {"confirmado": True}}], NOON)
    assert autonomous.eco_deliver(NOON) == []
    assert db.rows("SELECT * FROM notifications") == []
    assert len(db.rows("SELECT * FROM auto_feed")) == 1


def test_feedback_adjusts_profile_and_agent_trust(auto):
    userprofile.signal("interesse", "calistenia", "declarado", now=NOON)
    autonomous.eco_store([{"agent": "faisca", "kind": "novidade", "topic": "calistenia", "title": "Calistenia em alta", "url": "u", "source": "A",
                           "age_days": 0, "evidence": {"confirmado": True}}], NOON)
    item = db.row("SELECT * FROM auto_feed")
    w = db.row("SELECT weight FROM profile_signals")["weight"]
    autonomous.feedback(item["id"], 1)
    assert db.row("SELECT weight FROM profile_signals")["weight"] > w
    assert council.stats("faisca")["hits"] == 1
    liked = db.row("SELECT weight FROM profile_signals")["weight"]
    autonomous.feedback(item["id"], -1)
    autonomous.feedback(item["id"], -1)
    assert council.stats("faisca")["misses"] == 2
    row = db.row("SELECT weight, active FROM profile_signals")
    assert row["weight"] < liked and row["active"] == 1
    for _ in range(10):
        autonomous.feedback(item["id"], -1)
    assert db.row("SELECT active FROM profile_signals")["active"] == 0


def test_location_snapshot_rounded_authorized_and_revocable(auto):
    enable()
    context.set_session_location(-8.05428, -34.88129, "Recife, Pernambuco", "gps")
    assert autonomy.location() is None
    assert autonomy.snapshot_location() is None
    autonomy.grant("localizacao", True)
    snap = autonomy.location()
    assert snap["lat"] == -8.05 and snap["lon"] == -34.88 and snap["source"] == "gps"
    autonomy.grant("localizacao", False)
    assert autonomy.location() is None and db.get_setting("autonomy_location") is None


def test_default_location_is_never_used(auto):
    enable(localizacao=True)
    assert context.get_location()["source"] == "padrão"
    assert autonomy.location() is None


def test_nearby_places_parses_overpass(auto, monkeypatch):
    monkeypatch.setattr(discovery, "_get_json", lambda *a, **k: {"elements": [
        {"tags": {"name": "Academia Longe", "leisure": "fitness_centre"}, "lat": -8.07, "lon": -34.88},
        {"tags": {"name": "Academia Perto", "leisure": "fitness_centre"}, "lat": -8.0545, "lon": -34.8815},
        {"tags": {"name": "Sem tag"}, "center": {"lat": -8.05, "lon": -34.88}},
    ]})
    places = discovery.nearby_places(-8.05, -34.88, "calistenia", 3000, 3)
    assert [p["name"] for p in places][:2] == ["Academia Perto", "Academia Longe"]
    assert places[0]["distance"] < places[1]["distance"] and places[0]["kind"] == "academia"
    assert discovery.nearby_places(-8.05, -34.88, "assunto inexistente") == []


def test_forja_finds_opportunities_only_with_location_permission(auto, monkeypatch):
    enable()
    userprofile.signal("interesse", "calistenia", "declarado", now=NOON)
    context.set_session_location(-8.05, -34.88, "Recife, Pernambuco", "gps")
    monkeypatch.setattr(discovery, "_get_json", lambda *a, **k: {"elements": [
        {"tags": {"name": "Academia Perto", "leisure": "fitness_centre"}, "lat": -8.0501, "lon": -34.8801}]})
    assert autonomous.run_forja(NOON) == []
    autonomy.grant("localizacao", True)
    out = autonomous.run_forja(NOON)
    assert out and out[0]["kind"] == "oportunidade" and "Academia Perto" in out[0]["title"]
    assert "openstreetmap.org" in out[0]["url"]


def test_forja_local_events_and_weather_tip(auto, monkeypatch):
    enable(localizacao=True)
    userprofile.signal("interesse", "corrida", "declarado", now=NOON)
    context.set_session_location(-8.05, -34.88, "Recife, Pernambuco", "gps")
    autonomy.snapshot_location()
    monkeypatch.setattr(research, "news", lambda q, limit=6: [news_item("Corrida de rua em Recife abre inscrições", "Fonte A")])
    monkeypatch.setattr(context, "weather", lambda loc=None: {"name": "Recife", "temp": 27, "feels": 29, "humidity": 70, "wind": 10,
                                                              "desc": "céu limpo", "min": 24, "max": 30, "rain": 5})
    out = autonomous.run_forja(NOON)
    kinds = {c["kind"] for c in out}
    assert {"evento", "dica"} <= kinds


def test_weather_tip_rain_prefers_indoor(auto, monkeypatch):
    monkeypatch.setattr(context, "weather", lambda loc=None: {"name": "Recife", "temp": 25, "feels": 26, "humidity": 90, "wind": 10,
                                                              "desc": "chuva", "min": 23, "max": 27, "rain": 80})
    tip = discovery.weather_candidate({"name": "Recife", "lat": -8.05, "lon": -34.88}, ["corrida"])
    assert tip and "coberto" in tip["title"]
    assert discovery.weather_candidate({"name": "Recife", "lat": -8.05, "lon": -34.88}, ["xadrez"]) is None


def test_goal_plans_study_queue_once(auto, monkeypatch):
    enable()
    userprofile.signal("objetivo", "aprender Rust", "resposta", now=NOON)
    monkeypatch.setattr(study, "study", lambda t, include_news=True, **k: {"ok": False, "topic": t, "error": "offline"})
    out = autonomous.run_estudo(NOON)
    assert any("Rust" in c["title"] for c in out)
    assert "Rust" in study.queue()
    assert not [c for c in autonomous.run_estudo(NOON) if c["agent"] == "forja"]


def test_autonomous_study_adds_candidate(auto, monkeypatch):
    enable()
    userprofile.signal("interesse", "golang", "declarado", now=NOON)
    monkeypatch.setattr(study, "study", lambda t, include_news=True, **k: {
        "ok": True, "topic": t, "links": [{"url": "https://pt.wikipedia.org/wiki/Go"}], "definition": "Go é uma linguagem.",
        "summary": "Go é uma linguagem.", "flashcards": [("q", "a")], "concepts": ["goroutine"], "learned": 4, "sources": ["wikipedia"], "rejected": []})
    out = autonomous.run_estudo(NOON)
    assert out and out[0]["kind"] == "estudo" and out[0]["url"].endswith("/Go")
    assert autonomous.run_estudo(NOON + timedelta(days=1)) == []


def test_full_cycle_end_to_end(auto, monkeypatch):
    enable()
    userprofile.signal("interesse", "calistenia", "declarado", now=NOON)
    monkeypatch.setattr(research, "news", lambda q, limit=6: [
        news_item("Calistenia: 5 exercícios para iniciantes", "Fonte A"),
        news_item("Você não vai acreditar nesta calistenia", "Fonte B"),
    ])
    monkeypatch.setattr(study, "study", lambda t, include_news=True, **k: {"ok": False, "topic": t, "error": "offline"})
    r = autonomous.tick(NOON, force=True)
    assert set(r["ran"]) >= {"manutencao", "pesquisa", "estudo", "pergunta"}
    assert r["guardados"] == 1 and r["descartados"] == 1 and r["avisos"] == 1
    notif = [n["kind"] for n in db.rows("SELECT * FROM notifications")]
    assert "autonomia" in notif and "pergunta" in notif
    log = {x["agent"] for x in autonomy.recent_log()}
    assert {"faisca", "duvida", "eco", "nexo"} <= log
    again = autonomous.tick(NOON + timedelta(minutes=5))
    assert again["ran"] == [] and again["guardados"] == 0


def test_tick_runs_only_due_tasks_and_survives_failures(auto, monkeypatch):
    enable()
    userprofile.signal("interesse", "calistenia", "declarado", now=NOON)

    def boom(q, limit=6):
        raise RuntimeError("rede caiu")

    monkeypatch.setattr(research, "news", boom)
    monkeypatch.setattr(study, "study", lambda t, include_news=True, **k: {"ok": False, "topic": t, "error": "offline"})
    r = autonomous.tick(NOON)
    assert r["erros"] and any(x["status"] == "erro" for x in autonomy.recent_log())
    assert "manutencao" in r["ran"]
    nxt = autonomous.tick(NOON + timedelta(minutes=20))
    assert "manutencao" not in nxt["ran"]


def test_tick_blocks_overlapping_runs(auto):
    enable()
    assert autonomous._lock.acquire(blocking=False)
    try:
        assert autonomous.tick(NOON, force=True)["reason"] == "já existe um ciclo em andamento"
    finally:
        autonomous._lock.release()


def test_wipe_removes_everything(auto):
    enable(localizacao=True)
    userprofile.signal("interesse", "calistenia", "resposta", now=NOON)
    curiosity.ask(NOON)
    autonomy.wipe()
    for table in ("profile_signals", "auto_questions", "auto_feed"):
        assert db.rows(f"SELECT * FROM {table}") == []
    assert db.row("SELECT * FROM edges WHERE subject='usuario' AND relation='perfil'") is None
    assert db.get_setting("autonomy_location") is None


def test_export_has_no_raw_chat(auto):
    enable()
    userprofile.observe("eu gosto de calistenia", NOON)
    data = userprofile.export()
    assert data["sinais"] and "mensagens" not in data


def test_scheduler_does_not_duplicate_lifecycle_managed_autonomy(env, monkeypatch):
    monkeypatch.setattr(routines.config, "SCHEDULER", True)
    routines.start()
    try:
        scheduler = routines._state["scheduler"]
        assert scheduler.get_job("autonomy") is None
        assert scheduler.get_job("reminders") is not None
    finally:
        routines.stop()


def say(msg):
    return engine.handle(msg)


def test_chat_commands_flow(auto):
    assert "desligada" in say("autonomia")["text"]
    assert "Autonomia ligada" in say("ativar autonomia")["text"]
    assert autonomy.allowed("aprender") and not autonomy.allowed("localizacao")
    assert "Permissão concedida" in say("permitir localização")["text"]
    assert autonomy.settings()["permissions"]["localizacao"]
    assert "revogada" in say("revogar localizacao")["text"]
    assert "Autonomia pausada por 2h" in say("pausar autonomia 2h")["text"]
    assert "retomada" in say("retomar autonomia")["text"]
    assert "Horário de silêncio: 23:00 às 07:30" in say("silêncio das 23h as 7 30")["text"]
    assert "desligada" in say("desativar autonomia")["text"]


def test_chat_learns_then_profile_and_forget(auto):
    say("ativar autonomia")
    say("eu gosto de Calistenia e programação")
    out = say("meu perfil")["text"]
    assert "Calistenia" in out and "programação" in out
    assert "Esqueci" in say("esqueça calistenia")["text"]
    assert "Calistenia" not in say("meu perfil")["text"]


def test_chat_answer_question_and_discoveries(auto):
    say("ativar autonomia")
    assert "Não tenho nenhuma pergunta" in say("responder xadrez")["text"]
    curiosity.ask(NOON, force=True)
    assert "Faísca" in say("perguntas pendentes")["text"]
    out = say("responder Xadrez, Rust")["text"]
    assert "Xadrez" in out and "Rust" in out
    assert "Ainda não tenho descobertas" in say("descobertas")["text"]


def test_chat_wipe_asks_for_confirmation(auto):
    say("ativar autonomia")
    say("eu gosto de xadrez")
    r = say("esqueça tudo")
    assert r["pending"] and db.rows("SELECT * FROM profile_signals")
    engine.handle_confirm(r["pending"]["token"], True)
    assert db.rows("SELECT * FROM profile_signals") == []


def test_chat_run_command(auto, monkeypatch):
    monkeypatch.setattr(study, "study", lambda t, include_news=True, **k: {"ok": False, "topic": t, "error": "offline"})
    assert "desligada" in say("rodar autonomia")["text"]
    say("ativar autonomia")
    assert "Rodei os agentes" in say("rodar autonomia agora")["text"]


def test_unrelated_phrases_fall_through(auto):
    assert autocmd.route("libere espaço no disco") is None
    assert autocmd.route("oi") is None
    assert engine.handle("oi")["intent"] == "saudacao"


def test_help_lists_autonomy_category(auto):
    assert "ativar autonomia" in say("ajuda")["text"]


def test_observe_from_engine_only_when_enabled(auto):
    engine.handle("eu gosto de xadrez")
    assert db.rows("SELECT * FROM profile_signals") == []
    engine.handle("ativar autonomia")
    engine.handle("eu gosto de xadrez")
    assert db.row("SELECT label FROM profile_signals")["label"] == "xadrez"


def test_api_flow(auto):
    c = TestClient(app)
    ov = c.get("/api/autonomy").json()
    assert not ov["status"]["enabled"] and len(ov["agents"]) == 5
    assert c.post("/api/autonomy/run", json={}).status_code == 409
    ov = c.post("/api/autonomy/enable", json={}).json()
    assert ov["status"]["active"] and ov["status"]["permissions"]["notificar"]
    assert c.post("/api/autonomy/permission", json={"name": "localização", "granted": True}).json()["status"]["permissions"]["localizacao"]
    assert c.post("/api/autonomy/permission", json={"name": "xyz", "granted": True}).status_code == 400
    assert c.post("/api/autonomy/settings", json={"quiet_start": "25:00"}).status_code == 400
    s = c.post("/api/autonomy/settings", json={"quiet_start": "21:30", "max_notifications_day": 2}).json()["status"]
    assert s["quiet_hours"]["start"] == "21:30" and s["limits"]["max_notifications_day"] == 2
    add = c.post("/api/autonomy/profile/add", json={"dimension": "interesse", "label": "calistenia"})
    assert add.status_code == 200
    assert c.post("/api/autonomy/profile/add", json={"dimension": "interesse", "label": "minha religião"}).status_code == 400
    prof = c.get("/api/autonomy/profile").json()
    sid = prof["signals"]["interesse"][0]["id"]
    assert c.post("/api/autonomy/profile/forget", json={"id": sid}).json() == {"ok": True}
    assert c.post("/api/autonomy/profile/forget", json={"id": sid}).status_code == 404
    assert c.post("/api/autonomy/pause", json={"minutes": 30}).json()["status"]["paused_until"]
    assert c.post("/api/autonomy/resume", json={}).json()["status"]["active"]
    assert c.get("/api/autonomy/log").json()["items"]
    exp = c.get("/api/autonomy/export")
    assert exp.status_code == 200 and "attachment" in exp.headers["content-disposition"]
    assert c.post("/api/autonomy/wipe", json={"confirm": "nao"}).status_code == 400
    assert c.post("/api/autonomy/wipe", json={"confirm": "APAGAR"}).status_code == 200
    assert c.post("/api/autonomy/disable", json={}).json()["status"]["enabled"] is False


def test_api_questions_and_feed(auto, monkeypatch):
    c = TestClient(app)
    c.post("/api/autonomy/enable", json={})
    q = curiosity.ask(NOON, force=True)["question"]
    items = c.get("/api/autonomy/questions").json()["items"]
    assert items[0]["agent_name"] == "Faísca"
    r = c.post("/api/autonomy/questions/answer", json={"id": q["id"], "answer": "xadrez"}).json()
    assert r["status"] == "respondida"
    assert c.post("/api/autonomy/questions/answer", json={"id": q["id"], "answer": "outra"}).status_code == 404
    autonomous.eco_store([{"agent": "faisca", "kind": "novidade", "topic": "xadrez", "title": "Xadrez em alta", "url": "u", "source": "A",
                           "age_days": 0, "evidence": {"confirmado": True}}], NOON)
    item = c.get("/api/autonomy/feed").json()["items"][0]
    assert item["agent_name"] == "Faísca" and "xadrez" in item["why"].lower()
    assert c.post("/api/autonomy/feed/feedback", json={"id": item["id"], "vote": 1}).json() == {"ok": True}
    assert c.post("/api/autonomy/feed/feedback", json={"id": item["id"], "vote": 0}).status_code == 400
    assert c.post("/api/autonomy/feed/seen", json={"id": item["id"]}).status_code == 200
    assert c.post("/api/autonomy/feed/dismiss", json={"id": item["id"]}).json() == {"ok": True}
    assert c.get("/api/autonomy/feed").json()["items"] == []


def test_api_location_post_refreshes_snapshot(auto):
    c = TestClient(app)
    c.post("/api/autonomy/enable", json={})
    c.post("/api/autonomy/permission", json={"name": "localizacao", "granted": True})
    c.post("/api/location", json={"lat": -8.05428, "lon": -34.88129, "name": "Recife, Pernambuco", "source": "gps"})
    snap = db.get_setting("autonomy_location")
    assert snap["lat"] == -8.05 and snap["name"] == "Recife, Pernambuco"
