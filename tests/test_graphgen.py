import base64
import io
import json
import re
import zipfile

import pytest
from fastapi.testclient import TestClient

from topy import config, engine, graphgen, history, pending
from topy.main import app

DOC = (
    "Energia solar\n\n"
    "A energia solar fotovoltaica converte a luz do sol em eletricidade usando painéis solares. "
    "Os painéis solares são feitos de células de silício que geram corrente elétrica. "
    "O inversor transforma a corrente contínua dos painéis solares em corrente alternada para a rede elétrica. "
    "A bateria armazena a eletricidade gerada pelos painéis durante o dia para uso à noite. "
    "O silício é um semicondutor abundante usado nas células fotovoltaicas e nos painéis solares."
)


def fake_study(topic, include_news):
    return {
        "ok": True,
        "topic": topic,
        "definition": f"{topic} é um assunto estudado.",
        "summary": f"{topic} aparece junto de painéis solares e silício em vários textos.",
        "concepts": ["painéis solares", "silício", "inversor", "bateria"] if topic.lower() == "energia solar" else ["rede elétrica", "semicondutor"],
        "links": [{"label": "pt.wikipedia.org", "url": f"https://pt.wikipedia.org/wiki/{topic.replace(' ', '_')}", "title": topic}],
    }


@pytest.fixture
def gg(env, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "GRAPH_DIR", tmp_path / "graphs")
    monkeypatch.setattr(graphgen, "_safe_study", fake_study)
    return tmp_path


def embedded(path):
    """Lê os nós, arestas e fontes de um grafo .md (ou legado .html)."""
    raw = path.read_text(encoding="utf-8")
    if '<script id="gdata"' in raw:
        return json.loads(re.search(r'<script id="gdata" type="application/json">(.*?)</script>', raw, re.S).group(1))

    nodes, edges, sources = [], [], []
    for line in raw.splitlines():
        m_node = re.match(r"^- \[\[(.+?)\]\] \(`([^`]+)`, peso ([\d.]+)\)(?: — (.*))?$", line)
        if m_node:
            label = m_node.group(1)
            nodes.append({
                "id": label.lower(),
                "label": label,
                "group": m_node.group(2),
                "weight": float(m_node.group(3)),
                "desc": m_node.group(4) or "",
            })
            continue
        m_edge = re.match(r"^\| \[\[(.+?)\]\] \| `([^`]+)` \| \[\[(.+?)\]\] \| ([\d.]+) \| (.*) \|$", line)
        if m_edge:
            edges.append({
                "source": m_edge.group(1).lower(),
                "label": m_edge.group(2),
                "target": m_edge.group(3).lower(),
                "weight": float(m_edge.group(4)),
                "evidence": m_edge.group(5),
            })
            continue
        m_src = re.match(r"^- \[(.+?)\]\((https?://[^)]+)\)$", line)
        if m_src:
            sources.append({"title": m_src.group(1), "url": m_src.group(2)})
    return {"nodes": nodes, "edges": edges, "sources": sources}


def docx_bytes(paragraphs):
    ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    body = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs)
    xml = f'<?xml version="1.0"?><w:document xmlns:w="{ns}"><w:body>{body}</w:body></w:document>'
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", xml)
    return buf.getvalue()


# ---------- geração ----------


def test_subject_graph_has_center_concepts_sources_and_file(gg):
    res = graphgen.from_subject("energia solar")
    assert res["ok"] and res["kind"] == "assunto" and res["nodes"] >= 5 and res["edges"] >= 4
    data = embedded(graphgen.file_path(res["file"]))
    center = [n for n in data["nodes"] if n["group"] == "centro"]
    assert len(center) == 1 and center[0]["label"] == "energia solar"
    ids = {n["id"] for n in data["nodes"]}
    assert all(e["source"] in ids and e["target"] in ids for e in data["edges"])
    assert data["sources"] and data["sources"][0]["url"].startswith("https://")


def test_document_graph_uses_the_document_concepts(gg):
    res = graphgen.from_document("energia.txt", DOC.encode("utf-8"))
    assert res["kind"] == "documento" and res["title"] == "Energia solar"
    labels = {n["label"].lower() for n in embedded(graphgen.file_path(res["file"]))["nodes"]}
    assert labels & {"painéis solares", "silício", "inversor", "bateria", "painéis"}


def test_cooccurrence_edges_come_with_evidence(gg):
    res = graphgen.from_document("energia.txt", DOC.encode("utf-8"))
    edges = embedded(graphgen.file_path(res["file"]))["edges"]
    assert any(e["label"] == "co-ocorre" and e["evidence"] for e in edges)


def test_docx_and_html_documents(gg):
    res = graphgen.from_document("relatorio.docx", docx_bytes(DOC.split("\n\n")[0:1] + DOC.split("\n\n")[1].split(". ")))
    assert res["ok"]
    page = ("<html><head><style>x{}</style><script>alert(1)</script></head><body><h1>Energia solar</h1><p>" + DOC.split("\n\n")[1] + "</p></body></html>").encode()
    text_out = graphgen.extract_text("p.html", page)
    assert "alert" not in text_out and "painéis solares" in text_out


def test_text_pasted_and_offline_fallbacks(gg, monkeypatch):
    monkeypatch.setattr(graphgen, "_safe_study", lambda t, include_news: {"ok": False, "topic": t, "error": "falha de rede"})
    with pytest.raises(graphgen.GraphError):
        graphgen.from_subject("assunto sem fonte nenhuma")
    res = graphgen.from_text(DOC)  # offline, mas o texto basta
    assert res["ok"] and res["kind"] == "texto" and res["sources"] == []


@pytest.mark.parametrize(
    "name,data",
    [("x.exe", b"MZ" + b"a" * 100), ("x.txt", b"curto"), ("x.pdf", b"nao e pdf de verdade" * 10), ("x.docx", b"nao e zip")],
)
def test_bad_documents_raise_friendly_errors(gg, name, data):
    with pytest.raises(graphgen.GraphError):
        graphgen.extract_text(name, data)


def test_markdown_is_valid_and_structured(gg):
    graph = {
        "title": "Energia solar",
        "kind": "assunto",
        "nodes": [{"id": "energia solar", "label": "Energia solar", "group": "centro", "weight": 2.0, "desc": "Tema central"}],
        "edges": [],
        "sources": [],
        "notes": [],
        "generated_at": "2026-01-01T00:00:00",
    }
    md = graphgen.render_markdown(graph)
    assert "# Grafo · Energia solar" in md
    assert "## Conceitos" in md
    assert "[[Energia solar]]" in md
    assert "## Diagrama (Mermaid)" in md
    assert "```mermaid" in md


# ---------- fluxo no chat: gerar -> oferecer salvar -> perguntar a pasta -> mandar o caminho ----------


def test_slash_without_argument_shows_usage(gg):
    r = engine.handle("/generate-graph")
    assert r["intent"] == "grafo" and "assunto" in r["text"] and ".pdf" in r["text"] and r["pending"] is None


@pytest.mark.parametrize("msg", ["/generate-graph x", "/Generate-Graph x", "  /gerar-grafo x", "/grafo x", "/graph x"])
def test_slash_aliases(msg):
    assert engine.parse_slash(msg) == (msg.strip().split()[0][1:].lower(), "x")
    assert engine.parse_slash("/outra coisa") is None and engine.parse_slash("generate-graph x") is None


def test_full_save_flow(gg):
    r = engine.handle("/generate-graph energia solar")
    assert r["intent"] == "grafo" and "«energia solar»" in r["text"] and "salve esse arquivo em alguma pasta" in r["text"]
    gf = r["data"]["graph_file"]
    assert gf["url"] == f"/api/graph/file/{gf['name']}" and r["sources"]
    assert r["pending"]["yes"] == "Sim, salvar"

    asked = engine.handle_confirm(r["pending"]["token"], True)
    assert "Em qual pasta" in asked["text"]

    target = gg / "meus grafos"
    target.mkdir()
    done = engine.handle(str(target))
    assert str(target / gf["name"]) in done["text"] and (target / gf["name"]).is_file()
    assert done["data"]["saved_path"] == str(target / gf["name"])
    assert pending.latest("graph_folder") is None


def test_typed_yes_works_and_unknown_folder_asks_again(gg):
    engine.handle("/generate-graph energia solar")
    assert "Em qual pasta" in engine.handle("sim")["text"]
    miss = engine.handle(str(gg / "nao" / "existe"))
    assert "Não achei a pasta" in miss["text"] and pending.latest("graph_folder")
    ok = engine.handle(f"salva em {gg}")
    assert "Salvei o grafo em" in ok["text"] and pending.latest("graph_folder") is None


def test_new_subfolder_is_created_inside_existing_parent(gg):
    engine.handle("/generate-graph energia solar")
    engine.handle("sim")
    r = engine.handle(str(gg / "novos"))
    assert "criei a pasta" in r["text"] and list((gg / "novos").glob("grafo-*.md"))


def test_alias_and_duplicate_names(gg):
    from topy import paths

    (gg / "proj").mkdir()
    paths.set_alias("meuprojeto", str(gg / "proj"))
    first = engine.handle("/generate-graph energia solar")
    engine.handle("sim")
    engine.handle("meuprojeto")
    graphgen_file = first["data"]["graph_file"]["name"]
    again = graphgen.save_copy(graphgen_file, gg / "proj")
    assert again.name != graphgen_file and again.parent == gg / "proj"


def test_declining_keeps_chat_working(gg):
    r = engine.handle("/generate-graph energia solar")
    out = engine.handle_confirm(r["pending"]["token"], False)
    assert "não salvei" in out["text"].lower()
    assert engine.handle("oi")["intent"] == "saudacao"


def test_waiting_for_folder_does_not_hijack_other_messages(gg):
    engine.handle("/generate-graph energia solar")
    engine.handle("sim")
    assert engine.handle("oi")["intent"] == "saudacao"
    assert pending.latest("graph_folder") is not None
    assert "não salvei" in engine.handle("cancela")["text"].lower()
    assert pending.latest("graph_folder") is None


def test_slash_with_file_path_and_pasted_text(gg):
    doc = gg / "energia.txt"
    doc.write_text(DOC, encoding="utf-8")
    r = engine.handle(f"/generate-graph {doc}")
    assert "do documento" in r["text"] and "«Energia solar»" in r["text"]
    r = engine.handle(f"/generate-graph {gg / 'nao-existe.pdf'}")
    assert "Não achei o arquivo" in r["text"]
    pasted = engine.handle("/generate-graph\n".replace("\n", " ") + DOC.replace("\n\n", " "))
    assert pasted["intent"] == "grafo"


def test_errors_become_chat_messages(gg, monkeypatch):
    monkeypatch.setattr(graphgen, "_safe_study", lambda t, include_news: {"ok": False, "topic": t, "error": "x"})
    r = engine.handle("/generate-graph assunto obscuro")
    assert r["intent"] == "erro" and "Não deu pra gerar o grafo" in r["text"]


# ---------- API ----------


def test_api_upload_download_and_history(gg):
    c = TestClient(app)
    body = {"name": "C:\\docs\\energia.txt", "content_b64": base64.b64encode(DOC.encode()).decode(), "subject": ""}
    r = c.post("/api/graph/generate", json=body)
    assert r.status_code == 200
    out = r.json()
    gf = out["data"]["graph_file"]
    assert out["pending"]["token"] and "do documento" in out["text"]

    page = c.get(gf["url"])
    assert page.status_code == 200 and page.headers["content-type"].startswith("text/markdown")
    assert page.headers.get("x-content-type-options") == "nosniff"
    dl = c.get(gf["url"] + "?download=true")
    assert "attachment" in dl.headers["content-disposition"]

    saved = history.messages()
    assert saved[-1]["extra"]["data"]["graph_file"]["name"] == gf["name"]
    assert saved[-2]["text"] == "📎 energia.txt"


def test_api_rejects_bad_uploads_and_traversal(gg):
    c = TestClient(app)
    assert c.post("/api/graph/generate", json={"name": "a.txt", "content_b64": "###not-base64###"}).status_code == 400
    bad = c.post("/api/graph/generate", json={"name": "a.exe", "content_b64": base64.b64encode(b"x" * 100).decode()}).json()
    assert bad["intent"] == "erro"
    for name in ("..%2Fconfig.py", "grafo-x.txt", "grafo-.html.exe", "naoexiste.html"):
        assert c.get(f"/api/graph/file/{name}").status_code == 404


def test_concepts_do_not_repeat_words_of_compound_terms(gg):
    res = graphgen.from_document("energia.txt", DOC.encode("utf-8"))
    labels = [n["label"].lower() for n in embedded(graphgen.file_path(res["file"]))["nodes"] if n["group"] == "conceito"]
    compounds = [lb for lb in labels if " " in lb]
    singles = [lb for lb in labels if " " not in lb]
    assert not any(s in c.split() for s in singles for c in compounds)