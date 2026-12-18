import pytest

from topy import db, lab, sandbox, synth


# ---------------------------------------------------------------- sandbox / segurança

def test_sandbox_runs_code_and_tests():
    r = sandbox.run("def dobro(x):\n    print('ok')\n    return x * 2\n", ["dobro(2) == 4", "assert dobro(3) == 7"])
    assert r["loaded"] and r["sandbox_status"] == "ok"
    assert [t["passed"] for t in r["tests"]] == [True, False]
    assert r["tests"][1]["got"] == "6" and r["tests"][1]["expected"] == "7"
    assert r["stdout"].startswith("ok\nok\n")


@pytest.mark.parametrize("code", [
    "import os\nos.system('echo hacked')",
    "import subprocess",
    "import socket",
    "x = (1).__class__.__base__.__subclasses__()",
    "f = open('arquivo.txt', 'w')",
    "eval('1+1')",
    "import random\nrandom._os.system('echo hacked')",
    "from random import _os",
    "getattr(print, '__globals__')",
])
def test_static_policy_blocks_dangerous_code(code):
    r = sandbox.run(code)
    assert r["sandbox_status"] == "bloqueado" and r["violations"]
    assert not r["loaded"]


def test_audit_hook_blocks_even_if_static_check_is_bypassed(monkeypatch, tmp_path):
    secret = tmp_path / "segredo.txt"
    secret.write_text("conteudo privado", encoding="utf-8")
    monkeypatch.setattr(sandbox, "check_code", lambda code: [])
    cases = {
        "import random\nrandom._os.system('echo hacked')": "PermissionError",
        "import random\nrandom._os.listdir('.')": "PermissionError",
        f"import random\nrandom._os.open({str(secret)!r}, 0)": "PermissionError",
        "import os": "ImportError",
    }
    for code, expected in cases.items():
        r = sandbox.run(code)
        assert not r["loaded"], code
        assert r["error"]["type"] == expected, (code, r["error"])


def test_infinite_loop_is_interrupted():
    r = sandbox.run("def f():\n    while True:\n        pass\n", ["f() == 1"], budget=0.5)
    assert r["tests"][0]["error"]["type"] == "Timeout"
    r = sandbox.run("import time\nwhile True:\n    time.sleep(0.05)\n", timeout=1.5)
    assert r["error"]["type"] == "Timeout"


def test_memory_bomb_is_contained():
    r = sandbox.run("x = [0] * (10 ** 10)\n", timeout=6)
    assert not r["loaded"]
    assert r["error"]["type"] in {"MemoryError", "Limite", "Timeout", "OverflowError"}


def test_syntax_error_reports_line():
    r = sandbox.run("x = 1\ndef f(:\n    pass\n")
    assert r["error"]["type"] == "SyntaxError" and r["error"]["line"] == 2


# ---------------------------------------------------------------- correção automática

@pytest.mark.parametrize("code,tests,error", [
    ("def soma(n):\n    t = 0\n    for i in range(n):\n        t += i\n    return t\n", ["soma(3) == 6", "soma(1) == 1"], "AssertionError"),
    ("def f(x)\n    return x + 1\n", ["f(1) == 2"], "SyntaxError"),
    ("def f(x):\n    return sqrt(x)\n", ["f(9) == 3"], "NameError"),
    ("def g(n):\n    totl = 0\n    for i in range(n):\n        totl += i\n    return total\n", ["g(3) == 3"], "NameError"),
    ("def f(x):\n    return 'valor: ' + x\n", ["f(2) == 'valor: 2'"], "TypeError"),
    ("def ultimo(xs):\n    return xs[len(xs)]\n", ["ultimo([1, 2, 3]) == 3"], "IndexError"),
    ("def f(x):\n    if x > 0\n        print(x\n    return x\n", ["f(1) == 1"], "SyntaxError"),
])
def test_experiment_identifies_and_fixes_errors(env, code, tests, error):
    r = lab.experiment(code, tests)
    assert r["status"] == "corrigido", r["attempts"]
    assert r["passed"] == r["total"] == len(tests)
    assert r["fixed_by"][0]["error"] == error
    assert r["final_code"] != code
    assert r["attempts"][-1]["passed"] == len(tests)
    row = db.row("SELECT * FROM experiments WHERE id=?", (r["id"],))
    assert row["status"] == "corrigido" and row["final_code"] == r["final_code"]


def test_unfixable_failure_is_reported_honestly(env):
    r = lab.experiment("def f(x):\n    return 42\n", ["f(1) == 'abc'"])
    assert r["status"] == "falha"
    assert r["diagnosis"]["type"] == "AssertionError"
    assert "esperado" in lab.render(r)


def test_blocked_experiment_is_recorded(env):
    r = lab.experiment("import os\nos.remove('x')\n", ["True"])
    assert r["status"] == "bloqueado" and r["violations"]


def test_strategies_are_learned_and_prioritized(env):
    lab.experiment("def f(x):\n    return sqrt(x)\n", ["f(4) == 2"])
    assert lab.strategy_score("NameError", "import_faltando") > 0.5
    lab.learn_strategy("NameError", "nome_parecido", False)
    lab.learn_strategy("NameError", "nome_parecido", False)
    _, cands = lab.candidates_for("def f(x):\n    return sqrt(x)\n", {"loaded": False, "tests": [],
                                  "error": {"type": "NameError", "message": "name 'sqrt' is not defined", "line": 2}})
    assert cands[0][0] == "import_faltando"


# ---------------------------------------------------------------- criação de código

def test_parse_examples_and_synthesis():
    name, ex = synth.parse_examples('crie f(1)=1, f(2)=4, f(3)=9 e f(5)=25')
    assert name == "f" and ex == [((1,), 1), ((2,), 4), ((3,), 9), ((5,), 25)]
    cases = {
        "f(1)=1, f(2)=4, f(3)=9": "x * x",
        'f("abc")="cba", f("ab")="ba"': "x[::-1]",
        "f([1,2,3])=6, f([5])=5, f([])=0": "sum(x)",
        "f(3,4)=7, f(10,2)=12": "x + y",
        'f("ana")=True, f("bola")=False': "x == x[::-1]",
    }
    for spec, expected in cases.items():
        res = synth.synthesize(synth.parse_examples(spec)[1])
        assert res and res["expression"] == expected, (spec, res)
    assert synth.synthesize([((1,), "a"), ((1,), "b")]) is None  # exemplos incoerentes


def test_create_from_examples_validates_in_sandbox(env):
    r = lab.create("crie uma função f(2)=5, f(3)=7, f(10)=21")
    assert r["ok"] and r["method"] == "sintese" and r["status"] == "sucesso"
    assert r["passed"] == 3
    assert "def f(x):" in r["final_code"]


def test_create_from_template_and_reuse_from_memory(env):
    first = lab.create("crie uma função que calcule o fatorial")
    assert first["method"] == "modelo" and first["status"] == "sucesso" and first["total"] >= 4
    again = lab.create("implemente o fatorial de n")
    assert again["method"] == "memoria" and again["reused_from"] == first["id"]
    exp = db.row("SELECT * FROM experiences WHERE origin='laboratorio' AND kind='experimento' AND topic='fatorial'")
    assert exp and exp["successes"] >= 2 and exp["reliability"] > 0.9


def test_create_unknown_spec_explains(env):
    r = lab.create("faça algo indefinido")
    assert r["ok"] is False and "exemplos" in r["reason"]


def test_all_templates_pass_their_own_tests():
    batch = sandbox.run_batch([t["code"] for t in lab.TEMPLATES[:1]], lab.TEMPLATES[0]["tests"])
    assert batch["status"] == "ok"
    for t in lab.TEMPLATES:
        r = sandbox.run(t["code"], t["tests"])
        assert r["loaded"] and all(x["passed"] for x in r["tests"]), t["id"]
