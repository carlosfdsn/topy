import json
from contextlib import asynccontextmanager
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import agents, brain, config, context, db, engine, paths, replies, routines


@asynccontextmanager
async def lifespan(app):
    engine.bootstrap()
    routines.start()
    yield
    routines.stop()


app = FastAPI(title="Topy", lifespan=lifespan)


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


class TrainIn(BaseModel):
    topic: str = Field(default="", max_length=200)


STATIC_DIR = config.BASE_DIR / "static"


@app.get("/")
def index():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    logo = STATIC_DIR / "logo.png"
    return FileResponse(logo) if logo.exists() else Response(status_code=204)


@app.post("/api/chat")
def chat(body: ChatIn):
    return engine.handle(body.message)


@app.post("/api/feedback")
def feedback(body: FeedbackIn):
    if body.vote == 0 or not replies.feedback(body.reply_id, body.vote):
        raise HTTPException(400, "feedback inválido")
    return {"ok": True}


@app.post("/api/confirm")
def confirm(body: ConfirmIn):
    return engine.handle_confirm(body.token, body.accept)


@app.post("/api/clipboard")
def clipboard_read(body: ClipboardIn):
    return engine.handle_clipboard(body.text)


@app.post("/api/train")
def train(body: TrainIn):
    result = agents.train(body.topic or None)
    return {"text": agents.render(result), "debate": result}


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
    return {"items": routines.pending_notifications()}


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
