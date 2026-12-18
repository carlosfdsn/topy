import json
import re
from pathlib import Path
from urllib.parse import urlparse

from . import paths, text, ziptool

TICKER = re.compile(r"^[A-Z]{4}\d{1,2}$|^[A-Z]{2,5}$")
_last = {"text": ""}


def last():
    return _last["text"]


def read_server():
    try:
        import pyperclip

        return pyperclip.paste() or ""
    except Exception:
        return ""


def _kind(raw):
    s = raw.strip()
    if re.match(r"^https?://\S+$", s):
        return "url"
    if "\n" not in s and paths.resolve(s) is not None:
        return "caminho"
    if "Traceback (most recent call last)" in s or re.search(r"\b\w+(Error|Exception):", s):
        return "erro"
    if TICKER.match(s):
        return "ticker"
    try:
        if s[:1] in "{[" and isinstance(json.loads(s), (dict, list)):
            return "json"
    except ValueError:
        pass
    if "\n" in s and re.search(r"(def |class |import |function |const |=>|\{\s*$|;\s*$)", s, re.M):
        return "código"
    if re.match(r"^[^\n]{2,60}\s+(é|são|significa)\s+[^\n]{5,}$", s):
        return "fato"
    return "texto"


def analyze(raw):
    raw = raw or ""
    _last["text"] = raw
    if not raw.strip():
        return "O clipboard está vazio. Copie algo com Ctrl+C e peça de novo."
    if ziptool.looks_secret(raw):
        return (
            f"Clipboard com {len(raw)} caracteres. Parece conter uma chave/segredo, então não exibi. "
            "Não cole isso em lugar público."
        )
    kind = _kind(raw)
    s = raw.strip()
    head = f"Clipboard ({kind}, {len(raw)} caracteres)"
    if kind == "url":
        host = urlparse(s).netloc
        return f"{head}: link de {host}. Posso pesquisar sobre ele: 'pesquise {host}'."
    if kind == "caminho":
        p = paths.resolve(s)
        extra = ""
        if p and p.is_dir():
            extra = f" Sugestões: 'git status {s}', 'zip {s}', 'audite {s}', 'abra pasta {s}'."
        return f"{head}: {Path(s).name or s}.{extra}"
    if kind == "erro":
        last_line = [l for l in s.splitlines() if l.strip()][-1]
        return f"{head}: {text.clip(last_line, 200)}\nSugestão: 'pesquise {text.clip(last_line, 80)}'."
    if kind == "ticker":
        return f"{head}: {s}. Sugestão: 'notícias {s}'."
    if kind == "json":
        data = json.loads(s)
        keys = ", ".join(list(data)[:8]) if isinstance(data, dict) else f"{len(data)} itens"
        return f"{head}: JSON válido ({keys})."
    if kind == "código":
        n = len(s.splitlines())
        return f"{head}: trecho de código com {n} linhas."
    if kind == "fato":
        return f"{head}: parece um fato. Se quiser guardar: 'aprenda que {text.clip(s, 150)}'."
    summary = " ".join(text.summarize(s, 2)) or text.clip(s, 240)
    kws = text.top_keywords(text.sentences(s), k=3) or text.keywords(s)[:3]
    tip = f" Sugestão: 'estude sobre {kws[0]}'." if kws else ""
    return f"{head}: {text.clip_sentences(summary, 380)}{tip}"
