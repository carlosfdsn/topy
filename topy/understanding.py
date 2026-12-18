"""Conhecimento determinístico de alta confiança e raciocínio básico do Topy.

Este módulo não gera texto livre: oferece respostas curadas para conceitos comuns
 e operações aritméticas simples, deixando pesquisa/memória para os demais temas.
"""

import ast
import operator
import re

from . import text

# Definições pequenas, revisáveis e independentes de resultados de busca.
ENTRIES = {
    "blockchain": {
        "title": "Blockchain",
        "definition": (
            "Blockchain é um registro digital compartilhado em que transações são agrupadas em blocos "
            "conectados em sequência. A rede valida os registros por um mecanismo de consenso, e a "
            "criptografia ajuda a detectar alterações."
        ),
        "purpose": (
            "Ela permite que várias partes compartilhem e verifiquem um histórico de transações sem "
            "depender de um único administrador central. É usada em criptomoedas, rastreabilidade e "
            "registro de ativos digitais; nem todo problema precisa de blockchain."
        ),
        "example": (
            "Imagine uma cooperativa que registra a transferência de um produto. Cada participante "
            "autorizado consulta o mesmo histórico; quando uma nova transferência é validada, ela é "
            "acrescentada ao registro. Assim, fica mais difícil alterar o histórico sem que a rede perceba."
        ),
        "url": "https://pt.wikipedia.org/wiki/Blockchain",
    },
    "python": {
        "title": "Python",
        "definition": (
            "Python é uma linguagem de programação de alto nível e propósito geral, conhecida por uma "
            "sintaxe legível. É usada em automação, desenvolvimento web, análise de dados e inteligência artificial."
        ),
        "purpose": (
            "Python serve para automatizar tarefas, criar APIs e sites, processar dados, desenvolver "
            "scripts e construir aplicações. Sua sintaxe costuma ser acessível para quem está começando."
        ),
        "example": (
            "Um exemplo simples é automatizar a organização de arquivos: um script Python pode percorrer "
            "uma pasta e separar documentos por extensão, sem precisar mover cada arquivo manualmente."
        ),
        "url": "https://pt.wikipedia.org/wiki/Python",
    },
    "go": {
        "title": "Go",
        "definition": (
            "Go (também chamada Golang) é uma linguagem compilada, de tipagem estática, criada no Google. "
            "Ela prioriza simplicidade, compilação rápida e suporte integrado à concorrência."
        ),
        "purpose": (
            "Go é bastante usada em serviços de backend, APIs, ferramentas de infraestrutura, redes e "
            "programas que precisam lidar com muitas tarefas simultâneas."
        ),
        "example": (
            "Um exemplo é uma API que atende milhares de requisições. Go permite organizar operações "
            "concorrentes com goroutines e canais, mantendo o código relativamente simples."
        ),
        "url": "https://go.dev/",
    },
    "linguagem de programacao de alto nivel": {
        "title": "Linguagem de programação de alto nível",
        "definition": (
            "Uma linguagem de programação de alto nível oferece comandos e estruturas mais próximos da "
            "forma como pessoas descrevem problemas, escondendo muitos detalhes do processador e da memória."
        ),
        "purpose": (
            "Ela permite que o programador se concentre mais nas regras e na solução do problema do que "
            "nos detalhes elétricos e nas instruções de máquina. Python, Go, Java e C# são exemplos."
        ),
        "example": (
            "Em Python, `print('Olá')` pede diretamente para exibir uma mensagem. Em linguagem de máquina, "
            "seria necessário trabalhar com instruções e detalhes específicos do processador."
        ),
        "url": "https://pt.wikipedia.org/wiki/Linguagem_de_programa%C3%A7%C3%A3o_de_alto_n%C3%ADvel",
    },
    "inteligencia": {
        "title": "Inteligência",
        "definition": "Inteligência é a capacidade de aprender, compreender, raciocinar e adaptar-se para resolver problemas.",
        "url": "https://pt.wikipedia.org/wiki/Intelig%C3%AAncia",
    },
    "conhecimento": {
        "title": "Conhecimento",
        "definition": "Conhecimento é o conjunto de informações, compreensões e habilidades que uma pessoa adquire.",
        "url": "https://pt.wikipedia.org/wiki/Conhecimento",
    },
}

ALIASES = {
    "golang": "go",
    "cadeia de blocos": "blockchain",
    "linguagem de alto nivel": "linguagem de programacao de alto nivel",
    "linguagem de programacao alto nivel": "linguagem de programacao de alto nivel",
}


def key(term):
    value = text.norm(term).strip(" ?!.,;:")
    value = re.sub(r"^(?:o|a|os|as|um|uma)\s+", "", value)
    return ALIASES.get(value, value)


def entry(term):
    return ENTRIES.get(key(term))


def definition(term):
    item = entry(term)
    if not item:
        return None
    return item["title"], item["definition"], item.get("url")


def purpose(term):
    item = entry(term)
    return item.get("purpose") if item else None


def example(term):
    item = entry(term)
    return item.get("example") if item else None


_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.FloorDiv: operator.floordiv,
    ast.Div: operator.truediv,
    ast.Mod: operator.mod,
}


def _eval(node):
    if isinstance(node, ast.Expression):
        return _eval(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return node.value
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        value = _eval(node.operand)
        return value if isinstance(node.op, ast.UAdd) else -value
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        left, right = _eval(node.left), _eval(node.right)
        if abs(left) > 10**12 or abs(right) > 10**12:
            raise ValueError("número fora do limite")
        result = _OPS[type(node.op)](left, right)
        if abs(result) > 10**12:
            raise ValueError("resultado fora do limite")
        return result
    raise ValueError("expressão não permitida")


def calculate(message):
    """Resolve apenas contas explícitas ou problemas verbais simples com números."""
    raw = text.fold(message).strip()
    expression = re.search(r"(?<![\w.])-?\d+(?:[.,]\d+)?\s*(?:[+*/%]|-|\bdividido por\b|\bvezes\b)\s*-?\d+(?:[.,]\d+)?", raw)
    if expression:
        candidate = expression.group(0).replace(",", ".")
        candidate = re.sub(r"\bdividido por\b", "/", candidate)
        candidate = re.sub(r"\bvezes\b", "*", candidate)
    else:
        nums = re.findall(r"(?<!\w)\d+(?:[.,]\d+)?(?!\w)", raw)
        if len(nums) < 2:
            return None
        if not any(w in raw for w in ("mais", "ganho", "recebo", "junto", "somar", "menos", "perco", "tiro", "subtrair", "vezes", "multiplic")):
            return None
        a, b = (float(n.replace(",", ".")) for n in nums[:2])
        if any(w in raw for w in ("menos", "perco", "tiro", "subtrair")):
            candidate = f"{a}-{b}"
        elif "vezes" in raw or "multiplic" in raw:
            candidate = f"{a}*{b}"
        else:
            candidate = f"{a}+{b}"
    try:
        value = _eval(ast.parse(candidate, mode="eval"))
    except (SyntaxError, ValueError, ZeroDivisionError, OverflowError):
        return None
    rendered = str(int(value)) if isinstance(value, float) and value.is_integer() else str(value)
    return rendered
