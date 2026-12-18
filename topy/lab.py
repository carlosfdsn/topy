"""Laboratório de Experimentação.

- Cria código: (a) a partir de exemplos de entrada/saída (síntese em `synth`),
  (b) a partir de uma biblioteca de modelos verificados escolhidos pela descrição,
  (c) a partir de código fornecido pelo usuário; antes de gerar, procura na memória
  um código já validado para a mesma especificação.
- Executa no sandbox isolado (`sandbox`), roda os testes, diagnostica erros e tenta
  corrigi-los automaticamente (reparos sintáticos, de nomes, de tipos e mutações de
  um ponto guiadas pelos testes).
- Registra tudo (experimento, tentativas, estratégia que funcionou) e aprende: as
  estratégias de correção bem-sucedidas para cada tipo de erro passam a ser tentadas
  primeiro, e códigos validados viram experiências reutilizáveis na memória.
"""

import ast
import builtins
import difflib
import hashlib
import json
import re
import time

from . import db, memory, oplog, sandbox, synth, text

MAX_ROUNDS = 4
MAX_CANDIDATES = 40

# ---------------------------------------------------------------- modelos verificados

TEMPLATES = [
    {
        "id": "fatorial", "keys": ("fatorial", "factorial"), "name": "fatorial",
        "code": "def fatorial(n):\n    if n < 0:\n        raise ValueError('n deve ser >= 0')\n    resultado = 1\n    for i in range(2, n + 1):\n        resultado *= i\n    return resultado\n",
        "tests": ["fatorial(0) == 1", "fatorial(1) == 1", "fatorial(5) == 120", "fatorial(10) == 3628800"],
    },
    {
        "id": "fibonacci", "keys": ("fibonacci", "fibonaci"), "name": "fibonacci",
        "code": "def fibonacci(n):\n    a, b = 0, 1\n    for _ in range(n):\n        a, b = b, a + b\n    return a\n",
        "tests": ["fibonacci(0) == 0", "fibonacci(1) == 1", "fibonacci(2) == 1", "fibonacci(10) == 55"],
    },
    {
        "id": "primo", "keys": ("primo", "primos", "numero primo"), "name": "eh_primo",
        "code": "def eh_primo(n):\n    if n < 2:\n        return False\n    i = 2\n    while i * i <= n:\n        if n % i == 0:\n            return False\n        i += 1\n    return True\n",
        "tests": ["eh_primo(2) is True", "eh_primo(1) is False", "eh_primo(17) is True", "eh_primo(21) is False", "eh_primo(97) is True"],
    },
    {
        "id": "mdc", "keys": ("mdc", "maximo divisor comum", "gcd"), "name": "mdc",
        "code": "def mdc(a, b):\n    while b:\n        a, b = b, a % b\n    return abs(a)\n",
        "tests": ["mdc(12, 18) == 6", "mdc(17, 5) == 1", "mdc(0, 9) == 9"],
    },
    {
        "id": "mmc", "keys": ("mmc", "minimo multiplo comum", "lcm"), "name": "mmc",
        "code": "def mmc(a, b):\n    x, y = a, b\n    while y:\n        x, y = y, x % y\n    return abs(a * b) // x if x else 0\n",
        "tests": ["mmc(4, 6) == 12", "mmc(3, 5) == 15", "mmc(0, 5) == 0"],
    },
    {
        "id": "palindromo", "keys": ("palindromo", "palindroma"), "name": "eh_palindromo",
        "code": "def eh_palindromo(texto):\n    limpo = [c.lower() for c in texto if c.isalnum()]\n    return limpo == limpo[::-1]\n",
        "tests": ["eh_palindromo('ovo') is True", "eh_palindromo('Socorram-me subi no onibus em Marrocos') is True", "eh_palindromo('casa') is False"],
    },
    {
        "id": "inverter", "keys": ("inverter texto", "inverta", "inverter string", "inverter uma string", "inverter palavra", "inverta texto"), "name": "inverter",
        "code": "def inverter(texto):\n    return texto[::-1]\n",
        "tests": ["inverter('abc') == 'cba'", "inverter('') == ''"],
    },
    {
        "id": "ordenar", "keys": ("ordenar", "ordene", "ordenacao", "ordenar lista", "bubble sort", "insertion sort"), "name": "ordenar",
        "code": "def ordenar(lista):\n    itens = list(lista)\n    for i in range(1, len(itens)):\n        atual = itens[i]\n        j = i - 1\n        while j >= 0 and itens[j] > atual:\n            itens[j + 1] = itens[j]\n            j -= 1\n        itens[j + 1] = atual\n    return itens\n",
        "tests": ["ordenar([3, 1, 2]) == [1, 2, 3]", "ordenar([]) == []", "ordenar([5, 5, 1]) == [1, 5, 5]"],
    },
    {
        "id": "media", "keys": ("media", "média"), "name": "media",
        "code": "def media(valores):\n    if not valores:\n        raise ValueError('lista vazia')\n    return sum(valores) / len(valores)\n",
        "tests": ["media([1, 2, 3]) == 2", "media([10]) == 10"],
    },
    {
        "id": "soma", "keys": ("soma de lista", "somar lista", "soma dos elementos", "some os numeros"), "name": "soma",
        "code": "def soma(valores):\n    total = 0\n    for v in valores:\n        total += v\n    return total\n",
        "tests": ["soma([1, 2, 3]) == 6", "soma([]) == 0"],
    },
    {
        "id": "maior", "keys": ("maior elemento", "maior valor", "maximo da lista", "maior numero"), "name": "maior",
        "code": "def maior(valores):\n    if not valores:\n        raise ValueError('lista vazia')\n    m = valores[0]\n    for v in valores[1:]:\n        if v > m:\n            m = v\n    return m\n",
        "tests": ["maior([3, 9, 2]) == 9", "maior([-1, -5]) == -1"],
    },
    {
        "id": "vogais", "keys": ("vogais", "contar vogais", "conte as vogais"), "name": "contar_vogais",
        "code": "def contar_vogais(texto):\n    return sum(1 for c in texto.lower() if c in 'aeiouáéíóúâêôãõà')\n",
        "tests": ["contar_vogais('banana') == 3", "contar_vogais('xyz') == 0", "contar_vogais('AEIOU') == 5"],
    },
    {
        "id": "palavras", "keys": ("contar palavras", "conte as palavras", "frequencia de palavras", "frequencia das palavras"), "name": "contar_palavras",
        "code": "from collections import Counter\n\ndef contar_palavras(texto):\n    return dict(Counter(texto.lower().split()))\n",
        "tests": ["contar_palavras('a b a') == {'a': 2, 'b': 1}", "contar_palavras('') == {}"],
    },
    {
        "id": "par", "keys": ("par ou impar", "numero par", "eh par", "é par"), "name": "eh_par",
        "code": "def eh_par(n):\n    return n % 2 == 0\n",
        "tests": ["eh_par(4) is True", "eh_par(7) is False", "eh_par(0) is True"],
    },
    {
        "id": "celsius", "keys": ("celsius", "fahrenheit", "temperatura"), "name": "celsius_para_fahrenheit",
        "code": "def celsius_para_fahrenheit(c):\n    return c * 9 / 5 + 32\n",
        "tests": ["celsius_para_fahrenheit(0) == 32", "celsius_para_fahrenheit(100) == 212", "celsius_para_fahrenheit(-40) == -40"],
    },
    {
        "id": "bissexto", "keys": ("bissexto",), "name": "eh_bissexto",
        "code": "def eh_bissexto(ano):\n    return ano % 4 == 0 and (ano % 100 != 0 or ano % 400 == 0)\n",
        "tests": ["eh_bissexto(2024) is True", "eh_bissexto(1900) is False", "eh_bissexto(2000) is True", "eh_bissexto(2023) is False"],
    },
    {
        "id": "busca_binaria", "keys": ("busca binaria", "pesquisa binaria", "binary search"), "name": "busca_binaria",
        "code": "def busca_binaria(lista, alvo):\n    ini, fim = 0, len(lista) - 1\n    while ini <= fim:\n        meio = (ini + fim) // 2\n        if lista[meio] == alvo:\n            return meio\n        if lista[meio] < alvo:\n            ini = meio + 1\n        else:\n            fim = meio - 1\n    return -1\n",
        "tests": ["busca_binaria([1, 3, 5, 7], 5) == 2", "busca_binaria([1, 3, 5, 7], 4) == -1", "busca_binaria([], 1) == -1"],
    },
    {
        "id": "potencia", "keys": ("potencia", "elevado"), "name": "potencia",
        "code": "def potencia(base, expoente):\n    resultado = 1\n    for _ in range(expoente):\n        resultado *= base\n    return resultado\n",
        "tests": ["potencia(2, 10) == 1024", "potencia(5, 0) == 1", "potencia(3, 3) == 27"],
    },
]


def find_template(spec):
    s = text.norm(spec)
    best, best_len = None, 0
    for t in TEMPLATES:
        for k in t["keys"]:
            kn = text.norm(k)
            if re.search(r"(?<!\w)" + re.escape(kn) + r"(?!\w)", s) and len(kn) > best_len:
                best, best_len = t, len(kn)
    return best


# ---------------------------------------------------------------- diagnóstico

KNOWN_IMPORTS = {
    "sqrt": "math", "pi": "math", "floor": "math", "ceil": "math", "factorial": "math", "gcd": "math",
    "log": "math", "sin": "math", "cos": "math", "randint": "random", "choice": "random",
    "shuffle": "random", "Counter": "collections", "defaultdict": "collections", "deque": "collections",
    "namedtuple": "collections", "reduce": "functools", "lru_cache": "functools", "permutations": "itertools",
    "combinations": "itertools", "product": "itertools", "mean": "statistics", "median": "statistics",
}
BLOCK_KW = ("def ", "if ", "elif ", "else", "for ", "while ", "try", "except", "finally", "class ", "with ")


def summarize(result):
    """(passed, total, error_type, error) de um resultado do sandbox."""
    tests = result.get("tests") or []
    passed = sum(1 for t in tests if t.get("passed"))
    err = result.get("error")
    if err:
        return passed, len(tests), err["type"], err
    failing = next((t for t in tests if not t.get("passed")), None)
    if failing:
        e = failing.get("error") or {"type": "AssertionError", "message": "", "line": None}
        return passed, len(tests), e["type"], e
    return passed, len(tests), None, None


def diagnose(result):
    """Explica o erro em português e diz que tipo de correção faz sentido."""
    passed, total, etype, err = summarize(result)
    if not etype:
        msg = f"Todos os {total} teste(s) passaram." if total else "Executado sem erros (nenhum teste informado)."
        return {"type": None, "explanation": msg, "line": None, "passed": passed, "total": total}
    msg = (err or {}).get("message", "")
    line = (err or {}).get("line")
    where = f" (linha {line})" if line else ""
    explain = {
        "SyntaxError": f"Erro de sintaxe{where}: {msg}. Verifico dois-pontos, parênteses e comandos antigos.",
        "IndentationError": f"Indentação inconsistente{where}: {msg}.",
        "TabError": f"Mistura de tabs e espaços{where}.",
        "NameError": f"Nome não definido{where}: {msg}. Pode ser erro de digitação ou import faltando.",
        "TypeError": f"Tipos incompatíveis{where}: {msg}.",
        "ZeroDivisionError": f"Divisão por zero{where}.",
        "IndexError": f"Índice fora da lista{where}: {msg}. Provável erro de limite (off-by-one).",
        "KeyError": f"Chave inexistente{where}: {msg}.",
        "AttributeError": f"Atributo inexistente{where}: {msg}.",
        "RecursionError": f"Recursão sem caso base adequado{where}.",
        "Timeout": "Tempo esgotado: provável laço infinito ou condição de parada errada.",
        "AssertionError": f"Resultado diferente do esperado ({passed}/{total} testes passaram).",
        "Bloqueado": f"Código bloqueado pela política de segurança: {msg}",
        "ImportError": f"Import não permitido{where}: {msg}",
        "PermissionError": f"Operação bloqueada pelo sandbox{where}: {msg}",
        "Limite": f"Limite de recursos atingido: {msg}",
        "MemoryError": "Memória insuficiente dentro do limite do laboratório.",
    }.get(etype, f"{etype}{where}: {msg}")
    return {"type": etype, "explanation": explain, "line": line, "passed": passed, "total": total}


# ---------------------------------------------------------------- estratégias de correção

def _fix_colons(code, err):
    lines = code.split("\n")
    changed = False
    for i, ln in enumerate(lines):
        s = ln.strip()
        if s.startswith(BLOCK_KW) and not s.endswith(":") and not s.startswith("#") and "lambda" not in s:
            if s.split()[0].rstrip(":") in {"def", "if", "elif", "else", "for", "while", "try", "except", "finally", "class", "with"}:
                lines[i] = ln.rstrip() + ":"
                changed = True
    return ["\n".join(lines)] if changed else []


def _fix_parens(code, err):
    lines = code.split("\n")
    out = []
    targets = [err["line"] - 1] if err.get("line") and 0 < err["line"] <= len(lines) else range(len(lines))
    for i in targets:
        ln = lines[i]
        pairs = {"(": ")", "[": "]", "{": "}"}
        stack = []
        for ch in ln:
            if ch in pairs:
                stack.append(pairs[ch])
            elif ch in pairs.values() and stack and stack[-1] == ch:
                stack.pop()
        if stack:
            body = ln.rstrip()
            colon = body.endswith(":")
            body = body[:-1] if colon else body
            fixed = body + "".join(reversed(stack)) + (":" if colon else "")
            out.append("\n".join(lines[:i] + [fixed] + lines[i + 1 :]))
    return out


def _fix_print(code, err):
    new = re.sub(r"(?m)^(\s*)print\s+(?!\()(.+)$", r"\1print(\2)", code)
    return [new] if new != code else []


def _fix_indent(code, err):
    out = []
    expanded = code.expandtabs(4)
    if expanded != code:
        out.append(expanded)
    lines = expanded.split("\n")
    fixed, prev_indent, expect = [], 0, False
    for ln in lines:
        if not ln.strip():
            fixed.append(ln)
            continue
        indent = len(ln) - len(ln.lstrip())
        if expect and indent <= prev_indent:
            indent = prev_indent + 4
        elif not expect and indent > prev_indent:
            indent = prev_indent
        new = " " * indent + ln.lstrip()
        fixed.append(new)
        prev_indent = indent
        expect = new.rstrip().endswith(":")
    cand = "\n".join(fixed)
    if cand != code and cand not in out:
        out.append(cand)
    return out


def _defined_names(code):
    names = set(dir(builtins))
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return names
    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.ClassDef)):
            names.add(n.name)
        elif isinstance(n, ast.arg):
            names.add(n.arg)
        elif isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
            names.add(n.id)
        elif isinstance(n, (ast.Import, ast.ImportFrom)):
            for a in n.names:
                names.add((a.asname or a.name).split(".")[0])
    return names


def _missing_name(err):
    m = re.search(r"name '(\w+)' is not defined", (err or {}).get("message", ""))
    return m.group(1) if m else None


def _fix_name_typo(code, err):
    name = _missing_name(err)
    if not name:
        return []
    candidates = difflib.get_close_matches(name, sorted(_defined_names(code) - {name}), n=3, cutoff=0.6)
    return [re.sub(r"(?<![\w.])" + re.escape(name) + r"(?!\w)", c, code) for c in candidates]


def _fix_name_import(code, err):
    name = _missing_name(err)
    if not name:
        return []
    if name in sandbox.ALLOWED_MODULES:
        return [f"import {name}\n" + code]
    if name in KNOWN_IMPORTS:
        return [f"from {KNOWN_IMPORTS[name]} import {name}\n" + code]
    return []


class _StrWrap(ast.NodeTransformer):
    def __init__(self, line):
        self.line, self.changed = line, False

    def visit_BinOp(self, node):
        self.generic_visit(node)
        if isinstance(node.op, ast.Add) and getattr(node, "lineno", None) == self.line:
            def is_str(n):
                return (isinstance(n, ast.Constant) and isinstance(n.value, str)) or isinstance(n, ast.JoinedStr)
            if is_str(node.left) and not is_str(node.right):
                node.right = ast.Call(ast.Name("str", ast.Load()), [node.right], [])
                self.changed = True
            elif is_str(node.right) and not is_str(node.left):
                node.left = ast.Call(ast.Name("str", ast.Load()), [node.left], [])
                self.changed = True
        return node


def _fix_str_concat(code, err):
    if "concatenate" not in (err or {}).get("message", "") or not err.get("line"):
        return []
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return []
    t = _StrWrap(err["line"])
    tree = t.visit(tree)
    return [ast.unparse(ast.fix_missing_locations(tree)) + "\n"] if t.changed else []


_SWAP_CMP = {ast.Lt: ast.LtE, ast.LtE: ast.Lt, ast.Gt: ast.GtE, ast.GtE: ast.Gt, ast.Eq: ast.NotEq, ast.NotEq: ast.Eq}
_SWAP_BIN = {ast.Add: ast.Sub, ast.Sub: ast.Add, ast.Mult: ast.Add, ast.FloorDiv: ast.Div, ast.Div: ast.FloorDiv}


def _mutants(code, focus_line=None):
    """Mutações de um ponto (limites de range, comparadores, ±1 em constantes, operadores)."""
    try:
        base = ast.parse(code)
    except SyntaxError:
        return []
    sites = []
    for node in ast.walk(base):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "range" and node.args:
            for ai in range(len(node.args)):
                for d in (1, -1):
                    sites.append(("range", node, ai, d))
        elif isinstance(node, ast.Compare) and len(node.ops) == 1 and type(node.ops[0]) in _SWAP_CMP:
            sites.append(("cmp", node, 0, 0))
        elif isinstance(node, ast.BinOp) and type(node.op) in _SWAP_BIN:
            sites.append(("binop", node, 0, 0))
        elif isinstance(node, ast.Constant) and isinstance(node.value, int) and not isinstance(node.value, bool) and abs(node.value) <= 100:
            for d in (1, -1):
                sites.append(("const", node, 0, d))
        elif isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Call) and getattr(node.slice.func, "id", "") == "len":
            sites.append(("len_index", node, 0, -1))
    if focus_line:
        sites.sort(key=lambda s: abs(getattr(s[1], "lineno", 0) - focus_line))
    out, seen = [], {code}
    for kind, node, ai, d in sites:
        tree = ast.parse(code)
        target = next(
            (n for n in ast.walk(tree)
             if type(n) is type(node) and getattr(n, "lineno", None) == node.lineno
             and getattr(n, "col_offset", None) == node.col_offset),
            None,
        )
        if target is None:
            continue
        if kind == "range":
            arg = target.args[ai]
            target.args[ai] = ast.BinOp(arg, ast.Add() if d > 0 else ast.Sub(), ast.Constant(1))
            label = f"range: argumento {ai + 1} {'+1' if d > 0 else '-1'} (linha {node.lineno})"
        elif kind == "cmp":
            target.ops[0] = _SWAP_CMP[type(target.ops[0])]()
            label = f"comparador trocado (linha {node.lineno})"
        elif kind == "binop":
            target.op = _SWAP_BIN[type(target.op)]()
            label = f"operador trocado (linha {node.lineno})"
        elif kind == "const":
            target.value = target.value + d
            label = f"constante {node.value}→{node.value + d} (linha {node.lineno})"
        else:
            target.slice = ast.BinOp(target.slice, ast.Sub(), ast.Constant(1))
            label = f"índice len(...)-1 (linha {node.lineno})"
        new = ast.unparse(ast.fix_missing_locations(tree)) + "\n"
        if new not in seen:
            seen.add(new)
            out.append((label, new))
    return out


STRATEGIES = {
    "SyntaxError": [("dois_pontos", _fix_colons), ("parenteses", _fix_parens), ("print_py2", _fix_print), ("indentacao", _fix_indent)],
    "IndentationError": [("indentacao", _fix_indent), ("dois_pontos", _fix_colons)],
    "TabError": [("indentacao", _fix_indent)],
    "NameError": [("import_faltando", _fix_name_import), ("nome_parecido", _fix_name_typo)],
    "TypeError": [("converter_str", _fix_str_concat)],
}
MUTATION_ERRORS = {"AssertionError", "IndexError", "Timeout", "ZeroDivisionError", "RecursionError", "TypeError", "KeyError"}


def strategy_score(error_type, strategy):
    r = db.row("SELECT successes, failures FROM lab_strategies WHERE error_type=? AND strategy=?", (error_type, strategy))
    s, f = (r["successes"], r["failures"]) if r else (0, 0)
    return (s + 1) / (s + f + 2)


def learn_strategy(error_type, strategy, success):
    col = "successes" if success else "failures"
    db.run(
        f"INSERT INTO lab_strategies(error_type,strategy,{col}) VALUES(?,?,1) "
        f"ON CONFLICT(error_type,strategy) DO UPDATE SET {col}={col}+1",
        (error_type, strategy),
    )


def candidates_for(code, result):
    """Lista ordenada de (estratégia, rótulo, código) — as que já funcionaram vêm primeiro."""
    _, _, etype, err = summarize(result)
    if not etype:
        return etype, []
    cands = []
    for name, fn in STRATEGIES.get(etype, []):
        try:
            for new in fn(code, err or {}):
                if new and new != code:
                    cands.append((name, name.replace("_", " "), new))
        except Exception:
            continue
    if etype in MUTATION_ERRORS:
        for label, new in _mutants(code, (err or {}).get("line")):
            cands.append(("mutacao", label, new))
    order = {name: strategy_score(etype, name) for name, _, _ in cands}
    cands.sort(key=lambda c: -order[c[0]])  # sort estável: mantém a ordem original nos empates
    return etype, cands[:MAX_CANDIDATES]


# ---------------------------------------------------------------- execução + reparo

def _score(result):
    """Ordem de qualidade: carregou > mais testes passando > sem erro > erro de sintaxe mais adiante."""
    passed, total, etype, err = summarize(result)
    loaded = 1 if result.get("loaded") else 0
    syntax_progress = (err or {}).get("line") or 0 if etype in ("SyntaxError", "IndentationError", "TabError") else 0
    return (loaded, passed, -1 if etype else 0, syntax_progress)


def signature(spec_or_code, tests):
    tests_n = sandbox.normalize_tests(tests)
    body = json.dumps([text.norm(spec_or_code or ""), [t.get("code") or t.get("name") for t in tests_n]], ensure_ascii=False)
    return hashlib.sha1(body.encode("utf-8")).hexdigest()[:16]


def run_and_repair(code, tests, repair=True, max_rounds=MAX_ROUNDS):
    """Executa; se falhar, tenta corrigir em até `max_rounds` rodadas. Retorna o relatório."""
    tests = sandbox.normalize_tests(tests)
    attempts = []
    current = code
    result = sandbox.run(current, tests)
    diag = diagnose(result)
    attempts.append({"round": 0, "strategy": "original", "label": "código original", "diagnosis": diag,
                     "passed": diag.get("passed", len(tests)), "total": len(tests), "ms": result.get("duration_ms", 0)})
    fixed_by = []
    if result.get("sandbox_status") == "bloqueado":
        return {"result": result, "code": current, "attempts": attempts, "fixed_by": [], "diagnosis": diag}
    for rnd in range(1, (max_rounds if repair else 0) + 1):
        if not diag["type"]:
            break
        etype, cands = candidates_for(current, result)
        if not cands:
            break
        batch = sandbox.run_batch([c[2] for c in cands], tests, timeout=8.0, budget=0.5, stop_on_success=True)
        if batch["status"] != "ok":
            # um candidato travou o lote: avalia individualmente os primeiros
            results = [sandbox.run(c[2], tests, timeout=3.0, budget=0.5) for c in cands[:10]]
        else:
            results = batch["results"]
        base = _score(result)
        best_i, best_score = None, base
        for i, r in enumerate(results):
            sc = _score(r)
            if sc > best_score:
                best_i, best_score = i, sc
        tried = {c[0] for c in cands[: len(results)]}
        if best_i is None:
            for name in tried:
                learn_strategy(etype, name, False)
            attempts.append({"round": rnd, "strategy": "nenhuma", "label": f"{len(results)} correção(ões) testada(s) sem melhora",
                             "diagnosis": diag, "passed": diag.get("passed", 0), "total": len(tests), "ms": batch.get("duration_ms", 0)})
            break
        name, label, new_code = cands[best_i]
        learn_strategy(etype, name, True)
        for other in tried - {name}:
            learn_strategy(etype, other, False)
        current = new_code
        result = results[best_i]
        result.setdefault("duration_ms", batch.get("duration_ms", 0))
        diag = diagnose(result)
        fixed_by.append({"error": etype, "strategy": name, "label": label})
        attempts.append({"round": rnd, "strategy": name, "label": label, "fixed_error": etype, "diagnosis": diag,
                         "passed": diag.get("passed", 0), "total": len(tests), "candidates": len(results),
                         "ms": batch.get("duration_ms", 0)})
    return {"result": result, "code": current, "attempts": attempts, "fixed_by": fixed_by, "diagnosis": diag}


def experiment(code, tests=None, title="", origin="usuario", spec=None, topic=None, repair=True, key=None):
    """Experimento completo: executa, corrige, registra no banco e na memória."""
    start = time.perf_counter()
    tests_n = sandbox.normalize_tests(tests)
    with oplog.timed("laboratorio", "experimento") as op:
        rep = run_and_repair(code, tests_n, repair=repair)
        res, diag = rep["result"], rep["diagnosis"]
        passed, total, etype, _ = summarize(res)
        if res.get("sandbox_status") == "bloqueado":
            status = "bloqueado"
        elif not etype:
            status = "corrigido" if rep["fixed_by"] else "sucesso"
        elif etype == "AssertionError" or (res.get("loaded") and total):
            status = "falha"
        else:
            status = "erro"
        if status in ("sucesso", "corrigido") and total == 0:
            status = "executado"
        ms = int((time.perf_counter() - start) * 1000)
        title = title or (spec and text.clip(spec, 80)) or _title_from_code(code)
        sig = signature(key or spec or code, tests_n)
        eid = db.run(
            "INSERT INTO experiments(title,origin,spec,code,tests,status,passed,total,attempts,final_code,error,duration_ms,signature,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (title, origin, spec, code, json.dumps(tests_n, ensure_ascii=False), status, passed, total,
             json.dumps(rep["attempts"], ensure_ascii=False, default=str), rep["code"],
             diag["explanation"] if etype else None, ms, sig, db.stamp()),
        ).lastrowid
        learned = _learn(eid, title, topic, rep, status, passed, total, sig, spec)
        op.summary = f"#{eid} {title}: {status} ({passed}/{total} testes)" + (
            f", corrigido por {', '.join(f['strategy'] for f in rep['fixed_by'])}" if rep["fixed_by"] else "")
        op.ref_id = eid
        op.status = "ok" if status in ("sucesso", "corrigido", "executado") else "falha"
    return {
        "id": eid, "title": title, "status": status, "passed": passed, "total": total,
        "code": code, "final_code": rep["code"], "tests": tests_n, "attempts": rep["attempts"],
        "fixed_by": rep["fixed_by"], "diagnosis": diag, "stdout": res.get("stdout", ""),
        "test_results": res.get("tests", []), "limits": res.get("limits"), "violations": res.get("violations", []),
        "duration_ms": ms, "signature": sig, "learned": learned,
    }


def _title_from_code(code):
    m = re.search(r"def\s+(\w+)", code or "")
    return f"função {m.group(1)}" if m else "experimento"


def _learn(eid, title, topic, rep, status, passed, total, sig, spec):
    """Registra a experiência na memória associativa para uso futuro."""
    ok = status in ("sucesso", "corrigido")
    concept = topic or (spec and _topic_of(spec)) or title
    content = f"{'Validado' if ok else 'Falhou'} no laboratório ({passed}/{total} testes)"
    if rep["fixed_by"]:
        content += "; correções: " + "; ".join(f"{f['error']}→{f['label']}" for f in rep["fixed_by"])
    if not ok and rep["diagnosis"].get("explanation"):
        content += ". " + rep["diagnosis"]["explanation"]
    exp_id = memory.store_experience(
        "experimento", concept, content, "laboratorio", outcome="sucesso" if ok else "falha",
        data={"experiment_id": eid, "code": rep["code"] if ok else None, "spec": spec},
        signature=f"lab:{sig}",
    )
    learned = {"experience_id": exp_id, "strategies": [f["strategy"] for f in rep["fixed_by"]]}
    for f in rep["fixed_by"]:
        memory.store_experience(
            "correcao", f"erro {f['error']}", f"A correção '{f['label']}' resolveu {f['error']} em '{title}'.",
            "laboratorio", outcome="sucesso", signature=f"fix:{f['error']}:{f['strategy']}",
        )
    return learned


def _topic_of(spec):
    t = find_template(spec)
    return t["id"] if t else text.clip(spec, 60)


def spec_key(spec):
    """Chave estável da especificação: o modelo reconhecido ou os exemplos normalizados."""
    name, examples = synth.parse_examples(spec or "")
    if examples:
        return "ex:" + json.dumps([name, [[list(a), o] for a, o in examples]], ensure_ascii=False, default=repr)
    t = find_template(spec or "")
    return "tpl:" + t["id"] if t else text.norm(spec or "")


def recall_validated(spec, tests=None):
    """Código já validado anteriormente para a mesma especificação (aprendizado)."""
    sig = signature(spec_key(spec), tests or [])
    r = db.row(
        "SELECT * FROM experiments WHERE signature=? AND status IN ('sucesso','corrigido') ORDER BY id DESC LIMIT 1", (sig,)
    )
    if r or tests is not None:
        return r
    t = find_template(spec)
    if t:
        return recall_validated(spec, t["tests"])
    name, examples = synth.parse_examples(spec or "")
    if examples:
        return recall_validated(spec, [{"kind": "call", "call": name, "args": list(a), "expect": o} for a, o in examples])
    return None


def create(spec):
    """Cria código a partir de uma descrição/exemplos e valida no laboratório."""
    spec = (spec or "").strip()
    with oplog.timed("laboratorio", "criar_codigo") as op:
        name, examples = synth.parse_examples(spec)
        if examples:
            tests = [{"kind": "call", "call": name, "args": list(a), "expect": out} for a, out in examples]
            prior = recall_validated(spec, tests)
            if prior:
                op.summary = f"reutilizado código validado #{prior['id']}"
                return _reuse(prior, spec, tests)
            found = synth.synthesize(examples)
            if not found:
                op.summary, op.status = f"síntese sem solução para {len(examples)} exemplo(s)", "falha"
                return {"ok": False, "method": "sintese", "reason":
                        f"Não encontrei uma expressão que satisfaça os {len(examples)} exemplos dentro do limite de busca. "
                        "Tente mais exemplos ou envie um código para eu testar."}
            code = synth.to_code(found, name)
            op.summary = f"síntese: {name} = {found['expression']} ({found['explored']} programas explorados)"
            res = experiment(code, tests, title=f"{name} por exemplos", origin="sintese", spec=spec, topic=name, key=spec_key(spec))
            res.update(ok=True, method="sintese", synthesis=found)
            return res
        t = find_template(spec)
        if t:
            prior = recall_validated(spec, t["tests"])
            if prior:
                op.summary = f"reutilizado código validado #{prior['id']}"
                return _reuse(prior, spec, t["tests"])
            op.summary = f"modelo '{t['id']}'"
            res = experiment(t["code"], t["tests"], title=t["name"], origin="modelo", spec=spec, topic=t["id"], key=spec_key(spec))
            res.update(ok=True, method="modelo", template=t["id"])
            return res
        op.summary, op.status = "especificação não reconhecida", "falha"
        return {"ok": False, "method": None, "reason":
                "Não reconheci a especificação. Dê exemplos (ex.: crie uma função f(2)=4, f(3)=9) "
                "ou peça um modelo conhecido: " + ", ".join(t["id"] for t in TEMPLATES) + "."}


def _reuse(prior, spec, tests):
    topic = _topic_of(spec) if find_template(spec) else prior["title"]
    res = experiment(prior["final_code"] or prior["code"], tests, title=prior["title"], origin="memoria", spec=spec,
                     topic=topic, key=spec_key(spec))
    res.update(ok=True, method="memoria", reused_from=prior["id"])
    return res


def list_experiments(limit=30):
    out = db.rows("SELECT * FROM experiments ORDER BY id DESC LIMIT ?", (limit,))
    for r in out:
        r["tests"] = json.loads(r["tests"]) if r.get("tests") else []
        r["attempts"] = json.loads(r["attempts"]) if r.get("attempts") else []
    return out


def strategies():
    return db.rows("SELECT * FROM lab_strategies ORDER BY successes DESC, failures ASC")


def render(res):
    if not res.get("ok", True) and res.get("reason"):
        return res["reason"]
    lines = []
    method = {"sintese": "Síntese por exemplos", "modelo": "Modelo verificado", "memoria": "Código validado reaproveitado da memória"}.get(res.get("method"))
    if method:
        extra = f": {res['synthesis']['expression']} ({res['synthesis']['explored']} programas explorados)" if res.get("synthesis") else ""
        lines.append(method + extra)
    label = {"sucesso": "✅ sucesso", "corrigido": "🛠️ corrigido automaticamente", "falha": "❌ testes falharam",
             "erro": "⚠️ erro", "bloqueado": "⛔ bloqueado por segurança", "executado": "▶️ executado (sem testes)"}[res["status"]]
    lines.append(f"Experimento #{res['id']} — {res['title']}: {label} · {res['passed']}/{res['total']} testes · {res['duration_ms']} ms")
    for f in res.get("fixed_by", []):
        lines.append(f"  • corrigi {f['error']}: {f['label']}")
    if res["status"] not in ("sucesso", "corrigido", "executado"):
        lines.append("  Diagnóstico: " + res["diagnosis"]["explanation"])
    for t in res.get("test_results", [])[:8]:
        mark = "✓" if t.get("passed") else "✗"
        detail = "" if t.get("passed") else (f" (obtido {t.get('got')}, esperado {t.get('expected')})" if t.get("got") is not None else
                                                f" ({(t.get('error') or {}).get('type', '')})")
        lines.append(f"  {mark} {t['name']}{detail}")
    if res.get("final_code") and res["final_code"] != res["code"] or res.get("method") in ("sintese", "modelo", "memoria"):
        lines.append("Código final:\n" + res["final_code"].rstrip())
    if res.get("stdout"):
        lines.append("Saída:\n" + text.clip(res["stdout"], 400))
    return "\n".join(lines)
