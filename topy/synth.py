"""Síntese de programas por exemplos (programming by example), sem LLM.

Enumeração bottom-up de expressões por tamanho, com poda por equivalência
observacional: duas expressões que produzem os mesmos valores em todos os exemplos
são a mesma para fins de busca, e só a menor é mantida. A primeira expressão que
reproduz todas as saídas é a solução (a menor encontrada).

Os exemplos são literais Python (int, float, str, bool, list) lidos com
ast.literal_eval; o código do usuário nunca é executado aqui. O resultado é
verificado depois no sandbox do Laboratório.
"""

import ast
import re
import time

INT_CONSTS = (0, 1, 2, 3, 10)
STR_CONSTS = ("", " ")


def _t(v):
    if isinstance(v, bool):
        return "bool"
    if isinstance(v, int):
        return "int"
    if isinstance(v, float):
        return "float"
    if isinstance(v, str):
        return "str"
    if isinstance(v, list):
        if all(isinstance(x, bool) for x in v) and v:
            return "list"
        if all(isinstance(x, str) for x in v) and v:
            return "lstr"
        return "list"
    return None


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _guard(v):
    if _num(v) and abs(v) > 10**12:
        raise OverflowError
    if isinstance(v, (str, list)) and len(v) > 2000:
        raise OverflowError
    return v


def _pow(a, b):
    if not (isinstance(a, int) and isinstance(b, int)) or b < 0 or b > 12 or abs(a) > 10**6:
        raise ValueError
    return a**b


def _numt(t):
    return t in ("int", "float")


UNARY = [
    # (tipo de entrada, tipo de saída, formato, função)
    ("num", "same", "-({0})", lambda a: -a),
    ("num", "same", "abs({0})", abs),
    ("int", "str", "str({0})", str),
    ("str", "str", "{0}.upper()", str.upper),
    ("str", "str", "{0}.lower()", str.lower),
    ("str", "str", "{0}[::-1]", lambda s: s[::-1]),
    ("str", "str", "{0}.strip()", str.strip),
    ("str", "str", "{0}.title()", str.title),
    ("str", "str", "{0}.capitalize()", str.capitalize),
    ("str", "int", "len({0})", len),
    ("str", "lstr", "{0}.split()", str.split),
    ("str", "list", "sorted({0})", lambda s: sorted(s)),
    ("lstr", "str", "' '.join({0})", lambda xs: " ".join(xs)),
    ("lstr", "str", "''.join({0})", lambda xs: "".join(xs)),
    ("lstr", "int", "len({0})", len),
    ("list", "num", "sum({0})", sum),
    ("list", "int", "len({0})", len),
    ("list", "num", "max({0})", max),
    ("list", "num", "min({0})", min),
    ("list", "list", "sorted({0})", sorted),
    ("list", "list", "sorted({0}, reverse=True)", lambda xs: sorted(xs, reverse=True)),
    ("list", "list", "{0}[::-1]", lambda xs: xs[::-1]),
    ("list", "num", "{0}[0]", lambda xs: xs[0]),
    ("list", "num", "{0}[-1]", lambda xs: xs[-1]),
    ("list", "list", "sorted(set({0}))", lambda xs: sorted(set(xs))),
    ("list", "int", "len(set({0}))", lambda xs: len(set(xs))),
]

BINARY = [
    ("num", "num", "num", "({0} + {1})", lambda a, b: a + b, True),
    ("num", "num", "num", "({0} - {1})", lambda a, b: a - b, False),
    ("num", "num", "num", "({0} * {1})", lambda a, b: a * b, True),
    ("num", "num", "num", "({0} // {1})", lambda a, b: a // b, False),
    ("num", "num", "num", "({0} % {1})", lambda a, b: a % b, False),
    ("num", "num", "num", "({0} / {1})", lambda a, b: a / b, False),
    ("int", "int", "int", "({0} ** {1})", _pow, False),
    ("num", "num", "num", "max({0}, {1})", max, True),
    ("num", "num", "num", "min({0}, {1})", min, True),
    ("num", "num", "bool", "({0} == {1})", lambda a, b: a == b, True),
    ("num", "num", "bool", "({0} < {1})", lambda a, b: a < b, False),
    ("num", "num", "bool", "({0} > {1})", lambda a, b: a > b, False),
    ("str", "str", "str", "({0} + {1})", lambda a, b: a + b, False),
    ("str", "str", "bool", "({0} == {1})", lambda a, b: a == b, True),
    ("str", "str", "int", "{0}.count({1})", lambda a, b: a.count(b) if b else 0, False),
    ("str", "str", "bool", "({1} in {0})", lambda a, b: b in a, False),
    ("str", "int", "str", "({0} * {1})", lambda a, n: a * n if 0 <= n <= 50 else _raise(), False),
    ("list", "list", "list", "({0} + {1})", lambda a, b: a + b, False),
    ("list", "num", "bool", "({1} in {0})", lambda a, b: b in a, False),
]


def _raise():
    raise ValueError


def _match(kind, t):
    if kind == "num":
        return _numt(t)
    return kind == t


def _out_type(rule_out, in_t):
    return in_t if rule_out == "same" else rule_out


def _vt(values):
    """Tipo de um vetor de valores (todos precisam ter o mesmo tipo-base)."""
    types = {_t(v) for v in values}
    if types <= {"int", "float"} and types:
        return "float" if "float" in types else "int"
    return types.pop() if len(types) == 1 else None


def _key(values):
    return tuple((type(v).__name__, repr(v)) for v in values)


def synthesize(examples, max_size=9, time_limit=3.0, max_programs=250000):
    """examples: lista de (args_tupla, saída). Retorna dict com a expressão ou None."""
    if not examples:
        return None
    arity = len(examples[0][0])
    if any(len(a) != arity for a, _ in examples) or not 1 <= arity <= 3:
        return None
    target = tuple(out for _, out in examples)
    target_key = _key(target)
    params = ["x", "y", "z"][:arity]
    start = time.perf_counter()
    seen = {}
    bank = {}
    sizes = {}

    def add(size, expr, values):
        t = _vt(values)
        if t is None:
            return None
        k = (t, _key(values))
        if k in seen:
            return None
        seen[k] = expr
        sizes[expr] = size
        bank.setdefault(size, []).append((expr, values, t))
        if _key(values) == target_key and all(type(a) is type(b) or (_num(a) and _num(b)) for a, b in zip(values, target)):
            return expr
        return None

    # tamanho 1: parâmetros e constantes
    for i, p in enumerate(params):
        hit = add(1, p, tuple(a[i] for a, _ in examples))
        if hit:
            return _result(hit, params, 1, len(seen), start)
    in_types = {_vt(tuple(a[i] for a, _ in examples)) for i in range(arity)}
    out_t = _vt(target)
    if in_types & {"int", "float"} or out_t in ("int", "float", "str", "lstr", "bool"):
        for c in INT_CONSTS:
            add(1, repr(c), tuple(c for _ in examples))
    if "str" in in_types or out_t == "str":
        for c in STR_CONSTS:
            add(1, repr(c), tuple(c for _ in examples))
    n = len(examples)
    for size in range(2, max_size + 1):
        # unários: tamanho-1
        for expr, values, t in list(bank.get(size - 1, [])):
            for kind, out, fmt, fn in UNARY:
                if not _match(kind, t):
                    continue
                try:
                    vals = tuple(_guard(fn(v)) for v in values)
                except Exception:
                    continue
                hit = add(size, fmt.format(expr), vals)
                if hit:
                    return _result(hit, params, size, len(seen), start)
        # binários: tamanho = 1 + a + b
        for sa in range(1, size - 1):
            sb = size - 1 - sa
            left, right = bank.get(sa, []), bank.get(sb, [])
            for ea, va, ta in left:
                for kind_a, kind_b, out, fmt, fn, commutative in BINARY:
                    if not _match(kind_a, ta):
                        continue
                    for eb, vb, tb in right:
                        if not _match(kind_b, tb):
                            continue
                        if commutative and sa == sb and eb < ea:
                            continue
                        try:
                            vals = tuple(_guard(fn(va[i], vb[i])) for i in range(n))
                        except Exception:
                            continue
                        hit = add(size, fmt.format(ea, eb), vals)
                        if hit:
                            return _result(hit, params, size, len(seen), start)
                        if len(seen) > max_programs or time.perf_counter() - start > time_limit:
                            return None
        # condicional: (a if cond else b) com tamanhos pequenos
        if size >= 4:
            conds = [c for s in range(1, size - 2) for c in bank.get(s, []) if c[2] == "bool"]
            for ce, cv, _ in conds:
                rest = size - 1 - sizes.get(ce, 1)
                for sa in range(1, rest):
                    sb = rest - sa
                    for ea, va, ta in bank.get(sa, []):
                        for eb, vb, tb in bank.get(sb, []):
                            if ta != tb or ea == eb:
                                continue
                            vals = tuple(va[i] if cv[i] else vb[i] for i in range(n))
                            hit = add(size, f"({ea} if {ce} else {eb})", vals)
                            if hit:
                                return _result(hit, params, size, len(seen), start)
                            if len(seen) > max_programs or time.perf_counter() - start > time_limit:
                                return None
        if len(seen) > max_programs or time.perf_counter() - start > time_limit:
            return None
    return None


def _strip_parens(expr):
    if expr.startswith("(") and expr.endswith(")"):
        depth = 0
        for i, ch in enumerate(expr):
            depth += ch == "("
            depth -= ch == ")"
            if depth == 0 and i < len(expr) - 1:
                return expr
        return expr[1:-1]
    return expr


def _result(expr, params, size, explored, start):
    return {
        "expression": _strip_parens(expr),
        "params": params,
        "size": size,
        "explored": explored,
        "ms": int((time.perf_counter() - start) * 1000),
    }


def to_code(result, name="f"):
    return f"def {name}({', '.join(result['params'])}):\n    return {result['expression']}\n"


_CALL = re.compile(r"(?P<name>[A-Za-z_]\w*)\s*\(")


def parse_examples(raw):
    """Lê exemplos como 'f(2)=4, f(3)=9' ou 'f("ab") -> "ba"; f("x") -> "x"'.

    Retorna (nome_da_função, [(args, saída), ...]) ou (None, [])."""
    out, name, pos = [], None, 0
    raw = raw or ""
    while True:
        m = _CALL.search(raw, pos)
        if not m:
            break
        depth, i = 1, m.end()
        while i < len(raw) and depth:
            depth += raw[i] in "([{"
            depth -= raw[i] in ")]}"
            i += 1
        if depth:
            break
        args_src = raw[m.end() : i - 1]
        sep = re.match(r"\s*(?:==|=|->|=>|:|retorna|devolve|resulta\s+em|da)\s*", raw[i:])
        if not sep:
            pos = m.end()
            continue
        j = i + sep.end()
        nxt = _CALL.search(raw, j)
        end = nxt.start() if nxt else len(raw)
        value_src = raw[j:end].strip().rstrip(",;").strip()
        value_src = re.sub(r"\s+e$", "", value_src).strip().rstrip(",;")
        try:
            args = ast.literal_eval(f"({args_src},)") if args_src.strip() else ()
            value = ast.literal_eval(value_src)
        except (ValueError, SyntaxError):
            pos = j
            continue
        if name is None:
            name = m.group("name")
        if m.group("name") == name:
            out.append((tuple(args), value))
        pos = end
    return name, out
