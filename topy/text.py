import re
import unicodedata
from collections import Counter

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
    # verbos/adjetivos genéricos de manchete e palavras vazias de notícia
    "anuncia", "anunciam", "anunciou", "descubra", "saiba", "veja", "confira", "entenda",
    "novos", "novas", "divulga", "divulgam", "divulgou", "inteligente", "inteligentes",
    "valor", "milhao", "milhoes", "bilhao", "bilhoes", "mil", "reais", "dolares",
    "lanca", "lancam", "revela", "mostra", "diz", "afirma", "segundo", "apos", "sobe", "cai",
    "hoje", "ontem", "agora", "ganha", "chega", "traz", "quer", "faz", "vai", "deve", "pode",
    "melhor", "melhores", "principal", "principais", "maior", "maiores",
    "inclusive", "geralmente", "tipicamente", "moderna", "modernas", "topicos", "pratica",
}

# Veículos/portais: nunca são conceito e são removidos do texto antes de extrair termos.
OUTLET_NAMES = [
    "Suno - Investimentos Inteligentes", "Suno Notícias", "Suno Research", "Suno",
    "Clube FII News", "Clube FII", "InfoMoney", "Money Times", "Valor Econômico", "Valor Investe",
    "Seu Dinheiro", "Tecnoblog", "Canaltech", "TecMundo", "Olhar Digital", "CNN Brasil",
    "BBC News Brasil", "Folha de S.Paulo", "Gazeta do Povo", "Estadão", "UOL", "G1",
    "Investing.com", "Brazil Journal", "Mais Retorno", "Einvestidor", "Poder360", "Jovem Pan",
    "Metrópoles", "IstoÉ Dinheiro", "Agência Brasil", "Notícias ao Minuto",
]
OUTLET_TOKENS = {
    "suno", "infomoney", "tecnoblog", "canaltech", "tecmundo", "uol", "g1", "estadao",
    "poder360", "metropoles", "einvestidor",
}
OUTLET_PHRASES = (
    "clube fii", "money times", "valor economico", "valor investe", "seu dinheiro", "olhar digital",
    "cnn brasil", "bbc news", "gazeta do povo", "investing.com", "brazil journal", "mais retorno",
    "jovem pan", "istoe dinheiro", "agencia brasil", "noticias ao minuto", "folha de s",
)
_OUTLET_RX = re.compile(
    r"(?i)(?<![\w.])(?:" + "|".join(re.escape(n) for n in sorted(OUTLET_NAMES, key=len, reverse=True)) + r")(?![\w])"
)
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
    if OUTLET_TOKENS & set(n.replace("-", " ").split()) or any(p in n for p in OUTLET_PHRASES):
        return True
    tokens = n.split()
    if any(w.endswith("mente") for w in tokens):
        return True
    return n in NOISE or all(w in NOISE or w in STOP or w.endswith("mente") for w in tokens)


def strip_outlets(raw, sources=()):
    """Tira nomes de veículos de um texto de notícia (conhecidos + os das fontes recebidas)."""
    s = _OUTLET_RX.sub(" ", raw or "")
    for name in sorted({x.strip() for x in sources if x and x.strip()}, key=len, reverse=True):
        s = re.sub(r"(?i)\s*[-–|:]?\s*" + re.escape(name) + r"\s*$", "", s.strip())
    s = re.sub(r"\s+[-–|:]\s*(?=[-–|:.]|$)", " ", s)  # sobras de separador ("Título - ")
    return re.sub(r"\s+", " ", s).strip(" -–|:")


def words(s):
    return re.findall(r"[a-z0-9]+", fold(s))


def keywords(s):
    return [w for w in words(s) if len(w) > 2 and w not in STOP and w not in NOISE and not w.endswith("mente")]


def concept_terms(s):
    """Unigramas e bigramas úteis; bigramas técnicos preservam conceitos compostos."""
    tokens = keywords(s)
    terms = list(tokens)
    terms.extend(f"{a} {b}" for a, b in zip(tokens, tokens[1:]) if not is_noise(f"{a} {b}"))
    return terms


def canon(s):
    return " ".join(s.strip().strip("?!.,;:\"'").split())


def clip(s, n):
    s = " ".join(s.split())
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


_SENT = re.compile(r"(?<=[.!?])\s+(?=[A-ZÀ-Ý0-9\"“])")


def plural(n, one, many):
    return f"{n} {one if n == 1 else many}"


def dedupe(sents, threshold=0.75):
    """Remove frases repetidas ou quase iguais (sobreposição de palavras-chave), mantendo a ordem."""
    kept, sigs = [], []
    for s in sents:
        sig = set(keywords(s)) or {norm(s)}
        if any(
            len(sig & o) / len(sig | o) >= threshold
            or len(sig & o) / max(1, min(len(sig), len(o))) > 0.70
            for o in sigs
        ):
            continue
        kept.append(s)
        sigs.append(sig)
    return kept


def sentences(raw, min_len=25, max_len=400):
    raw = re.sub(r"\[\d+\]", "", raw or "")
    raw = re.sub(r"\s+", " ", raw).strip()
    return dedupe([p.strip() for p in _SENT.split(raw) if min_len <= len(p.strip()) <= max_len])


def dedupe_text(raw, threshold=0.72):
    """Deduplica frases completas, inclusive repetições vindas de fontes diferentes."""
    parts = [p.strip() for p in _SENT.split(" ".join((raw or "").split())) if p.strip()]
    return " ".join(dedupe(parts, threshold=threshold))


def clip_sentences(raw, n, strict=False):
    """Corta só em fim de frase (. ! ?), nunca no meio de uma palavra.

    A primeira frase é sempre mantida inteira, mesmo acima de n; com strict=True,
    se ela não couber, devolve "" (quem chama decide o que fazer)."""
    out = ""
    for p in _SENT.split(" ".join((raw or "").split())):
        cand = f"{out} {p}".strip()
        if out and len(cand) > n:
            break
        out = cand
        if len(out) > n:
            return "" if strict else _end(out)
    return _end(out)


def _end(s):
    return s if not s or s.endswith((".", "!", "?")) else s + "."


def original_forms(raw):
    forms = {}
    tokens = re.findall(r"\w+", raw, flags=re.UNICODE)
    for w in tokens:
        forms.setdefault(fold(w), w.lower())
    for a, b in zip(tokens, tokens[1:]):
        forms.setdefault(f"{fold(a)} {fold(b)}", f"{a.lower()} {b.lower()}")
    return forms


def top_keywords(sents, exclude="", k=8):
    from sklearn.feature_extraction.text import TfidfVectorizer

    if not sents:
        return []
    skip = set(keywords(exclude))
    try:
        vec = TfidfVectorizer(analyzer=concept_terms)
        mat = vec.fit_transform(sents)
    except ValueError:
        return []
    scores = np.asarray(mat.sum(axis=0)).ravel()
    scores = scores + np.asarray(mat[:2].sum(axis=0)).ravel()  # termos da(s) frase(s) de definição pesam mais
    terms = vec.get_feature_names_out()
    scores = scores * np.array([1 + min(len(t), 12) / 24 for t in terms])  # termos técnicos (mais longos) primeiro
    bigram_counts = Counter(
        term for sentence in sents for term in concept_terms(sentence) if " " in term
    )
    scores = scores * np.array([
        (1.0 + 0.60 * bigram_counts.get(t, 0)) if " " in t and bigram_counts.get(t, 0) >= 2
        else (0.35 if " " in t else 1.0)
        for t in terms
    ])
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
