import json
from contextlib import asynccontextmanager
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import (
    agents, autonomous, autonomy, brain, cognition, config, context, council, curiosity, db, engine, history, lab,
    memory, oplog, orchestrator, paths, reasoning, replies, roundtable, routines, skills, text, userprofile,
)

from pathlib import Path

@asynccontextmanager
async def lifespan(app):
    engine.bootstrap()
    routines.start()
    try:
        _start_autonomy_loop()
        yield
    finally:
        _stop_autonomy_loop()
        routines.stop()


app = FastAPI(title="Topy", lifespan=lifespan)

BASE_DIR = Path(__file__).resolve().parent
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")


def _host_only(value):
    return (urlparse("//" + value).hostname or "") if value else ""


@app.middleware("http")
async def local_guard(request: Request, call_next):
    host = request.headers.get("host", "")
    name = host.rsplit(":", 1)[0] if not host.startswith("[") else host.split("]")[0] + "]"
    if name not in config.ALLOWED_HOSTS:
        return JSONResponse({"detail": "host não permitido"}, status_code=403)
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        origin = request.headers.get("origin")
        if origin and _host_only(origin.split("://", 1)[-1]) not in {"localhost", "127.0.0.1", "[::1]", "::1", "testserver"}:
            return JSONResponse({"detail": "origem não permitida"}, status_code=403)
        if "application/json" not in request.headers.get("content-type", ""):
            return JSONResponse({"detail": "use application/json"}, status_code=415)
    return await call_next(request)


class ChatIn(BaseModel):
    message: str = Field(max_length=4000)


class FeedbackIn(BaseModel):
    reply_id: int
    vote: int = Field(ge=-1, le=1)


class ConfirmIn(BaseModel):
    token: str
    accept: bool = True


class ClipboardIn(BaseModel):
    text: str = Field(default="", max_length=100000)


class ConversationIn(BaseModel):
    id: int


class TrainIn(BaseModel):
    topic: str = Field(default="", max_length=200)


class CouncilIn(BaseModel):
    problem: str = Field(min_length=1, max_length=2000)
    force: bool = False


class RoundtableIn(BaseModel):
    topic: str = Field(min_length=2, max_length=300)
    context_topic: str = Field(default="", max_length=200)
    rounds: int = Field(default=3, ge=1, le=3)
    pace: float = Field(default=1.0, ge=0, le=roundtable.MAX_PACE)


class DecisionIn(BaseModel):
    id: int


class DecisionFeedbackIn(BaseModel):
    id: int
    vote: int = Field(ge=-1, le=1)


class OrchestrateIn(BaseModel):
    problem: str = Field(min_length=1, max_length=2000)
    allow_research: bool = False
    max_attempts: int = Field(default=orchestrator.MAX_ATTEMPTS, ge=1, le=len(orchestrator.STRATEGIES))


class SkillSuggestIn(BaseModel):
    problem: str = Field(min_length=1, max_length=2000)
    area: str | None = Field(default=None, max_length=20)


STATIC_DIR = config.BASE_DIR / "static"




@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    logo = STATIC_DIR / "logo.png"
    return FileResponse(logo) if logo.exists() else Response(status_code=204)


@app.post("/api/chat")
def chat(body: ChatIn):
    reply = engine.handle(body.message)
    history.record(body.message, reply)
    return reply


@app.get("/api/chat/history")
def chat_history():
    return {"conversation_id": history.current_id(), "messages": history.messages()}


@app.get("/api/conversations")
def conversations():
    return {"items": history.conversations(), "current": history.current_id()}

@app.get("/")
def index():
    return FileResponse(STATIC_DIR / "app.html")

@app.post("/api/conversations/new")
def conversation_new():
    """Limpar conversa: a atual fica guardada no histórico e começa uma vazia."""
    return {"conversation_id": history.new()}


@app.post("/api/conversations/open")
def conversation_open(body: ConversationIn):
    if history.open_(body.id) is None:
        raise HTTPException(404, "conversa não encontrada")
    return {"conversation_id": body.id, "messages": history.messages(body.id)}


@app.post("/api/conversations/delete")
def conversation_delete(body: ConversationIn):
    if not history.delete(body.id):
        raise HTTPException(404, "conversa não encontrada")
    return {"ok": True}


@app.post("/api/feedback")
def feedback(body: FeedbackIn):
    if body.vote == 0 or not replies.feedback(body.reply_id, body.vote):
        raise HTTPException(400, "feedback inválido")
    return {"ok": True}


@app.post("/api/confirm")
def confirm(body: ConfirmIn):
    reply = engine.handle_confirm(body.token, body.accept)
    history.record("", reply)
    return reply


@app.post("/api/clipboard")
def clipboard_read(body: ClipboardIn):
    reply = engine.handle_clipboard(body.text)
    history.record("📋 ler clipboard", reply)
    return reply


@app.post("/api/train")
def train(body: TrainIn):
    result = agents.train(body.topic or None)
    return {"text": agents.render(result), "debate": result, "sources": result.get("links", [])}


@app.get("/api/graph")
def graph():
    """Entrega um grafo navegável: relações apontam apenas para conceitos existentes."""
    nodes = db.rows("SELECT norm, name, created_at FROM nodes ORDER BY name COLLATE NOCASE")
    node_keys = {node["norm"] for node in nodes}
    all_edges = db.rows(
        "SELECT id, subject, relation, object, weight, source, updated_at "
        "FROM edges ORDER BY weight DESC, updated_at DESC, id DESC"
    )
    edges = []
    for row in all_edges:
        source_node = row["subject"]
        target_node = text.norm(row["object"])
        # Não desenha arestas órfãs, auto-relações ou fatos sem nó de destino.
        if source_node not in node_keys or target_node not in node_keys or source_node == target_node:
            continue
        edge = dict(row)
        edge["source_node"] = source_node
        edge["target_node"] = target_node
        edges.append(edge)
    return {
        "nodes": nodes,
        "edges": edges,
        "stats": {
            "nodes": len(nodes),
            "edges": len(edges),
            "total_edges": len(all_edges),
            "hidden_edges": len(all_edges) - len(edges),
        },
    }


@app.get("/api/knowledge")
def knowledge(kind: str | None = None):
    return {"items": db.list_knowledge(kind), "stats": brain.stats()}


@app.post("/api/knowledge/clean")
def knowledge_clean():
    return {"removed": brain.clean_noise(), "stats": brain.stats()}


class LocationIn(BaseModel):
    lat: float | None = Field(default=None, ge=-90, le=90)
    lon: float | None = Field(default=None, ge=-180, le=180)
    name: str = Field(default="", max_length=80)
    source: str = Field(default="gps", pattern="^(gps|ip)$")
    city: str = Field(default="", max_length=80)
    auto: bool = False


@app.get("/api/location")
def location_get():
    return {"location": context.get_location()}


@app.post("/api/location")
def location_set(body: LocationIn):
    if body.auto:
        context.clear_manual()
    elif body.city.strip():
        if not context.set_location(body.city):
            raise HTTPException(404, "cidade não encontrada")
    elif body.lat is not None and body.lon is not None:
        context.set_session_location(body.lat, body.lon, body.name, body.source)
    else:
        raise HTTPException(400, "informe lat/lon, city ou auto")
    autonomy.snapshot_location()
    return {"location": context.get_location()}


@app.get("/api/agents")
def agent_profiles():
    return {"items": agents.profiles()}


@app.get("/api/debates")
def debates():
    out = []
    for r in db.rows("SELECT * FROM debates ORDER BY id DESC LIMIT 20"):
        out.append({"id": r["id"], "created_at": r["created_at"], **json.loads(r["transcript"])})
    return {"items": out}


@app.get("/api/notes")
def notes():
    return {
        "notes": context.list_notes(),
        "reminders": context.list_reminders(),
        "aliases": paths.aliases(),
    }


@app.get("/api/notifications")
def notifications():
    items = routines.pending_notifications()
    for n in items:
        history.add("assistant", f"{n['title']}\n{n['body']}")
    return {"items": items}


# ---------------------------------------------------------------- memória, raciocínio e laboratório

class ProblemIn(BaseModel):
    problem: str = Field(min_length=1, max_length=2000)


class QueryIn(BaseModel):
    query: str = Field(min_length=1, max_length=500)


class RelateIn(BaseModel):
    a: str = Field(min_length=1, max_length=120)
    b: str = Field(min_length=1, max_length=120)
    relation: str = Field(default="relaciona-se com", max_length=60)


class ResolveIn(BaseModel):
    id: int
    keep: str = Field(default="auto", pattern="^(a|b|auto)$")


class LabRunIn(BaseModel):
    code: str = Field(min_length=1, max_length=20000)
    tests: list[str] | str = Field(default_factory=list)
    title: str = Field(default="", max_length=120)
    repair: bool = True


class LabCreateIn(BaseModel):
    spec: str = Field(min_length=1, max_length=2000)


def _cycle_out(res):
    return engine._cycle_payload(res) | {"text": cognition.render(res)}


@app.get("/api/cognition/indicators")
def cognition_indicators():
    return oplog.indicators()


@app.get("/api/cognition/history")
def cognition_history(module: str | None = None, limit: int = 50):
    if module and module not in oplog.MODULES:
        raise HTTPException(400, "módulo inválido")
    return {"items": oplog.history(module, limit)}


@app.post("/api/cognition/cycle")
def cognition_cycle(body: ProblemIn):
    res = cognition.cycle(body.problem)
    return _cycle_out(res)


@app.get("/api/cognition/cycles")
def cognition_cycles(limit: int = 20):
    return {"items": cognition.cycles(max(1, min(limit, 100)))}


@app.post("/api/reason")
def reason(body: ProblemIn):
    board = reasoning.reason(body.problem)
    return {"session_id": board["session_id"], "type": board["analysis"]["type"], "steps": board["steps"],
            "hypotheses": board["hypotheses"], "turns": board["turns"], "comparison": board.get("comparison", []),
            "conclusion": board["conclusion"], "confidence": board["confidence"],
            "justification": board.get("justification", []), "text": reasoning.render(board)}


@app.get("/api/reason/sessions")
def reason_sessions(limit: int = 20):
    return {"items": reasoning.sessions(max(1, min(limit, 100)))}


@app.get("/api/reason/sessions/{sid}")
def reason_session(sid: int):
    s = reasoning.session(sid)
    if not s:
        raise HTTPException(404, "sessão não encontrada")
    return s


@app.post("/api/memory/recall")
def memory_recall(body: QueryIn):
    return memory.recall(body.query)


@app.get("/api/memory/associations")
def memory_associations(term: str):
    return {"term": term, "items": memory.associations(term)}


@app.post("/api/memory/relate")
def memory_relate(body: RelateIn):
    eid = memory.associate(body.a, body.b, body.relation or "relaciona-se com")
    if not eid:
        raise HTTPException(400, "termos inválidos")
    return {"edge_id": eid, "path": memory.path(body.a, body.b)}


@app.get("/api/memory/experiences")
def memory_experiences(topic: str | None = None, limit: int = 30):
    return {"items": memory.experiences(topic, max(1, min(limit, 200)))}


@app.get("/api/memory/contradictions")
def memory_contradictions(status: str = "aberta", scan: bool = True):
    if status not in ("aberta", "resolvida", "todas"):
        raise HTTPException(400, "status inválido")
    if scan:
        memory.detect_contradictions()
    return {"items": memory.list_contradictions(None if status == "todas" else status)}


@app.post("/api/memory/contradictions/resolve")
def memory_resolve(body: ResolveIn):
    r = memory.resolve_contradiction(body.id, body.keep)
    if not r:
        raise HTTPException(404, "contradição inexistente ou já resolvida")
    return r


@app.post("/api/lab/run")
def lab_run(body: LabRunIn):
    return lab.experiment(body.code, body.tests, title=body.title, repair=body.repair)


@app.post("/api/lab/create")
def lab_create(body: LabCreateIn):
    return lab.create(body.spec)


@app.get("/api/lab/experiments")
def lab_experiments(limit: int = 30):
    return {"items": lab.list_experiments(max(1, min(limit, 200))), "strategies": lab.strategies()}


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.post("/api/council")
def council_convene(body: CouncilIn):
    return council.convene(body.problem, force=body.force)


@app.post("/api/council/second")
def council_second(body: DecisionIn):
    try:
        return council.second_analysis(body.id)
    except LookupError:
        raise HTTPException(404, "decisão não encontrada")


@app.get("/api/council/decisions")
def council_decisions(limit: int = 30):
    return {"items": council.decisions(limit)}


@app.get("/api/council/decisions/{did}")
def council_decision(did: int):
    d = council.decision(did)
    if not d:
        raise HTTPException(404, "decisão não encontrada")
    return d


@app.post("/api/council/feedback")
def council_feedback(body: DecisionFeedbackIn):
    d = council.feedback(body.id, body.vote)
    if not d:
        raise HTTPException(404, "decisão não encontrada")
    return {"id": d["id"], "feedback": d["feedback"], "agents": council.profiles()}


@app.get("/api/council/agents")
def council_agents():
    return {"items": council.profiles()}


# ---------------------------------------------------------------- orquestrador e habilidades

@app.post("/api/orchestrator/run")
def orchestrator_run(body: OrchestrateIn):
    return orchestrator.run(body.problem, allow_research=body.allow_research, max_attempts=body.max_attempts)


@app.get("/api/orchestrator/runs")
def orchestrator_runs(limit: int = 20):
    return {"items": orchestrator.runs(limit)}


@app.get("/api/orchestrator/runs/{rid}")
def orchestrator_get(rid: int):
    r = orchestrator.get(rid)
    if not r:
        raise HTTPException(404, "orquestração não encontrada")
    return r


@app.post("/api/orchestrator/feedback")
def orchestrator_feedback(body: DecisionFeedbackIn):
    r = orchestrator.feedback(body.id, body.vote)
    if not r:
        raise HTTPException(404, "orquestração não encontrada")
    return {"id": r["id"], "feedback": r["feedback"]}


@app.get("/api/skills")
def skills_list(area: str | None = None, kind: str | None = None, status: str = "ativa", agent: str | None = None, limit: int = 50):
    if status not in ("ativa", "arquivada", "todas"):
        raise HTTPException(400, "status inválido")
    if agent and agent not in agents.AGENT_AVATARS:
        raise HTTPException(400, "agente inválido")
    return {"items": skills.catalog(area, kind, None if status == "todas" else status, agent, limit), "stats": skills.stats()}


@app.post("/api/skills/suggest")
def skills_suggest(body: SkillSuggestIn):
    return {"items": skills.suggest(body.problem, body.area)}


@app.get("/api/skills/{sid}")
def skills_get(sid: int):
    sk = skills.get(sid)
    if not sk:
        raise HTTPException(404, "habilidade não encontrada")
    return {**sk, "agents": skills.agents_of(sid), "history": skills.history(sid, 20)}


@app.post("/api/skills/{sid}/archive")
def skills_archive(sid: int, archived: bool = True):
    sk = skills.archive(sid, archived)
    if not sk:
        raise HTTPException(404, "habilidade não encontrada")
    return sk


# ---------------------------------------------------------------- sala de conversa dos agentes

@app.post("/api/roundtable/stream")
def roundtable_stream(body: RoundtableIn):
    """Conversa ao vivo: uma linha JSON por evento (fases, pesquisas, falas), com pausas entre as falas."""
    def lines():
        for event in roundtable.stream(body.topic, body.rounds, body.pace, body.context_topic):
            yield json.dumps(event, ensure_ascii=False) + "\n"

    return StreamingResponse(
        lines(), media_type="application/x-ndjson",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@app.get("/api/roundtable/history")
def roundtable_history(limit: int = 20):
    return {"items": roundtable.history(max(1, min(limit, 100)))}


@app.get("/api/roundtable/{rid}")
def roundtable_get(rid: int):
    r = roundtable.get(rid)
    if not r:
        raise HTTPException(404, "conversa não encontrada")
    return r


# ---------------------------------------------------------------- Topy Autonomous

class AutoSettingsIn(BaseModel):
    enabled: bool | None = None
    permissions: dict[str, bool] | None = None
    quiet_start: str | None = Field(default=None, max_length=5)
    quiet_end: str | None = Field(default=None, max_length=5)
    max_notifications_day: int | None = Field(default=None, ge=0, le=20)
    max_questions_day: int | None = Field(default=None, ge=0, le=10)
    min_gap_minutes: int | None = Field(default=None, ge=0, le=720)
    question_gap_hours: int | None = Field(default=None, ge=0, le=72)
    radius_m: int | None = Field(default=None, ge=500, le=20000)
    intervals: dict[str, int] | None = None


class AutoEnableIn(BaseModel):
    grant_defaults: bool = True


class AutoPauseIn(BaseModel):
    minutes: int = Field(default=240, ge=1, le=10080)


class AutoPermissionIn(BaseModel):
    name: str = Field(max_length=30)
    granted: bool


class AutoRunIn(BaseModel):
    force: bool = True
    only: list[str] | None = None


class AutoSignalIn(BaseModel):
    dimension: str = Field(max_length=20)
    label: str = Field(min_length=2, max_length=60)


class AutoIdIn(BaseModel):
    id: int


class AutoVoteIn(BaseModel):
    id: int
    vote: int = Field(ge=-1, le=1)


class AutoAnswerIn(BaseModel):
    id: int
    answer: str = Field(max_length=600)


class AutoSkipIn(BaseModel):
    id: int
    never: bool = False


class AutoWipeIn(BaseModel):
    confirm: str = Field(max_length=20)


def _auto_overview():
    return {
        "status": autonomy.status(),
        "agents": autonomous.agent_cards(),
        "coverage": userprofile.coverage(),
        "periods": userprofile.active_periods(),
    }


@app.get("/api/autonomy")
def autonomy_overview():
    return _auto_overview()


@app.post("/api/autonomy/settings")
def autonomy_settings(body: AutoSettingsIn):
    _, errors = autonomy.update(body.model_dump(exclude_none=True))
    if errors:
        raise HTTPException(400, "; ".join(errors))
    return _auto_overview()


@app.post("/api/autonomy/enable")
def autonomy_enable(body: AutoEnableIn):
    autonomy.enable(body.grant_defaults)
    return _auto_overview()


@app.post("/api/autonomy/disable")
def autonomy_disable():
    autonomy.disable()
    return _auto_overview()


@app.post("/api/autonomy/pause")
def autonomy_pause(body: AutoPauseIn):
    autonomy.pause(body.minutes)
    return _auto_overview()


@app.post("/api/autonomy/resume")
def autonomy_resume():
    autonomy.resume()
    return _auto_overview()


@app.post("/api/autonomy/permission")
def autonomy_permission(body: AutoPermissionIn):
    perm = autonomy.resolve_permission(body.name)
    if not perm:
        raise HTTPException(400, "permissão inválida")
    if body.granted and not autonomy.settings()["enabled"]:
        autonomy.enable(False)
    autonomy.grant(perm, body.granted)
    return _auto_overview()


@app.post("/api/autonomy/run")
def autonomy_run(body: AutoRunIn):
    if not autonomy.enabled():
        raise HTTPException(409, "autonomia desligada ou pausada")
    only = [t for t in (body.only or []) if t in autonomy.TASKS + ("pergunta",)] or None
    return {"result": autonomous.tick(force=body.force, only=only), **_auto_overview()}


@app.get("/api/autonomy/profile")
def autonomy_profile():
    return {"signals": userprofile.view(), "coverage": userprofile.coverage(), "periods": userprofile.active_periods()}


@app.post("/api/autonomy/profile/add")
def autonomy_profile_add(body: AutoSignalIn):
    if body.dimension not in userprofile.DIMENSIONS:
        raise HTTPException(400, "dimensão inválida")
    row = userprofile.signal(body.dimension, body.label, "declarado")
    if not row:
        raise HTTPException(400, "texto inválido ou sensível")
    return {"signal": row}


@app.post("/api/autonomy/profile/forget")
def autonomy_profile_forget(body: AutoIdIn):
    if not userprofile.forget(body.id):
        raise HTTPException(404, "item não encontrado")
    autonomy.log("nexo", "esqueceu", f"item {body.id} removido a pedido do usuário")
    return {"ok": True}


@app.get("/api/autonomy/feed")
def autonomy_feed(limit: int = 40, status: str | None = None):
    return {"items": autonomous.feed(max(1, min(limit, 200)), status)}


@app.post("/api/autonomy/feed/feedback")
def autonomy_feed_feedback(body: AutoVoteIn):
    if body.vote == 0 or not autonomous.feedback(body.id, body.vote):
        raise HTTPException(400, "feedback inválido")
    return {"ok": True}


@app.post("/api/autonomy/feed/dismiss")
def autonomy_feed_dismiss(body: AutoIdIn):
    if not autonomous.dismiss(body.id):
        raise HTTPException(404, "item não encontrado")
    return {"ok": True}


@app.post("/api/autonomy/feed/seen")
def autonomy_feed_seen(body: AutoIdIn):
    autonomous.mark_seen(body.id)
    return {"ok": True}


@app.get("/api/autonomy/questions")
def autonomy_questions(limit: int = 30):
    items = curiosity.listing(max(1, min(limit, 100)))
    for q in items:
        q["agent_name"] = autonomous.name_of(q["agent"])
    return {"items": items}


@app.post("/api/autonomy/questions/answer")
def autonomy_answer(body: AutoAnswerIn):
    r = curiosity.answer(body.id, body.answer)
    if not r:
        raise HTTPException(404, "pergunta não encontrada ou já encerrada")
    return r


@app.post("/api/autonomy/questions/skip")
def autonomy_skip(body: AutoSkipIn):
    r = curiosity.skip(body.id, body.never)
    if not r:
        raise HTTPException(404, "pergunta não encontrada ou já encerrada")
    return r


@app.get("/api/autonomy/log")
def autonomy_log(limit: int = 60):
    return {"items": autonomy.recent_log(max(1, min(limit, 300)))}


@app.get("/api/autonomy/export")
def autonomy_export():
    return Response(
        userprofile.dump_json(), media_type="application/json",
        headers={"Content-Disposition": "attachment; filename=topy-autonomia.json"},
    )


@app.post("/api/autonomy/wipe")
def autonomy_wipe(body: AutoWipeIn):
    if body.confirm != "APAGAR":
        raise HTTPException(400, "confirmação inválida")
    autonomy.wipe()
    return _auto_overview()

# ============================================================================
# AUTONOMIA INTERNA — inicializada junto com o lifespan do servidor
# ============================================================================
import threading as _threading

_autonomy_thread = None
_autonomy_stop_event = None
_autonomy_thread_guard = _threading.Lock()


def _start_autonomy_loop() -> None:
    """Ativa o ciclo autônomo sem depender de abas ou ações na interface."""
    global _autonomy_thread, _autonomy_stop_event
    with _autonomy_thread_guard:
        if _autonomy_thread is not None and _autonomy_thread.is_alive():
            return
        autonomy.enable(grant_defaults=True)
        stop_event = _threading.Event()

        def _loop():
            # O primeiro ciclo começa assim que o servidor termina o bootstrap.
            while not stop_event.is_set():
                try:
                    autonomous.tick_safe()
                except Exception as exc:
                    autonomy.log("sistema", "falha no ciclo", f"{type(exc).__name__}: {exc}", "erro")
                if stop_event.wait(60):
                    break

        _autonomy_stop_event = stop_event
        _autonomy_thread = _threading.Thread(target=_loop, name="topy-autonomy", daemon=True)
        _autonomy_thread.start()


def _stop_autonomy_loop() -> None:
    """Pede ao ciclo em background que encerre quando o servidor parar."""
    global _autonomy_thread, _autonomy_stop_event
    with _autonomy_thread_guard:
        stop_event = _autonomy_stop_event
        thread = _autonomy_thread
        if stop_event is not None:
            stop_event.set()
    if thread is not None and thread.is_alive():
        thread.join(timeout=2)
    with _autonomy_thread_guard:
        if thread is None or not thread.is_alive():
            _autonomy_thread = None
            _autonomy_stop_event = None
