"""Execução isolada de código Python para o Laboratório.

Camadas de proteção (defesa em profundidade):
1. Análise estática (AST) antes de executar: só importa módulos da lista permitida,
   bloqueia eval/exec/compile/__import__, atributos "dunder" perigosos e atributos
   privados de módulos (ex.: random._os).
2. Processo filho separado (`python -I -S -B`): sem variáveis de ambiente do usuário,
   sem site-packages, diretório de trabalho temporário e descartável, stdin fechado.
3. Dentro do filho, um *audit hook* (PEP 578, não removível) bloqueia rede, criação de
   processos, ctypes, alteração/remoção de arquivos e qualquer leitura/escrita fora da
   pasta temporária, além de imports fora da lista.
4. Limites: tempo total (o processo é morto), orçamento de tempo por teste, saída
   truncada; no Linux/macOS também CPU, memória e tamanho de arquivo via setrlimit;
   no Windows, Job Object com limite de memória e de processos.
"""

import ast
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

ALLOWED_MODULES = frozenset({
    "math", "cmath", "random", "itertools", "functools", "operator", "collections", "heapq",
    "bisect", "re", "string", "statistics", "fractions", "decimal", "json", "datetime",
    "typing", "dataclasses", "enum", "array", "copy", "textwrap", "unicodedata", "abc",
    "numbers", "time",
})
BLOCKED_CALLS = frozenset({
    "eval", "exec", "compile", "__import__", "globals", "locals", "vars", "breakpoint",
    "input", "help", "exit", "quit", "memoryview", "open",
})
BLOCKED_ATTRS = frozenset({
    "__subclasses__", "__globals__", "__builtins__", "__code__", "__closure__", "__bases__",
    "__base__", "__mro__", "__dict__", "__getattribute__", "__reduce__", "__reduce_ex__",
    "__loader__", "__spec__", "__import__", "__self__", "__func__", "__traceback__",
    "gi_frame", "gi_code", "cr_frame", "ag_frame", "f_globals", "f_locals", "f_back",
    "f_builtins", "tb_frame", "co_code", "__setattr__", "__delattr__",
})
OUTPUT_LIMIT = 20000
MARKER = "@@TOPY_RESULT@@"


class Violation(Exception):
    pass


def check_code(code):
    """Retorna a lista de violações estáticas (vazia = pode executar)."""
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return []  # erro de sintaxe é reportado pela execução, com linha e mensagem
    problems, modules = [], set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                top = a.name.split(".")[0]
                if top not in ALLOWED_MODULES:
                    problems.append(f"linha {node.lineno}: import de '{a.name}' não é permitido")
                modules.add(a.asname or top)
        elif isinstance(node, ast.ImportFrom):
            top = (node.module or "").split(".")[0]
            if node.level or top not in ALLOWED_MODULES:
                problems.append(f"linha {node.lineno}: import de '{node.module}' não é permitido")
            for a in node.names:
                if a.name.startswith("_") or a.name == "*":
                    problems.append(f"linha {node.lineno}: import de '{a.name}' não é permitido")
        elif isinstance(node, ast.Name) and node.id in BLOCKED_CALLS:
            problems.append(f"linha {node.lineno}: uso de '{node.id}' não é permitido")
        elif isinstance(node, ast.Attribute) and node.attr in BLOCKED_ATTRS:
            problems.append(f"linha {node.lineno}: acesso a '{node.attr}' não é permitido")
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in {"getattr", "setattr", "delattr", "hasattr"}:
            name = node.args[1] if len(node.args) > 1 else None
            if not (isinstance(name, ast.Constant) and isinstance(name.value, str) and not name.value.startswith("_")):
                problems.append(f"linha {node.lineno}: {node.func.id} só com nome literal público")
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and any(a in node.value for a in BLOCKED_ATTRS if a.startswith("__")):
            problems.append(f"linha {node.lineno}: texto com atributo interno bloqueado")
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id in modules
            and node.attr.startswith("_")
        ):
            problems.append(f"linha {node.lineno}: atributo privado de módulo '{node.value.id}.{node.attr}' não é permitido")
    seen, out = set(), []
    for p in problems:
        if p not in seen:
            seen.add(p)
            out.append(p)
    return out


# Código executado no processo filho. Só usa a biblioteca padrão.
RUNNER = r'''
import sys, os, io, json, time, traceback, builtins, ast
ALLOWED = set(json.loads(sys.argv[1]))
for _m in sorted(ALLOWED):
    try:
        __import__(_m)
    except Exception:
        pass
SANDBOX = os.path.realpath(os.getcwd())
MARKER = "@@TOPY_RESULT@@"
LIMIT = %(limit)d
BLOCKED = ("socket.", "subprocess.", "os.system", "os.exec", "os.posix_spawn", "os.spawn",
           "os.fork", "os.forkpty", "os.kill", "os.killpg", "os.startfile", "os.remove",
           "os.unlink", "os.rename", "os.replace", "os.rmdir", "os.removedirs", "os.mkdir",
           "os.makedirs", "os.chmod", "os.chown", "os.truncate", "os.symlink", "os.link",
           "os.listdir", "os.scandir", "os.chdir", "os.putenv", "os.unsetenv", "os.walk",
           "shutil.", "ctypes.", "winreg.", "urllib.", "http.", "ftplib.", "smtplib.",
           "webbrowser.", "glob.", "msvcrt.", "_winapi.", "pty.", "fcntl.", "mmap.",
           "sqlite3.", "socketserver.", "resource.", "signal.")
_WRITE = getattr(os, "O_WRONLY", 1) | getattr(os, "O_RDWR", 2) | getattr(os, "O_CREAT", 64) | getattr(os, "O_APPEND", 1024) | getattr(os, "O_TRUNC", 512)

def _make_hook():
    armed = [False]
    def hook(event, args):
        if not armed[0]:
            return
        if event == "open":
            path = args[0] if args else None
            if path is None or isinstance(path, int):
                return
            try:
                p = os.path.realpath(os.fsdecode(path))
            except Exception:
                raise PermissionError("caminho inválido no laboratório")
            if not (p == SANDBOX or p.startswith(SANDBOX + os.sep)):
                raise PermissionError("acesso a arquivo fora do laboratório bloqueado")
            return
        if event == "import":
            name = args[0] or ""
            if name.split(".")[0] not in ALLOWED and name not in sys.modules:
                raise ImportError("módulo não permitido no laboratório: " + name)
            return
        for b in BLOCKED:
            if event == b or event.startswith(b):
                raise PermissionError("operação bloqueada no laboratório: " + event)
    return hook, armed

_hook, _armed = _make_hook()
sys.addaudithook(_hook)


class _Out(io.StringIO):
    def write(self, s):
        room = LIMIT - self.tell()
        if room > 0:
            super().write(s[:room])
        return len(s)


class _Budget(BaseException):
    pass


def _safe_import(name, globals=None, locals=None, fromlist=(), level=0):
    if level or name.split(".")[0] not in ALLOWED:
        raise ImportError("módulo não permitido no laboratório: " + name)
    return __import__(name, globals, locals, fromlist, level)


SAFE = {k: v for k, v in vars(builtins).items() if k not in {
    "eval", "exec", "compile", "globals", "locals", "vars", "breakpoint", "input", "help",
    "exit", "quit", "memoryview", "open"}}
SAFE["__import__"] = _safe_import


def _tracer(deadline):
    def trace(frame, event, arg):
        if time.perf_counter() > deadline:
            raise _Budget()
        return trace
    return trace


def _user_line(tb_exc):
    line = None
    for fr in traceback.extract_tb(tb_exc.__traceback__):
        if fr.filename == "codigo.py":
            line = fr.lineno
    return line


def _err(e):
    if isinstance(e, _Budget):
        return {"type": "Timeout", "message": "tempo esgotado (laço infinito ou cálculo muito longo?)", "line": None}
    line = getattr(e, "lineno", None) if isinstance(e, SyntaxError) else _user_line(e)
    return {"type": type(e).__name__, "message": str(e)[:500], "line": line,
            "traceback": "".join(traceback.format_exception_only(type(e), e))[-800:]}


def _run_one(code, tests, budget):
    out = _Out()
    res = {"loaded": False, "error": None, "tests": [], "stdout": ""}
    ns = {"__builtins__": SAFE, "__name__": "__lab__"}
    old = sys.stdout, sys.stderr
    sys.stdout = sys.stderr = out
    try:
        try:
            compiled = compile(code, "codigo.py", "exec")
        except SyntaxError as e:
            res["error"] = _err(e)
            return res
        _armed[0] = True
        sys.settrace(_tracer(time.perf_counter() + budget))
        try:
            exec(compiled, ns)
            res["loaded"] = True
        except BaseException as e:
            res["error"] = _err(e)
        finally:
            sys.settrace(None)
        if res["loaded"]:
            for i, t in enumerate(tests):
                item = {"name": t.get("name") or ("teste %%d" %% (i + 1)), "passed": False}
                start = time.perf_counter()
                sys.settrace(_tracer(start + budget))
                try:
                    if t.get("kind") == "call":
                        got = ns[t["call"]](*t.get("args", []))
                        item["got"] = repr(got)[:200]
                        item["expected"] = repr(t.get("expect"))[:200]
                        item["passed"] = got == t.get("expect")
                    else:
                        exec(compile(t["code"], "teste.py", "exec"), ns)
                        item["passed"] = True
                except AssertionError as e:
                    item["error"] = {"type": "AssertionError", "message": str(e)[:300], "line": None}
                    try:
                        node = ast.parse(t["code"]).body[0]
                        if isinstance(node, ast.Assert) and isinstance(node.test, ast.Compare) and len(node.test.ops) == 1:
                            left = eval(compile(ast.Expression(node.test.left), "teste.py", "eval"), ns)
                            right = eval(compile(ast.Expression(node.test.comparators[0]), "teste.py", "eval"), ns)
                            item["got"], item["expected"] = repr(left)[:200], repr(right)[:200]
                    except BaseException:
                        pass
                except BaseException as e:
                    item["error"] = _err(e)
                finally:
                    sys.settrace(None)
                item["ms"] = round((time.perf_counter() - start) * 1000, 2)
                res["tests"].append(item)
    finally:
        _armed[0] = False
        sys.stdout, sys.stderr = old
        res["stdout"] = out.getvalue()
    return res


def main():
    _armed[0] = False
    with open("job.json", encoding="utf-8") as f:
        job = json.load(f)
    results = []
    for code in job["candidates"]:
        r = _run_one(code, job["tests"], job["budget"])
        results.append(r)
        if job.get("stop_on_success") and r["loaded"] and r["tests"] and all(t["passed"] for t in r["tests"]):
            break
    sys.__stdout__.write(MARKER + json.dumps({"results": results}, ensure_ascii=True, default=repr) + "\n")
    sys.__stdout__.flush()


main()
'''


def _posix_limits(cpu_s, mem_mb):
    def apply():
        import resource

        os.setsid()
        resource.setrlimit(resource.RLIMIT_CPU, (cpu_s, cpu_s + 1))
        try:
            resource.setrlimit(resource.RLIMIT_AS, (mem_mb * 1024 * 1024,) * 2)
        except (ValueError, OSError):
            pass
        resource.setrlimit(resource.RLIMIT_FSIZE, (2 * 1024 * 1024,) * 2)
        try:
            resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        except (ValueError, OSError):
            pass

    return apply


def _windows_job(proc, mem_mb):
    """Coloca o processo num Job Object com limite de memória, 1 processo e kill ao fechar.
    Devolve o handle (para fechar depois) ou None se não for possível."""
    try:
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)

        class IO_COUNTERS(ctypes.Structure):
            _fields_ = [(n, ctypes.c_ulonglong) for n in (
                "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

        class BASIC(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_longlong), ("PerJobUserTimeLimit", ctypes.c_longlong),
                ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD),
            ]

        class EXTENDED(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", BASIC), ("IoInfo", IO_COUNTERS),
                ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        k32.CreateJobObjectW.restype = wintypes.HANDLE
        job = k32.CreateJobObjectW(None, None)
        if not job:
            return None
        info = EXTENDED()
        info.BasicLimitInformation.LimitFlags = 0x100 | 0x2000 | 0x8  # memória | kill on close | nº processos
        info.BasicLimitInformation.ActiveProcessLimit = 1
        info.ProcessMemoryLimit = mem_mb * 1024 * 1024
        ok = k32.SetInformationJobObject(wintypes.HANDLE(job), 9, ctypes.byref(info), ctypes.sizeof(info))
        ok = ok and k32.AssignProcessToJobObject(wintypes.HANDLE(job), wintypes.HANDLE(int(proc._handle)))
        if not ok:
            k32.CloseHandle(wintypes.HANDLE(job))
            return None
        return (k32, job)
    except Exception:
        return None


def _env():
    env = {"LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"}
    if os.name == "nt":
        for k in ("SYSTEMROOT", "SystemRoot", "WINDIR"):
            if os.environ.get(k):
                env[k] = os.environ[k]
    else:
        env["PATH"] = "/usr/bin:/bin"
    return env


def normalize_tests(tests):
    """Aceita lista de dicts, lista de strings ('assert ...') ou um texto com várias linhas."""
    if not tests:
        return []
    if isinstance(tests, str):
        tests = [ln for ln in tests.splitlines() if ln.strip() and not ln.strip().startswith("#")]
    out = []
    for i, t in enumerate(tests):
        if isinstance(t, str):
            src = t.strip()
            if not src.startswith("assert"):
                src = "assert " + src
            out.append({"kind": "assert", "code": src, "name": src[7:][:80]})
        elif isinstance(t, dict):
            item = dict(t)
            item.setdefault("kind", "call" if "call" in item else "assert")
            if item["kind"] == "assert":
                item.setdefault("name", item.get("code", "")[7:][:80])
            else:
                args = ", ".join(repr(a) for a in item.get("args", []))
                item.setdefault("name", f"{item['call']}({args}) == {item.get('expect')!r}"[:80])
            out.append(item)
    return out


def check_tests(tests):
    problems = []
    for t in tests:
        if t.get("kind") == "assert":
            problems += [f"teste: {p}" for p in check_code(t.get("code", ""))]
            try:
                ast.parse(t.get("code", ""))
            except SyntaxError as e:
                problems.append(f"teste com sintaxe inválida: {t.get('code', '')[:60]} ({e.msg})")
    return problems


def run_batch(candidates, tests=None, timeout=6.0, budget=2.0, mem_mb=384, stop_on_success=False):
    """Executa uma ou mais versões de código no sandbox, com os mesmos testes.

    Retorna {"status": ok|timeout|bloqueado|falha_interna, "results": [...], "duration_ms", "limits"}.
    """
    tests = normalize_tests(tests)
    blocked = check_tests(tests)
    for c in candidates:
        blocked += check_code(c)
    if blocked:
        return {"status": "bloqueado", "violations": blocked[:20], "results": [], "duration_ms": 0}
    work = tempfile.mkdtemp(prefix="topy_lab_")
    limits = {"tempo_s": timeout, "orcamento_teste_s": budget, "memoria_mb": mem_mb, "isolamento": []}
    start = time.perf_counter()
    try:
        with open(os.path.join(work, "runner.py"), "w", encoding="utf-8") as f:
            f.write(RUNNER % {"limit": OUTPUT_LIMIT})
        with open(os.path.join(work, "job.json"), "w", encoding="utf-8") as f:
            json.dump({"candidates": list(candidates), "tests": tests, "budget": budget,
                       "stop_on_success": stop_on_success}, f, ensure_ascii=False)
        cmd = [sys.executable, "-I", "-S", "-B", "runner.py", json.dumps(sorted(ALLOWED_MODULES))]
        kwargs = dict(cwd=work, env=_env(), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                      stderr=subprocess.PIPE)
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            limits["isolamento"].append("processo separado + audit hook")
        else:
            kwargs["preexec_fn"] = _posix_limits(int(timeout) + 1, mem_mb)
            limits["isolamento"] += ["processo separado + audit hook", "setrlimit (CPU/memória/arquivo)", "sessão própria"]
        proc = subprocess.Popen(cmd, **kwargs)
        job = _windows_job(proc, mem_mb) if os.name == "nt" else None
        if os.name == "nt":
            limits["isolamento"].append("job object (memória/processos)" if job else "job object indisponível")
        try:
            out, err = proc.communicate(timeout=timeout)
            timed_out = False
        except subprocess.TimeoutExpired:
            _kill(proc)
            out, err = proc.communicate()
            timed_out = True
        finally:
            if job:
                try:
                    job[0].CloseHandle(job[1])
                except Exception:
                    pass
        elapsed = int((time.perf_counter() - start) * 1000)
        raw = out.decode("utf-8", errors="replace")
        if MARKER in raw:
            payload = json.loads(raw.rsplit(MARKER, 1)[1].strip().splitlines()[0])
            return {"status": "ok", "results": payload["results"], "duration_ms": elapsed, "limits": limits}
        if timed_out:
            return {"status": "timeout", "results": [], "duration_ms": elapsed, "limits": limits,
                    "message": f"execução interrompida após {timeout:.0f}s"}
        tail = err.decode("utf-8", errors="replace")[-600:]
        mem = "MemoryError" in tail or proc.returncode in (-9, 137) or (os.name != "nt" and proc.returncode == -24)
        return {"status": "falha_interna", "results": [], "duration_ms": elapsed, "limits": limits,
                "message": "limite de memória/CPU atingido" if mem else (tail.strip() or f"código de saída {proc.returncode}")}
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _kill(proc):
    try:
        if os.name == "nt":
            proc.kill()
        else:
            import signal

            os.killpg(proc.pid, signal.SIGKILL)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def run(code, tests=None, timeout=6.0, budget=2.0, mem_mb=384):
    """Executa um único código. Retorna o resultado já achatado."""
    batch = run_batch([code], tests, timeout=timeout, budget=budget, mem_mb=mem_mb)
    res = batch["results"][0] if batch["results"] else {"loaded": False, "error": None, "tests": [], "stdout": ""}
    if batch["status"] == "bloqueado":
        res["error"] = {"type": "Bloqueado", "message": "; ".join(batch["violations"]), "line": None}
    elif batch["status"] == "timeout":
        res["error"] = {"type": "Timeout", "message": batch.get("message", "tempo esgotado"), "line": None}
    elif batch["status"] == "falha_interna":
        res["error"] = {"type": "Limite", "message": batch.get("message", ""), "line": None}
    res["sandbox_status"] = batch["status"]
    res["duration_ms"] = batch.get("duration_ms", 0)
    res["limits"] = batch.get("limits")
    res["violations"] = batch.get("violations", [])
    return res
