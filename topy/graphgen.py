"""/generate-graph: lê um assunto, um texto ou um documento, pesquisa a fundo e monta um grafo.

Sem LLM: os conceitos saem de TF-IDF, as relações vêm de co-ocorrência FORTE nas frases (>= 2 ocorrências),
dos fatos extraídos pelo estudo e do grafo de conhecimento do Topy. O resultado é um arquivo Markdown (.md)
com [[wikilinks]], tabela de evidências e diagrama Mermaid em config.GRAPH_DIR.
"""

import html
import io
import json
import os
import re
import shutil
import zipfile
from collections import Counter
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
MIN_COOCCURRENCE = 2  # só liga por co-ocorrência se o par aparecer junto em >= 2 frases distintas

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
    for (a, b) in g.edges:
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

    # 2) conceitos: os do documento primeiro, depois os da pesquisa
    labels = []
    seen = {g.center}

    def take(items):
        for it in items:
            k = text.norm(it)
            if not k or k in seen or text.is_noise(it) or len(labels) >= MAX_CONCEPTS:
                continue
            words = set(k.split())
            held = [w for lb in labels + [topic] for w in text.norm(lb).split()]
            if len(words) == 1 and k in held:
                continue
            if len(words) > 1:
                labels[:] = [lb for lb in labels if not (len(lb.split()) == 1 and text.norm(lb) in words)]
            seen.add(k)
            labels.append(text.canon(it))

    if sents:
        take(text.top_keywords(sents, exclude=topic, k=MAX_CONCEPTS))
    take(main.get("concepts", []) if main.get("ok") else [])
    if len(labels) < 4:
        take(brain.concepts(topic, limit=MAX_CONCEPTS))
    for lb in labels:
        g.add_node(lb, "conceito")

    # 3) segundo nível: pesquisa cada conceito principal e traz termos relacionados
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
                g.add_edge(key, sk, "relaciona-se com", 1.5, evidence=f"Pesquisa de {lb}")

    # 4) relações de verdade: centro->conceito com evidência; co-ocorrência >= MIN_COOCCURRENCE; fatos; db.edges
    folded = [(s, text.fold(s)) for s in corpus]
    for key, n in list(g.nodes.items()):
        if key == g.center:
            continue
        flab = text.fold(n["label"])
        hits = [s for s, f in folded if _mentions(f, flab)]
        n["weight"] += len(hits)
        if hits and not n["desc"]:
            n["desc"] = text.clip(min(hits, key=lambda s: abs(len(s) - 140)), 260)
        if n["group"] == "conceito" and hits:
            g.add_edge(g.center, key, "relaciona-se com", 1.0 + len(hits), evidence=text.clip(hits[0], 180))

    # Só cria aresta de co-ocorrência se o par aparecer junto em >= MIN_COOCCURRENCE frases distintas
    concept_keys = [k for k, n in g.nodes.items() if k != g.center]
    cooc_counts = Counter()
    cooc_evidence = {}
    for s, f in folded:
        present = sorted({k for k in concept_keys if _mentions(f, text.fold(g.nodes[k]["label"]))})
        for a, b in combinations(present, 2):
            pair = (a, b) if a < b else (b, a)
            cooc_counts[pair] += 1
            cooc_evidence.setdefault(pair, text.clip(s, 220))
    for (a, b), count in cooc_counts.items():
        if count >= MIN_COOCCURRENCE:
            g.add_edge(a, b, "co-ocorre", float(count), cooc_evidence[(a, b)])

    for s, rel, obj in study.extract_facts(topic, sents + corpus[len(sents):]):
        obj = text.clip(obj, 58).rstrip("…. ")
        k = g.add_node(obj, "fato", desc=f"{s} {rel} {obj}.", weight=1.0)
        g.add_edge(g.center, k, rel, 2.0, evidence=f"{s} {rel} {obj}.")

    keys = list(g.nodes)
    if len(keys) > 1:
        marks = ",".join("?" * len(keys))
        for r in db.rows(
            f"SELECT subject, relation, object, weight FROM edges WHERE subject IN ({marks}) AND object IN ({marks})",
            tuple(keys) + tuple(keys),
        ):
            g.add_edge(r["subject"], r["object"], r["relation"], min(r["weight"], 3.0), evidence="Memória associativa do Topy")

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


# ---------------------------------------------------------------- renderização em Markdown (.md)


def _mermaid_id(label):
    safe = re.sub(r"\W+", "_", text.fold(label)).strip("_")
    if not safe:
        return "node"
    return f"n_{safe}" if safe[0].isdigit() else safe


def render_markdown(graph):
    """Gera o grafo em Markdown (.md) com [[wikilinks]], tabela de evidências e Mermaid."""
    by_id = {n["id"]: n for n in graph["nodes"]}
    lines = [
        f"# Grafo · {graph['title']}",
        "",
        f"- **Tipo:** {graph['kind']}",
        f"- **Gerado em:** {graph['generated_at'].replace('T', ' ')}",
        f"- **Conceitos:** {len(graph['nodes'])}",
        f"- **Ligações verificadas:** {len(graph['edges'])}",
    ]
    if graph.get("source_name"):
        lines.append(f"- **Documento:** {graph['source_name']}")

    lines.extend(["", "## Conceitos", ""])
    for n in graph["nodes"]:
        desc = f" — {n['desc']}" if n.get("desc") else ""
        lines.append(f"- [[{n['label']}]] (`{n['group']}`, peso {n['weight']}){desc}")

    lines.extend(["", "## Ligações com Evidência", ""])
    if graph["edges"]:
        lines.append("| Origem | Relação | Destino | Peso | Evidência |")
        lines.append("| --- | --- | --- | --- | --- |")
        for e in graph["edges"]:
            src = by_id.get(e["source"], {}).get("label", e["source"])
            dst = by_id.get(e["target"], {}).get("label", e["target"])
            ev = (e.get("evidence") or "—").replace("|", "\\|").replace("\n", " ")
            lines.append(f"| [[{src}]] | `{e['label']}` | [[{dst}]] | {e['weight']} | {ev} |")
    else:
        lines.append("*Nenhuma ligação atingiu o critério mínimo.*")

    lines.extend(["", "## Diagrama (Mermaid)", "", "```mermaid", "flowchart LR"])
    for e in graph["edges"]:
        src = by_id.get(e["source"], {}).get("label", e["source"])
        dst = by_id.get(e["target"], {}).get("label", e["target"])
        sid, tid = _mermaid_id(src), _mermaid_id(dst)
        slbl, tlbl = src.replace('"', "'"), dst.replace('"', "'")
        rlbl = e["label"].replace('"', "'")
        lines.append(f'    {sid}["{slbl}"] -->|"{rlbl}"| {tid}["{tlbl}"]')
    lines.append("```")

    if graph.get("sources"):
        lines.extend(["", "## Fontes", ""])
        for s in graph["sources"]:
            lines.append(f"- [{s.get('title') or s['label']}]({s['url']})")

    if graph.get("notes"):
        lines.extend(["", "## Observações", ""])
        for note in graph["notes"]:
            lines.append(f"- {note}")

    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- arquivos


def _slug(s):
    return re.sub(r"[^a-z0-9]+", "-", text.fold(s)).strip("-")[:40] or "grafo"


def _write(graph):
    folder = Path(config.GRAPH_DIR)
    folder.mkdir(parents=True, exist_ok=True)
    name = f"grafo-{_slug(graph['title'])}-{config.now():%Y%m%d-%H%M%S}.md"
    path = folder / name
    n = 2
    while path.exists():
        path = folder / f"grafo-{_slug(graph['title'])}-{config.now():%Y%m%d-%H%M%S}-{n}.md"
        n += 1
    path.write_text(render_markdown(graph), encoding="utf-8")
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
    """Caminho seguro de um grafo gerado (aceita grafo-*.md e legado grafo-*.html dentro de GRAPH_DIR)."""
    if not re.fullmatch(r"grafo-[a-z0-9-]+\.(md|html)", name or ""):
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
            cand.mkdir()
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