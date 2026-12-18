import re
import unicodedata

import numpy as np

STOP = set(
    "a o as os um uma uns umas de do da dos das em no na nos nas por para com sem sob sobre "
    "entre ate ao aos que e ou mas se como mais menos muito muita muitos muitas seu sua seus "
    "suas dele dela deles delas este esta estes estas esse essa esses essas isso isto aquilo "
    "foi era ser sao ha ja nao sim tambem quando onde qual quais quem cujo cuja pelo pela "
    "pelos pelas num numa mesmo outros outras outro outra tem ter sido sendo ele ela eles "
    "elas the of and to in is are".split()
)


# Gírias/muletas dos próprios agentes (templates de agents.py) e palavras genéricas
# que não carregam conceito. Comparadas sem acento e em minúsculas.
NOISE = {
    "tipo", "cara", "mano", "massa", "show", "beleza", "entao", "olha", "po", "bora",
    "de boa", "na moral",
    "numero", "escola", "regional", "caso", "coisa", "coisas", "porta", "parte", "forma",
    "vez", "vezes", "ano", "anos", "dia", "dias", "pessoa", "pessoas", "lugar", "maneira",
    "exemplo", "geral", "grande", "pequeno", "novo", "nova", "outro", "outra",
}
_NUMERIC = re.compile(r"^[\d\s.,/:%$€-]+$")


def fold(s):
    return "".join(unicodedata.normalize("NFD", c)[0] for c in s).lower()


def norm(s):
    return " ".join(fold(s).split())


def is_noise(term):
    """True para termos que não devem virar conceito: vazio, número/ano, gíria ou palavra genérica."""
    n = norm(term or "").strip("?!.,;:\"'")
    if not n or _NUMERIC.match(n):
        return True
    return n in NOISE or all(w in NOISE or w in STOP for w in n.split())


def words(s):
    return re.findall(r"[a-z0-9]+", fold(s))


def keywords(s):
    return [w for w in words(s) if len(w) > 2 and w not in STOP]


def canon(s):
    return " ".join(s.strip().strip("?!.,;:\"'").split())


def clip(s, n):
    s = " ".join(s.split())
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


_SENT = re.compile(r"(?<=[.!?])\s+(?=[A-ZÀ-Ý0-9\"“])")


def sentences(raw, min_len=25, max_len=400):
    raw = re.sub(r"\[\d+\]", "", raw or "")
    raw = re.sub(r"\s+", " ", raw).strip()
    return [p.strip() for p in _SENT.split(raw) if min_len <= len(p.strip()) <= max_len]


def original_forms(raw):
    forms = {}
    for w in re.findall(r"\w+", raw, flags=re.UNICODE):
        forms.setdefault(fold(w), w.lower())
    return forms


def top_keywords(sents, exclude="", k=8):
    from sklearn.feature_extraction.text import TfidfVectorizer

    if not sents:
        return []
    skip = set(keywords(exclude))
    try:
        vec = TfidfVectorizer(analyzer=keywords)
        mat = vec.fit_transform(sents)
    except ValueError:
        return []
    scores = np.asarray(mat.sum(axis=0)).ravel()
    terms = vec.get_feature_names_out()
    forms = original_forms(" ".join(sents))
    out = []
    for i in scores.argsort()[::-1]:
        t = terms[i]
        if t in skip or is_noise(t):
            continue
        out.append(forms.get(t, t))
        if len(out) >= k:
            break
    return out


def summarize(raw, n=3):
    from sklearn.feature_extraction.text import TfidfVectorizer

    sents = sentences(raw)
    if len(sents) <= n:
        return sents
    try:
        mat = TfidfVectorizer(analyzer=keywords).fit_transform(sents)
    except ValueError:
        return sents[:n]
    scores = np.asarray(mat.sum(axis=1)).ravel()
    lengths = np.array([max(len(s), 1) for s in sents], dtype=float)
    scores = scores / lengths**0.3
    scores[0] *= 1.3
    best = sorted(np.argsort(scores)[::-1][:n])
    return [sents[i] for i in best]
