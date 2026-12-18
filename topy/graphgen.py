"""/generate-graph: lê um assunto, um texto ou um documento, pesquisa a fundo e monta um grafo.

Sem LLM: os conceitos saem de TF-IDF, as relações vêm de co-ocorrência nas frases, dos fatos
extraídos pelo estudo e do grafo de conhecimento do Topy. O resultado é um único arquivo HTML
interativo (canvas puro, sem dependências externas) que fica em config.GRAPH_DIR.
"""

import html
import io
import json
import os
import re
import shutil
import zipfile
from datetime import datetime
from itertools import combinations
from pathlib import Path
from xml.etree import ElementTree as ET

from . import brain, config, db, paths, study, text

MAX_BYTES = 8 * 1024 * 1024  # tamanho máximo do documento
MAX_CHARS = 200_000  # texto que entra na análise
MAX_SENTS = 500
MAX_NODES = 60
MAX_CONCEPTS = 12  # conceitos principais do assunto
MAX_STUDIED = 6  # conceitos pesquisados um a um (2º nível)
MAX_SOURCES = 12
MAX_PASTED_TOPIC = 90

TEXT_EXT = {
    ".txt", ".md", ".markdown", ".rst", ".csv", ".tsv", ".json", ".log", ".yaml", ".yml", ".ini",
    ".xml", ".py", ".js", ".ts", ".java", ".go", ".rs", ".c", ".cpp", ".h", ".sql", ".tex",
}
HTML_EXT = {".html", ".htm"}
SUPPORTED = sorted(TEXT_EXT | HTML_EXT | {".docx", ".odt", ".pdf"})

GROUP_ORDER = {"centro": 0, "fato": 1, "conceito": 2, "pesquisa": 3}
REL_PRIORITY = {"co-ocorre": 0, "relaciona-se com": 1}


class GraphError(Exception):
    pass


# ---------------------------------------------------------------- leitura de documentos


def _decode(data):
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1", errors="replace")


def _html_text(raw):
    raw = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", raw)
    raw = re.sub(r"(?i)<br\s*/?>|</(p|div|li|h[1-6]|tr)>", "\n", raw)
    raw = html.unescape(re.sub(r"<[^>]+>", " ", raw))
    return "\n".join(" ".join(line.split()) for line in raw.splitlines() if line.strip())


def _docx_text(data):
    w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            root = ET.fromstring(z.read("word/document.xml"))
    except (zipfile.BadZipFile, KeyError, ET.ParseError) as e:
        raise GraphError("não consegui abrir esse .docx (arquivo corrompido ou protegido).") from e
    lines = ["".join(t.text or "" for t in p.iter(w + "t")) for p in root.iter(w + "p")]
    return "\n".join(line for line in lines if line.strip())


def _odt_text(data):
    ns = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}"
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            root = ET.fromstring(z.read("content.xml"))
    except (zipfile.BadZipFile, KeyError, ET.ParseError) as e:
        raise GraphError("não consegui abrir esse .odt (arquivo corrompido ou protegido).") from e
    lines = ["".join(el.itertext()) for el in root.iter() if el.tag in (ns + "p", ns + "h")]
    return "\n".join(line for line in lines if line.strip())


def _pdf_text(data):
    try:
        from pypdf import PdfReader
    except ImportError as e:
        raise GraphError("para ler PDF preciso do pacote pypdf. Rode: uv add pypdf") from e
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise GraphError("esse PDF está protegido por senha.")
        pages = [(p.extract_text() or "") for p in reader.pages[:120]]
    except GraphError:
        raise
    except Exception as e:
        raise GraphError("não consegui ler esse PDF.") from e
    body = "\n".join(pages).strip()
    if not body:
        raise GraphError("esse PDF não tem texto selecionável (talvez seja uma imagem escaneada).")
    return body


def extract_text(name, data):
    """Texto puro de um arquivo (txt/md/csv/json/código, html, docx, odt, pdf)."""
    if len(data) > MAX_BYTES:
        raise GraphError(f"o arquivo passa de {MAX_BYTES // (1024 * 1024)} MB.")
    ext = Path(name or "").suffix.lower()
    if ext in HTML_EXT:
        body = _html_text(_decode(data))
    elif ext == ".docx":
        body = _docx_text(data)
    elif ext == ".odt":
        body = _odt_text(data)
    elif ext == ".pdf":
        body = _pdf_text(data)
    elif ext in TEXT_EXT or not ext:
        if b"\x00" in data[:2048]:
            raise GraphError("esse arquivo parece binário.")
        body = _decode(data)
    else:
        raise GraphError(f"não sei ler arquivos '{ext}'. Aceito: " + ", ".join(SUPPORTED) + ".")
    body = body.strip()
    if len(body) < 40:
        raise GraphError("o arquivo tem pouco texto pra montar um grafo.")
    return body[:MAX_CHARS]


def title_from(name, body):
    """Título do documento: 1ª linha curta (sem ponto final) ou o nome do arquivo."""
    for line in body.splitlines()[:8]:
        t = re.sub(r"^[#>\-\*\s]+", "", line).strip()
        if t and 3 <= len(t) <= 90 and not t.endswith((".", ":", ";", ",")) and len(t.split()) <= 12:
            return text.canon(t)
    stem = re.sub(r"[_\-]+", " ", Path(name or "documento").stem).strip()
    return text.canon(stem) or "documento"


# ---------------------------------------------------------------- construção do grafo


class _Graph:
    def __init__(self, topic):
        self.topic = topic
        self.center = text.norm(topic)
        self.nodes = {}
        self.edges = {}
        self.sources = {}
        self.notes = []
        self.add_node(topic, "centro")

    def add_node(self, label, group, desc="", weight=1.0):
        label = text.canon(label)
        key = text.norm(label)
        if not key or len(label) > 60:
            return None
        n = self.nodes.get(key)
        if n is None:
            self.nodes[key] = {"id": key, "label": label, "group": group, "weight": float(weight), "desc": desc}
            return key
        n["weight"] += weight
        if GROUP_ORDER[group] < GROUP_ORDER[n["group"]]:
            n["group"] = group
        if desc and not n["desc"]:
            n["desc"] = desc
        return key

    def add_edge(self, a, b, label, weight=1.0, evidence=""):
        if not a or not b or a == b:
            return
        pair = (a, b) if a < b else (b, a)
        e = self.edges.get(pair)
        if e is None:
            self.edges[pair] = {"source": a, "target": b, "label": label, "weight": float(weight), "evidence": evidence}
            return
        e["weight"] += weight
        if REL_PRIORITY.get(label, 2) > REL_PRIORITY.get(e["label"], 2):
            e["label"], e["source"], e["target"] = label, a, b
        if evidence and not e["evidence"]:
            e["evidence"] = evidence

    def add_sources(self, links):
        for s in links or []:
            url = (s or {}).get("url", "")
            if re.match(r"^https?://", url) and url not in self.sources and len(self.sources) < MAX_SOURCES:
                self.sources[url] = {"label": s.get("label") or url, "url": url, "title": s.get("title") or s.get("label") or url}


def _safe_study(topic, include_news):
    try:
        return study.study(topic, include_news=include_news)
    except Exception:  # rede fora do ar, fonte mudou de formato etc.
        return {"ok": False, "topic": topic, "error": "falha de rede"}


def _mentions(folded_sentence, folded_label):
    return re.search(r"(?<!\w)" + re.escape(folded_label) + r"(?!\w)", folded_sentence) is not None


def _prune(g):
    """Remove nós soltos e limita o tamanho final, sempre mantendo o centro."""
    degree = {k: 0 for k in g.nodes}
    for (a, b), e in g.edges.items():
        degree[a] += 1
        degree[b] += 1
    keep = {g.center}
    ranked = sorted(
        (k for k in g.nodes if k != g.center and degree[k] > 0),
        key=lambda k: (-(degree[k] * 2 + g.nodes[k]["weight"]), k),
    )
    keep.update(ranked[: MAX_NODES - 1])
    g.nodes = {k: v for k, v in g.nodes.items() if k in keep}
    g.edges = {p: e for p, e in g.edges.items() if p[0] in keep and p[1] in keep}
    linked = {g.center}
    for a, b in g.edges:
        linked.update((a, b))
    g.nodes = {k: v for k, v in g.nodes.items() if k in linked}
    g.edges = {p: e for p, e in g.edges.items() if p[0] in g.nodes and p[1] in g.nodes}


def build(topic, body="", kind="assunto", source_name=""):
    """Pesquisa e monta o grafo. `body` é o texto do documento/colagem (vazio para só assunto)."""
    topic = text.canon(topic)[:MAX_PASTED_TOPIC]
    if not topic:
        raise GraphError("preciso de um assunto, de um texto ou de um documento.")
    g = _Graph(topic)
    sents = text.sentences(body, min_len=20, max_len=500)[:MAX_SENTS] if body else []
    corpus = list(sents)

    # 1) pesquisa o assunto central (Wikipedia, DuckDuckGo, web e notícias)
    main = _safe_study(topic, include_news=True)
    failures = 0 if main.get("ok") else 1
    if main.get("ok"):
        g.add_sources(main.get("links"))
        if main.get("definition"):
            g.nodes[g.center]["desc"] = text.clip_sentences(main["definition"], 320)
        corpus += text.sentences(main.get("summary", ""), min_len=15)
        corpus += text.sentences(main.get("definition", ""), min_len=15)

    # 2) conceitos: os do documento primeiro (refletem o que a pessoa enviou), depois os da pesquisa
    labels = []
    seen = {g.center}

    def take(items):
        for it in items:
            k = text.norm(it)
            if not k or k in seen or text.is_noise(it) or len(labels) >= MAX_CONCEPTS:
                continue
            words = set(k.split())
            held = [w for lb in labels + [topic] for w in text.norm(lb).split()]
            if len(words) == 1 and k in held:  # "solares" já está em "painéis solares": não duplica
                continue
            if len(words) > 1:  # um termo composto substitui as palavras soltas que ele contém
                labels[:] = [lb for lb in labels if not (len(lb.split()) == 1 and text.norm(lb) in words)]
            seen.add(k)
            labels.append(text.canon(it))

    if sents:
        take(text.top_keywords(sents, exclude=topic, k=MAX_CONCEPTS))
    take(main.get("concepts", []) if main.get("ok") else [])
    if len(labels) < 4:  # offline ou assunto raro: usa o que o Topy já aprendeu
        take(brain.concepts(topic, limit=MAX_CONCEPTS))
    for lb in labels:
        g.add_node(lb, "conceito")

    # 3) segundo nível: pesquisa cada conceito principal e traz os termos relacionados
    for lb in labels[:MAX_STUDIED]:
        if failures >= 3:
            g.notes.append("Parei a pesquisa online cedo: as fontes não responderam (sem internet?).")
            break
        res = _safe_study(lb, include_news=False)
        if not res.get("ok"):
            failures += 1
            continue
        failures = 0
        key = text.norm(lb)
        if res.get("definition") and not g.nodes[key]["desc"]:
            g.nodes[key]["desc"] = text.clip_sentences(res["definition"], 320)
        g.add_sources(res.get("links", [])[:2])
        corpus += text.sentences(res.get("definition", ""), min_len=15)
        for sub in res.get("concepts", [])[:5]:
            sk = text.norm(sub)
            if sk and sk not in seen and not text.is_noise(sub):
                g.add_node(sub, "pesquisa", weight=0.5)
                g.add_edge(key, text.norm(sub), "relaciona-se com", 1.0)

    # 4) relações: centro -> conceito; co-ocorrência nas frases; fatos; conhecimento já guardado
    folded = [(s, text.fold(s)) for s in corpus]
    for key, n in list(g.nodes.items()):
        if key == g.center:
            continue
        flab = text.fold(n["label"])
        hits = [s for s, f in folded if _mentions(f, flab)]
        n["weight"] += len(hits)
        if hits and not n["desc"]:
            n["desc"] = text.clip(min(hits, key=lambda s: abs(len(s) - 140)), 260)
        if n["group"] == "conceito":
            g.add_edge(g.center, key, "relaciona-se com", 1.0 + len(hits))
    concept_keys = [k for k, n in g.nodes.items() if k != g.center]
    for s, f in folded:
        present = [k for k in concept_keys if _mentions(f, text.fold(g.nodes[k]["label"]))][:6]
        for a, b in combinations(present, 2):
            g.add_edge(a, b, "co-ocorre", 1.0, text.clip(s, 220))
    for s, rel, obj in study.extract_facts(topic, sents + corpus[len(sents):]):
        obj = text.clip(obj, 58).rstrip("…. ")
        k = g.add_node(obj, "fato", desc=f"{s} {rel} {obj}.", weight=1.0)
        g.add_edge(g.center, k, rel, 1.5)
    keys = list(g.nodes)
    if len(keys) > 1:
        marks = ",".join("?" * len(keys))
        for r in db.rows(
            f"SELECT subject, relation, object, weight FROM edges WHERE subject IN ({marks}) AND object IN ({marks})",
            tuple(keys) + tuple(keys),
        ):
            g.add_edge(r["subject"], r["object"], r["relation"], min(r["weight"], 3.0))

    _prune(g)
    if len(g.nodes) < 3:
        raise GraphError(
            "não achei material suficiente pra montar o grafo (as fontes não responderam e o texto era curto). "
            "Tente de novo com a internet ligada ou envie um documento maior."
        )
    return {
        "title": topic,
        "kind": kind,
        "source_name": source_name,
        "generated_at": config.now().isoformat(timespec="seconds"),
        "nodes": [dict(n, weight=round(n["weight"], 2)) for n in sorted(g.nodes.values(), key=lambda n: (GROUP_ORDER[n["group"]], -n["weight"]))],
        "edges": [dict(e, weight=round(e["weight"], 2)) for e in sorted(g.edges.values(), key=lambda e: -e["weight"])],
        "sources": list(g.sources.values()),
        "notes": g.notes,
    }


# ---------------------------------------------------------------- arquivos


def _slug(s):
    return re.sub(r"[^a-z0-9]+", "-", text.fold(s)).strip("-")[:40] or "grafo"


def _write(graph):
    folder = Path(config.GRAPH_DIR)
    folder.mkdir(parents=True, exist_ok=True)
    name = f"grafo-{_slug(graph['title'])}-{config.now():%Y%m%d-%H%M%S}.html"
    path = folder / name
    n = 2
    while path.exists():
        path = folder / f"grafo-{_slug(graph['title'])}-{config.now():%Y%m%d-%H%M%S}-{n}.html"
        n += 1
    path.write_text(render_html(graph), encoding="utf-8")
    return path


def _result(graph, path):
    top = [n["label"] for n in graph["nodes"] if n["group"] != "centro"][:6]
    return {
        "ok": True,
        "title": graph["title"],
        "kind": graph["kind"],
        "file": path.name,
        "path": str(path),
        "nodes": len(graph["nodes"]),
        "edges": len(graph["edges"]),
        "top": top,
        "sources": graph["sources"],
        "notes": graph["notes"],
    }


def from_subject(subject):
    graph = build(subject, kind="assunto")
    return _result(graph, _write(graph))


def from_text(raw, subject=""):
    body = (raw or "").strip()
    if len(body) < 40:
        raise GraphError("o texto é curto demais pra montar um grafo.")
    topic = subject or title_from("", body)
    if not subject and len(topic) > MAX_PASTED_TOPIC:
        topic = text.clip(topic, MAX_PASTED_TOPIC)
    graph = build(topic, body[:MAX_CHARS], kind="texto")
    return _result(graph, _write(graph))


def from_document(name, data, subject=""):
    body = extract_text(name, data)
    topic = subject or title_from(name, body)
    graph = build(topic, body, kind="documento", source_name=Path(name or "").name)
    return _result(graph, _write(graph))


def from_path(raw_path, subject=""):
    p = Path(os.path.expanduser(paths.clean(raw_path)))
    try:
        data = p.read_bytes()
    except OSError as e:
        raise GraphError(f"não consegui ler '{p}'.") from e
    return from_document(p.name, data, subject)


def looks_like_file(raw):
    """True se a mensagem é (só) o caminho de um arquivo existente."""
    t = paths.clean(raw or "")
    if not t or "\n" in t or len(t) > 400:
        return False
    try:
        return Path(os.path.expanduser(t)).is_file()
    except OSError:
        return False


def looks_like_path(raw):
    t = paths.clean(raw or "")
    return bool(t) and "\n" not in t and (
        t.startswith(("~", "/", "./", "../", ".\\", "..\\")) or re.match(r"^[A-Za-z]:[\\/]", t) is not None
    )


def file_path(name):
    """Caminho seguro de um grafo gerado (só aceita nomes grafo-*.html dentro de GRAPH_DIR)."""
    if not re.fullmatch(r"grafo-[a-z0-9-]+\.html", name or ""):
        return None
    p = Path(config.GRAPH_DIR) / name
    return p if p.is_file() else None


# ---------------------------------------------------------------- salvar numa pasta

_KNOWN = {
    "downloads": ["Downloads"], "download": ["Downloads"],
    "documentos": ["Documents", "Documentos"], "documents": ["Documents", "Documentos"],
    "desktop": ["Desktop", "Área de Trabalho"], "area de trabalho": ["Desktop", "Área de Trabalho"],
    "imagens": ["Pictures", "Imagens"], "home": [""], "pasta pessoal": [""],
}
_LEAD = re.compile(
    r"^(?:(?:pode\s+)?(?:salvar?|salve|guardar?|guarde|colocar?|coloque|mandar?|manda)\s+)?"
    r"(?:(?:em|na|no|para|pra|dentro\s+d[aeo])\s+)?(?:(?:a|o)\s+)?(?:pasta\s+)?",
    re.I,
)


def clean_folder_input(raw):
    t = (raw or "").strip()
    t = _LEAD.sub("", t, count=1).strip() if not looks_like_path(t) else t
    return paths.clean(t).rstrip(".")


def looks_like_folder_answer(raw):
    t = (raw or "").strip()
    if not t or "\n" in t or len(t) > 300:
        return False
    if looks_like_path(t) or re.search(r"[\\/]", t):
        return True
    if re.match(r"^(?:pode\s+)?(?:salv|guard|colo|mand)\w*\s|^(?:em|na|no|para|pra)\s+\S|^pasta\s+\S", t, re.I):
        return True
    key = text.norm(clean_folder_input(t))
    return key in _KNOWN or paths.resolve(clean_folder_input(t)) is not None


def resolve_folder(raw):
    """Devolve (pasta, criada). Aceita alias de projeto, atalhos (Downloads…), ~ e variáveis de ambiente."""
    token = clean_folder_input(raw)
    if not token:
        return None, False
    p = paths.resolve(token)
    if p is None:
        key = text.norm(token)
        for sub in _KNOWN.get(key, []):
            cand = Path.home() / sub
            if cand.is_dir():
                p = cand
                break
    if p is None:
        cand = Path(os.path.expandvars(os.path.expanduser(token)))
        if cand.exists():
            p = cand.resolve()
        elif looks_like_path(token) and cand.parent.is_dir():
            cand.mkdir()  # uma pasta nova dentro de uma pasta que existe
            return cand.resolve(), True
    if p is None:
        return None, False
    if not p.is_dir():
        raise GraphError(f"'{p}' é um arquivo, não uma pasta.")
    return p, False


def save_copy(filename, folder):
    src = file_path(filename)
    if src is None:
        raise GraphError("o arquivo do grafo não existe mais. Gere de novo com /generate-graph.")
    dest = Path(folder) / src.name
    n = 2
    while dest.exists():
        dest = Path(folder) / f"{src.stem}-{n}{src.suffix}"
        n += 1
    try:
        shutil.copy2(src, dest)
    except OSError as e:
        raise GraphError(f"não consegui gravar em '{folder}' ({e.__class__.__name__}).") from e
    return dest


# ---------------------------------------------------------------- HTML do grafo


def _json_for_html(obj):
    s = json.dumps(obj, ensure_ascii=False)
    return s.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


def render_html(graph):
    values = {"TITLE": html.escape(graph["title"], quote=True), "DATA": _json_for_html(graph)}
    return re.sub(r"__(TITLE|DATA)__", lambda m: values[m.group(1)], _TEMPLATE)


_TEMPLATE = r"""<!doctype html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Grafo · __TITLE__</title>
<style>
:root{--bg:#f5f6fa;--panel:#ffffff;--ink:#14161a;--mute:#6b7280;--line:rgba(0,0,0,.1);--acc:#7B84D6;--acc-ink:#4F5ABB;--edge:rgba(90,98,140,.38)}
@media(prefers-color-scheme:dark){:root{--bg:#0b0c0f;--panel:#16181d;--ink:#f2f3f5;--mute:#8b92a0;--line:rgba(255,255,255,.1);--acc-ink:#9AA2E8;--edge:rgba(154,162,232,.34)}}
*{box-sizing:border-box}
html,body{height:100%;margin:0;background:var(--bg);color:var(--ink);font:14px/1.45 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
#app{display:grid;grid-template-columns:1fr 340px;grid-template-rows:auto 1fr;height:100%}
header{grid-column:1/3;display:flex;gap:10px;align-items:center;flex-wrap:wrap;padding:10px 14px;border-bottom:1px solid var(--line);background:var(--panel)}
header h1{font-size:16px;margin:0 8px 0 0;font-weight:650}
header small{color:var(--mute)}
header .sp{flex:1}
input[type=search]{min-width:170px;padding:7px 12px;border-radius:10px;border:1px solid var(--line);background:var(--bg);color:var(--ink);font:inherit}
button{font:inherit;color:var(--ink);background:var(--bg);border:1px solid var(--line);border-radius:10px;padding:6px 11px;cursor:pointer}
button:hover{border-color:var(--acc)}
#stage{position:relative;overflow:hidden;min-height:300px}
canvas{display:block;width:100%;height:100%;touch-action:none;cursor:grab}
#hint{position:absolute;left:12px;bottom:10px;color:var(--mute);font-size:12px;pointer-events:none}
#legend{position:absolute;left:12px;top:10px;display:flex;gap:12px;flex-wrap:wrap;font-size:12px;color:var(--mute);pointer-events:none}
#legend i{display:inline-block;width:10px;height:10px;border-radius:50%;margin-right:5px;vertical-align:-1px}
aside{overflow:auto;border-left:1px solid var(--line);background:var(--panel);padding:14px}
aside h2{font-size:12px;letter-spacing:.06em;text-transform:uppercase;color:var(--mute);margin:18px 0 8px}
aside h2:first-child{margin-top:0}
#sel h3{margin:0 0 4px;font-size:17px}
.tag{display:inline-block;font-size:11px;padding:2px 8px;border-radius:99px;background:rgba(123,132,214,.16);color:var(--acc-ink)}
.chiplist{display:flex;flex-wrap:wrap;gap:6px}
.chiplist button{padding:3px 9px;font-size:12px;border-radius:99px}
ul{list-style:none;margin:0;padding:0}
li{margin:0 0 6px}
li small{color:var(--mute);display:block}
a{color:var(--acc-ink);word-break:break-word}
@media(max-width:820px){#app{grid-template-columns:1fr;grid-template-rows:auto 56vh 1fr}header{grid-column:1}aside{border-left:0;border-top:1px solid var(--line)}}
</style>
</head>
<body>
<div id="app">
<header>
  <h1 id="ttl"></h1><small id="meta"></small><span class="sp"></span>
  <input type="search" id="q" placeholder="Buscar conceito…" aria-label="Buscar conceito">
  <button id="zin" title="Aproximar" aria-label="Aproximar">＋</button>
  <button id="zout" title="Afastar" aria-label="Afastar">－</button>
  <button id="fit">Ajustar</button>
  <button id="shake">Reorganizar</button>
  <button id="png">PNG</button>
  <button id="json">JSON</button>
</header>
<div id="stage">
  <canvas id="cv" role="img" aria-label="Grafo interativo de conceitos"></canvas>
  <div id="legend"></div>
  <div id="hint">Arraste os nós · role para zoom · clique para ver as conexões</div>
</div>
<aside>
  <div id="sel"></div>
  <h2>Conceitos</h2><div id="all" class="chiplist"></div>
  <h2>Fontes</h2><ul id="src"></ul>
  <h2 id="nh" hidden>Observações</h2><ul id="notes"></ul>
</aside>
</div>
<script id="gdata" type="application/json">__DATA__</script>
<script>
(function(){
"use strict";
var G = JSON.parse(document.getElementById("gdata").textContent);
var COLORS = {centro:"#7B84D6", conceito:"#9AA2E8", pesquisa:"#34C79A", fato:"#F2A65A"};
var LABELS = {centro:"Assunto", conceito:"Conceito", pesquisa:"Da pesquisa", fato:"Fato"};
var cv = document.getElementById("cv"), ctx = cv.getContext("2d");
var W = 0, H = 0, DPR = 1;
var view = {x:0, y:0, k:1}, alpha = 1, running = false;
var sel = null, hover = null, drag = null, pan = null, query = "", moved = false;

var nodes = G.nodes.map(function(n, i){
  var a = i * 2.399963, d = n.group === "centro" ? 0 : 70 + i * 9;
  return Object.assign({}, n, {x:Math.cos(a)*d, y:Math.sin(a)*d, vx:0, vy:0, adj:[], links:[],
    r: n.group === "centro" ? 20 : 6 + Math.min(12, Math.sqrt(n.weight || 1) * 3.2)});
});
var byId = {}; nodes.forEach(function(n){ byId[n.id] = n; });
var links = [];
G.edges.forEach(function(e){
  var a = byId[e.source], b = byId[e.target];
  if (!a || !b) return;
  var l = {a:a, b:b, label:e.label, w:e.weight || 1, evidence:e.evidence || ""};
  links.push(l); a.adj.push(b); b.adj.push(a); a.links.push(l); b.links.push(l);
});

function css(v){ return getComputedStyle(document.documentElement).getPropertyValue(v).trim(); }
function resize(){
  var r = cv.parentElement.getBoundingClientRect();
  DPR = window.devicePixelRatio || 1; W = r.width; H = r.height;
  cv.width = Math.max(1, W * DPR); cv.height = Math.max(1, H * DPR);
  ctx.setTransform(DPR, 0, 0, DPR, 0, 0);
  draw();
}
function toWorld(px, py){ return {x:(px - view.x) / view.k, y:(py - view.y) / view.k}; }
function pointer(e){ var r = cv.getBoundingClientRect(); return {x:e.clientX - r.left, y:e.clientY - r.top}; }
function hit(px, py){
  var p = toWorld(px, py);
  for (var i = nodes.length - 1; i >= 0; i--){
    var n = nodes[i], dx = p.x - n.x, dy = p.y - n.y, rr = n.r + 4 / view.k;
    if (dx*dx + dy*dy <= rr*rr) return n;
  }
  return null;
}

function tick(){
  var i, j, a, b, dx, dy, d2, d, f;
  for (i = 0; i < nodes.length; i++){
    a = nodes[i];
    for (j = i + 1; j < nodes.length; j++){
      b = nodes[j]; dx = b.x - a.x; dy = b.y - a.y; d2 = dx*dx + dy*dy;
      if (d2 < 36){ dx = Math.random() - .5; dy = Math.random() - .5; d2 = 36; }
      f = 3200 / d2 * alpha; d = Math.sqrt(d2);
      dx = dx / d * f; dy = dy / d * f;
      a.vx -= dx; a.vy -= dy; b.vx += dx; b.vy += dy;
    }
  }
  links.forEach(function(l){
    var dx = l.b.x - l.a.x, dy = l.b.y - l.a.y, d = Math.sqrt(dx*dx + dy*dy) || 1;
    var rest = 95 + l.a.r + l.b.r, f = (d - rest) * 0.035 * alpha;
    dx = dx / d * f; dy = dy / d * f;
    l.a.vx += dx; l.a.vy += dy; l.b.vx -= dx; l.b.vy -= dy;
  });
  nodes.forEach(function(n){
    n.vx -= n.x * 0.012 * alpha; n.vy -= n.y * 0.012 * alpha;
    if (n.group === "centro"){ n.vx -= n.x * 0.06 * alpha; n.vy -= n.y * 0.06 * alpha; }
    if (n === drag){ n.vx = 0; n.vy = 0; return; }
    n.vx *= 0.82; n.vy *= 0.82; n.x += n.vx; n.y += n.vy;
  });
  alpha *= 0.985;
}
function loop(){
  if (alpha > 0.012 || drag){ tick(); draw(); requestAnimationFrame(loop); }
  else { running = false; draw(); }
}
function kick(a){ alpha = Math.max(alpha, a); if (!running){ running = true; requestAnimationFrame(loop); } }

function matches(n){ return query && n.label.toLowerCase().indexOf(query) >= 0; }
function related(n){ return sel && (n === sel || sel.adj.indexOf(n) >= 0); }

function draw(){
  ctx.setTransform(DPR, 0, 0, DPR, 0, 0);
  ctx.fillStyle = css("--bg"); ctx.fillRect(0, 0, W, H);
  ctx.save(); ctx.translate(view.x, view.y); ctx.scale(view.k, view.k);
  var ink = css("--ink"), edge = css("--edge"), acc = css("--acc");
  links.forEach(function(l){
    var on = sel && (l.a === sel || l.b === sel);
    ctx.globalAlpha = sel && !on ? 0.12 : 1;
    ctx.strokeStyle = on ? acc : edge;
    ctx.lineWidth = (on ? 1.6 : 0.8 + Math.min(2.4, Math.log(l.w + 1))) / Math.sqrt(view.k);
    ctx.beginPath(); ctx.moveTo(l.a.x, l.a.y); ctx.lineTo(l.b.x, l.b.y); ctx.stroke();
    if (on || view.k > 1.7){
      ctx.globalAlpha = sel && !on ? 0.12 : 0.85; ctx.fillStyle = css("--mute");
      ctx.font = (10 / Math.sqrt(view.k)) + "px system-ui,sans-serif"; ctx.textAlign = "center";
      ctx.fillText(l.label, (l.a.x + l.b.x) / 2, (l.a.y + l.b.y) / 2 - 3);
    }
  });
  nodes.forEach(function(n){
    var dim = sel ? !related(n) : false, hl = matches(n);
    ctx.globalAlpha = dim ? 0.18 : 1;
    ctx.beginPath(); ctx.arc(n.x, n.y, n.r, 0, 6.2832);
    ctx.fillStyle = COLORS[n.group] || COLORS.conceito; ctx.fill();
    if (n === sel || n === hover || hl){ ctx.lineWidth = 3 / view.k; ctx.strokeStyle = hl ? "#F2A65A" : ink; ctx.stroke(); }
    var show = n.group === "centro" || n.weight >= 3 || view.k > 1.15 || n === sel || n === hover || hl || (sel && related(n));
    if (show){
      ctx.fillStyle = ink; ctx.textAlign = "center";
      ctx.font = (n.group === "centro" ? "600 14px" : "12px") + " system-ui,sans-serif";
      ctx.save(); ctx.translate(n.x, n.y + n.r + 13 / Math.sqrt(view.k)); ctx.scale(1 / Math.sqrt(view.k), 1 / Math.sqrt(view.k));
      ctx.fillText(n.label, 0, 0); ctx.restore();
    }
  });
  ctx.restore(); ctx.globalAlpha = 1;
}

function fit(){
  if (!nodes.length) return;
  var x0 = 1e9, y0 = 1e9, x1 = -1e9, y1 = -1e9;
  nodes.forEach(function(n){ x0 = Math.min(x0, n.x - n.r); y0 = Math.min(y0, n.y - n.r); x1 = Math.max(x1, n.x + n.r); y1 = Math.max(y1, n.y + n.r + 18); });
  var k = Math.min(W / (x1 - x0 + 110), H / (y1 - y0 + 110), 2);
  view.k = Math.max(0.2, k); view.x = W / 2 - (x0 + x1) / 2 * view.k; view.y = H / 2 - (y0 + y1) / 2 * view.k;
  draw();
}
function zoomAt(px, py, factor){
  var k = Math.min(4, Math.max(0.2, view.k * factor)), p = toWorld(px, py);
  view.k = k; view.x = px - p.x * k; view.y = py - p.y * k; draw();
}
function centerOn(n){ view.x = W / 2 - n.x * view.k; view.y = H / 2 - n.y * view.k; draw(); }

function el(tag, cls, txt){ var e = document.createElement(tag); if (cls) e.className = cls; if (txt != null) e.textContent = txt; return e; }
function select(n, center){
  sel = n; renderSel(); if (n && center) centerOn(n); else draw();
}
function renderSel(){
  var box = document.getElementById("sel"); box.replaceChildren();
  if (!sel){
    box.append(el("h2", "", "Visão geral"));
    var p = el("p", "", nodes.length + " conceitos e " + links.length + " relações");
    if (G.kind === "documento" && G.source_name) p.textContent += " · do documento " + G.source_name;
    box.append(p, el("p", "", "Clique em um conceito para ver o que ele é e com o que se conecta."));
    return;
  }
  box.append(el("h2", "", "Selecionado"), el("h3", "", sel.label), el("span", "tag", LABELS[sel.group] || sel.group));
  if (sel.desc) box.append(el("p", "", sel.desc));
  box.append(el("h2", "", "Conexões (" + sel.links.length + ")"));
  var ul = el("ul");
  sel.links.slice().sort(function(a, b){ return b.w - a.w; }).forEach(function(l){
    var other = l.a === sel ? l.b : l.a, li = el("li"), b = el("button", "", other.label);
    b.onclick = function(){ select(other, true); };
    li.append(b, el("small", "", l.label + (l.evidence ? " — " + l.evidence : "")));
    ul.append(li);
  });
  box.append(ul);
}

cv.addEventListener("pointerdown", function(e){
  var p = pointer(e), n = hit(p.x, p.y); moved = false;
  cv.setPointerCapture(e.pointerId);
  if (n){ drag = n; cv.style.cursor = "grabbing"; kick(0.3); }
  else { pan = {x:p.x, y:p.y, vx:view.x, vy:view.y}; cv.style.cursor = "grabbing"; }
});
cv.addEventListener("pointermove", function(e){
  var p = pointer(e);
  if (drag){ var w = toWorld(p.x, p.y); drag.x = w.x; drag.y = w.y; moved = true; kick(0.2); return; }
  if (pan){ view.x = pan.vx + p.x - pan.x; view.y = pan.vy + p.y - pan.y; moved = moved || Math.abs(p.x - pan.x) + Math.abs(p.y - pan.y) > 3; draw(); return; }
  var n = hit(p.x, p.y);
  if (n !== hover){ hover = n; cv.style.cursor = n ? "pointer" : "grab"; draw(); }
});
function release(e){
  var p = pointer(e);
  if (!moved){ var n = hit(p.x, p.y); select(n || null, false); }
  drag = null; pan = null; cv.style.cursor = hover ? "pointer" : "grab";
}
cv.addEventListener("pointerup", release);
cv.addEventListener("pointercancel", function(){ drag = null; pan = null; });
cv.addEventListener("wheel", function(e){ e.preventDefault(); var p = pointer(e); zoomAt(p.x, p.y, Math.exp(-e.deltaY * 0.0015)); }, {passive:false});

document.getElementById("zin").onclick = function(){ zoomAt(W / 2, H / 2, 1.3); };
document.getElementById("zout").onclick = function(){ zoomAt(W / 2, H / 2, 1 / 1.3); };
document.getElementById("fit").onclick = fit;
document.getElementById("shake").onclick = function(){ nodes.forEach(function(n){ if (n.group !== "centro"){ n.x += (Math.random() - .5) * 80; n.y += (Math.random() - .5) * 80; } }); alpha = 1; kick(1); setTimeout(fit, 1400); };
function download(name, blob){ var a = document.createElement("a"); a.href = URL.createObjectURL(blob); a.download = name; document.body.append(a); a.click(); a.remove(); setTimeout(function(){ URL.revokeObjectURL(a.href); }, 2000); }
var base = (G.title || "grafo").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") || "grafo";
document.getElementById("png").onclick = function(){ draw(); cv.toBlob(function(b){ if (b) download(base + ".png", b); }); };
document.getElementById("json").onclick = function(){ download(base + ".json", new Blob([JSON.stringify(G, null, 2)], {type:"application/json"})); };
document.getElementById("q").addEventListener("input", function(e){
  query = e.target.value.trim().toLowerCase(); draw();
});
document.getElementById("q").addEventListener("keydown", function(e){
  if (e.key !== "Enter" || !query) return;
  var n = nodes.filter(matches)[0]; if (n) select(n, true);
});
addEventListener("resize", resize);

document.getElementById("ttl").textContent = G.title;
document.getElementById("meta").textContent = nodes.length + " conceitos · " + links.length + " relações · " + (G.generated_at || "").replace("T", " ").slice(0, 16);
var lg = document.getElementById("legend");
Object.keys(LABELS).forEach(function(k){
  if (!nodes.some(function(n){ return n.group === k; })) return;
  var s = el("span"), i = el("i"); i.style.background = COLORS[k]; s.append(i, document.createTextNode(LABELS[k])); lg.append(s);
});
var all = document.getElementById("all");
nodes.slice().sort(function(a, b){ return b.weight - a.weight; }).forEach(function(n){
  var b = el("button", "", n.label); b.onclick = function(){ select(n, true); }; all.append(b);
});
var src = document.getElementById("src");
(G.sources || []).forEach(function(s){
  if (!/^https?:\/\//i.test(s.url)) return;
  var li = el("li"), a = el("a", "", s.title || s.label); a.href = s.url; a.target = "_blank"; a.rel = "noopener noreferrer";
  li.append(a, el("small", "", s.label)); src.append(li);
});
if (!src.childElementCount) src.append(el("li", "", G.kind === "documento" ? "Montado a partir do documento enviado." : "Sem fontes online nesta geração."));
if ((G.notes || []).length){ document.getElementById("nh").hidden = false; G.notes.forEach(function(t){ document.getElementById("notes").append(el("li", "", t)); }); }

renderSel(); resize(); kick(1);
setTimeout(fit, 900); setTimeout(fit, 2200);
})();
</script>
</body>
</html>
"""
