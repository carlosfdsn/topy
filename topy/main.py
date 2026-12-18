import base64
import binascii
import json
import ipaddress
import shlex
import subprocess
import os
import shutil
import asyncio
import codecs
import queue
import signal
import threading
from contextlib import asynccontextmanager
from urllib.parse import urlparse
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import (
    agents, brain, cognition, config, context, council, db, engine, history, lab, memory, oplog, paths, reasoning,
    replies, roundtable, routines,
)


from . import graphgen


@asynccontextmanager
async def lifespan(app):
    engine.bootstrap()
    routines.start()
    yield
    routines.stop()


app = FastAPI(title="Topy", lifespan=lifespan)


def _host_only(value):
    return (urlparse("//" + value).hostname or "") if value else ""


def _is_allowed_host(hostname):
    """Aceita loopback e IPs privados da LAN, sem expor o Topy à internet."""
    if hostname in config.ALLOWED_HOSTS:
        return True
    try:
        address = ipaddress.ip_address(hostname)
        return address.version == 4 and address.is_private
    except ValueError:
        return False


@app.middleware("http")
async def local_guard(request: Request, call_next):
    host = request.headers.get("host", "")
    name = host.rsplit(":", 1)[0] if not host.startswith("[") else host.split("]")[0] + "]"
    if not _is_allowed_host(name):
        return JSONResponse({"detail": "host não permitido"}, status_code=403)
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        origin = request.headers.get("origin")
        origin_host = _host_only(origin.split("://", 1)[-1]) if origin else name
        if origin and origin_host not in {"localhost", "127.0.0.1", "[::1]", "::1", "testserver", name}:
            return JSONResponse({"detail": "origem não permitida"}, status_code=403)
        if "application/json" not in request.headers.get("content-type", ""):
            return JSONResponse({"detail": "use application/json"}, status_code=415)
    return await call_next(request)


class ChatIn(BaseModel):
    message: str = Field(max_length=4000)


class GraphUploadIn(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    content_b64: str = Field(min_length=4, max_length=graphgen.MAX_BYTES * 4 // 3 + 16)
    subject: str = Field(default="", max_length=200)


class FeedbackIn(BaseModel):
    reply_id: int
    vote: int = Field(ge=-1, le=1)


class ConfirmIn(BaseModel):
    token: str
    accept: bool = True


class TerminalIn(BaseModel):
    command: str = Field(min_length=1, max_length=2000)
    cwd: str = Field(default="", max_length=2000)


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


STATIC_DIR = config.BASE_DIR / "static"


@app.get("/")
def index():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    logo = STATIC_DIR / "logo.png"
    return FileResponse(logo) if logo.exists() else Response(status_code=204)


@app.websocket("/api/terminal/ws")
async def terminal_websocket(websocket: WebSocket):
    """Terminal local com saída incremental, entrada interativa e interrupção."""
    host = websocket.headers.get("host", "")
    hostname = host.rsplit(":", 1)[0] if not host.startswith("[") else host.split("]")[0] + "]"
    origin = websocket.headers.get("origin", "")
    origin_host = _host_only(origin.split("://", 1)[-1]) if origin else hostname
    if not _is_allowed_host(hostname) or origin_host not in {"localhost", "127.0.0.1", "[::1]", "::1", hostname}:
        await websocket.close(code=1008)
        return

    await websocket.accept()
    cwd = config.BASE_DIR.resolve()
    await websocket.send_json({"type": "ready", "cwd": str(cwd), "shell": "cmd.exe" if os.name == "nt" else os.environ.get("SHELL", "/bin/sh")})

    try:
        while True:
            message = await websocket.receive_json()
            kind = message.get("type")
            if kind == "close":
                await websocket.close()
                return
            if kind == "command":
                command = str(message.get("command", "")).strip()
                if not command:
                    continue
                if len(command) > 8000:
                    await websocket.send_json({"type": "error", "text": "Comando muito longo (limite: 8000 caracteres)."})
                    continue

                # Comandos que precisam alterar o estado da sessão são tratados no servidor.
                if command.lower() in {"cls", "clear"}:
                    await websocket.send_json({"type": "clear"})
                    await websocket.send_json({"type": "exit", "returncode": 0, "cwd": str(cwd)})
                    continue
                if command.lower() in {"pwd"}:
                    await websocket.send_json({"type": "output", "text": str(cwd) + "\n"})
                    await websocket.send_json({"type": "exit", "returncode": 0, "cwd": str(cwd)})
                    continue
                if command.lower().startswith("cd") and (len(command) == 2 or command[2].isspace()):
                    raw = command[2:].strip()
                    if raw.lower().startswith("/d "):
                        raw = raw[3:].strip()
                    if not raw:
                        await websocket.send_json({"type": "output", "text": str(cwd) + "\n"})
                        await websocket.send_json({"type": "exit", "returncode": 0, "cwd": str(cwd)})
                        continue
                    raw = raw.strip().strip('"')
                    target = Path(raw).expanduser()
                    if not target.is_absolute():
                        target = cwd / target
                    try:
                        target = target.resolve(strict=True)
                        if not target.is_dir():
                            raise NotADirectoryError
                        cwd = target
                        await websocket.send_json({"type": "output", "text": str(cwd) + "\n"})
                        await websocket.send_json({"type": "exit", "returncode": 0, "cwd": str(cwd)})
                    except (OSError, RuntimeError):
                        await websocket.send_json({"type": "output", "text": f"O sistema não encontrou o caminho: {raw}\n"})
                        await websocket.send_json({"type": "exit", "returncode": 1, "cwd": str(cwd)})
                    continue

                # Alias útil para quem alterna entre CMD e shells Unix no Windows.
                if os.name == "nt" and command.lower() == "ls":
                    command = "dir"
                creationflags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
                try:
                    shell_command = ("chcp 65001>nul & " + command) if os.name == "nt" else command
                    proc = subprocess.Popen(
                        shell_command, cwd=str(cwd), stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                        bufsize=0, shell=True, creationflags=creationflags,
                        start_new_session=(os.name != "nt"),
                    )
                except OSError as exc:
                    await websocket.send_json({"type": "error", "text": str(exc)})
                    await websocket.send_json({"type": "exit", "returncode": 1, "cwd": str(cwd)})
                    continue

                chunks: queue.Queue = queue.Queue()
                loop = asyncio.get_running_loop()

                def read_output():
                    decoder = codecs.getincrementaldecoder("utf-8")("replace")
                    try:
                        while True:
                            data = proc.stdout.read(4096)
                            if not data:
                                break
                            decoded = decoder.decode(data)
                            if decoded:
                                loop.call_soon_threadsafe(chunks.put_nowait, decoded)
                        tail = decoder.decode(b"", final=True)
                        if tail:
                            loop.call_soon_threadsafe(chunks.put_nowait, tail)
                    finally:
                        loop.call_soon_threadsafe(chunks.put_nowait, None)

                threading.Thread(target=read_output, daemon=True).start()
                wait_task = asyncio.create_task(asyncio.to_thread(proc.wait))
                output_task = asyncio.create_task(asyncio.to_thread(chunks.get))
                receive_task = asyncio.create_task(websocket.receive_json())
                reader_finished = False
                try:
                    while not (wait_task.done() and reader_finished):
                        pending = {receive_task}
                        if not reader_finished:
                            pending.add(output_task)
                        if not wait_task.done():
                            pending.add(wait_task)
                        done, _ = await asyncio.wait(
                            pending, return_when=asyncio.FIRST_COMPLETED,
                        )
                        if output_task in done:
                            chunk = output_task.result()
                            if chunk is not None:
                                await websocket.send_json({"type": "output", "text": chunk})
                                output_task = asyncio.create_task(asyncio.to_thread(chunks.get))
                            else:
                                reader_finished = True
                        if receive_task in done:
                            incoming = receive_task.result()
                            incoming_type = incoming.get("type")
                            if incoming_type == "stdin":
                                data = str(incoming.get("text", ""))
                                if proc.poll() is None and proc.stdin:
                                    try:
                                        proc.stdin.write(data.encode("utf-8", errors="replace"))
                                        proc.stdin.flush()
                                    except (BrokenPipeError, OSError):
                                        pass
                            elif incoming_type == "interrupt":
                                if proc.poll() is None:
                                    try:
                                        if os.name == "nt":
                                            proc.send_signal(signal.CTRL_BREAK_EVENT)
                                        else:
                                            os.killpg(proc.pid, signal.SIGINT)
                                    except (OSError, ValueError, ProcessLookupError):
                                        proc.terminate()
                            elif incoming_type == "close":
                                if proc.poll() is None:
                                    proc.terminate()
                                await websocket.close()
                                return
                            elif incoming_type == "command":
                                await websocket.send_json({"type": "error", "text": "Aguarde o comando atual terminar."})
                            receive_task = asyncio.create_task(websocket.receive_json())
                        if wait_task in done and reader_finished:
                            break
                finally:
                    for task in (output_task, receive_task):
                        if not task.done():
                            task.cancel()
                    if proc.poll() is None:
                        try:
                            if os.name == "nt":
                                proc.terminate()
                            else:
                                os.killpg(proc.pid, signal.SIGTERM)
                        except (OSError, ProcessLookupError):
                            proc.terminate()
                    if proc.stdin:
                        try:
                            proc.stdin.close()
                        except OSError:
                            pass
                await websocket.send_json({"type": "exit", "returncode": proc.returncode, "cwd": str(cwd)})
    except WebSocketDisconnect:
        return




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


@app.post("/api/graph/generate")
def graph_generate(body: GraphUploadIn):
    """Documento anexado (botão 📎): gera o grafo igual ao /generate-graph."""
    try:
        data = base64.b64decode(body.content_b64, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(400, "arquivo inválido")
    name = Path(body.name.replace("\\", "/")).name
    reply = engine.handle_graph_upload(name, data, body.subject.strip())
    history.record(f"📎 {name}", reply)
    return reply


@app.get("/api/graph/file/{name}")
def graph_file(name: str, download: bool = False):
    path = graphgen.file_path(name)
    if path is None:
        raise HTTPException(404, "grafo não encontrado")
    headers = {
        # o arquivo roda isolado: sem rede e sem acesso ao resto do Topy
        "Content-Security-Policy": "sandbox allow-scripts allow-downloads allow-popups allow-popups-to-escape-sandbox; "
        "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:",
        "X-Content-Type-Options": "nosniff",
    }
    return FileResponse(
        path, media_type="text/html; charset=utf-8", headers=headers,
        filename=name if download else None, content_disposition_type="attachment" if download else "inline",
    )


@app.get("/api/graph")
def graph():
    nodes = db.rows("SELECT norm, name, created_at FROM nodes ORDER BY name COLLATE NOCASE")
    edges = db.rows("SELECT id, subject, relation, object, weight, source, updated_at FROM edges ORDER BY id")
    return {"nodes": nodes, "edges": edges, "stats": {"nodes": len(nodes), "edges": len(edges)}}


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
