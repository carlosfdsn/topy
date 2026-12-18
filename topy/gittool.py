import os
import re
import shutil
import subprocess
from pathlib import Path

from . import ziptool

DOC_EXT = {".md", ".rst", ".txt"}
CONFIG_NAMES = {
    ".gitignore", "pyproject.toml", "uv.lock", "package.json", "package-lock.json", "yarn.lock",
    "requirements.txt", "dockerfile", "docker-compose.yml", "makefile", ".editorconfig",
}
FIX_WORDS = re.compile(r"\b(fix|bug|corrig\w*|erro|error|exception|crash|typo|hotfix)\b", re.I)


class GitError(Exception):
    pass


def _git(path, *args, timeout=30):
    if not shutil.which("git"):
        raise GitError("git não está instalado.")
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    p = subprocess.run(
        ["git", *args], cwd=str(path), capture_output=True, text=True, timeout=timeout, env=env
    )
    return p.returncode, p.stdout, p.stderr


def is_repo(path):
    return (Path(path) / ".git").exists()


def _mask_url(url):
    return re.sub(r"://[^/@\s]+@", "://***@", url)


def remotes(path):
    code, out, _ = _git(path, "remote", "-v")
    found = {}
    if code == 0:
        for line in out.splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[0] not in found:
                found[parts[0]] = _mask_url(parts[1])
    return found


def changes(path):
    code, out, err = _git(path, "status", "--porcelain=v1", "-z", "-uall")
    if code != 0:
        raise GitError(err.strip() or "falha ao ler status")
    entries = out.split("\0")
    result, i = [], 0
    while i < len(entries):
        e = entries[i]
        i += 1
        if len(e) < 4:
            continue
        xy, name = e[:2], e[3:]
        if xy[0] in "RC":
            i += 1
        result.append((xy, name))
    return result


def status(path):
    if not is_repo(path):
        raise GitError("esta pasta não é um repositório git (sem .git).")
    code, branch, _ = _git(path, "branch", "--show-current")
    ahead = behind = 0
    upstream = False
    code, out, _ = _git(path, "rev-list", "--left-right", "--count", "@{upstream}...HEAD")
    if code == 0 and out.split():
        behind, ahead = (int(x) for x in out.split()[:2])
        upstream = True
    return {
        "branch": branch.strip() or "(detached)",
        "remotes": remotes(path),
        "changes": changes(path),
        "ahead": ahead,
        "behind": behind,
        "upstream": upstream,
    }


def _diff(path, *extra):
    code, out, _ = _git(path, "diff", "HEAD", *extra)
    if code == 0:
        return out
    _, a, _ = _git(path, "diff", *extra)
    _, b, _ = _git(path, "diff", "--cached", *extra)
    return a + b


def diff_text(path, max_chars=3500):
    if not is_repo(path):
        raise GitError("esta pasta não é um repositório git (sem .git).")
    stat = _diff(path, "--stat")
    body = _diff(path)
    untracked = [n for xy, n in changes(path) if xy == "??"]
    parts = []
    if stat.strip():
        parts.append(stat.strip())
    if untracked:
        parts.append("Não rastreados: " + ", ".join(untracked[:15]))
    if body.strip():
        parts.append(body[:max_chars] + ("\n…(truncado)" if len(body) > max_chars else ""))
    return "\n\n".join(parts) if parts else "Sem diferenças."


def _is_doc(name):
    return Path(name).suffix.lower() in DOC_EXT or name.startswith("docs/")


def _is_test(name):
    low = name.lower()
    return "/tests/" in "/" + low or Path(low).name.startswith("test_") or ".test." in low or ".spec." in low


def _is_config(name):
    return Path(name).name.lower() in CONFIG_NAMES or name.startswith(".github/")


def classify(files, diff):
    names = [n for _, n in files]
    if names and all(_is_doc(n) for n in names):
        return "docs"
    if names and all(_is_test(n) for n in names):
        return "test"
    if names and all(_is_config(n) for n in names):
        return "chore"
    code_files = [(xy, n) for xy, n in files if not (_is_doc(n) or _is_config(n))]
    new_code = [n for xy, n in code_files if "A" in xy or xy == "??"]
    added = [l for l in diff.splitlines() if l.startswith("+") and not l.startswith("+++")]
    removed = [l for l in diff.splitlines() if l.startswith("-") and not l.startswith("---")]
    fix_hits = sum(1 for l in added + removed if FIX_WORDS.search(l)) + sum(
        1 for n in names if FIX_WORDS.search(n)
    )
    if fix_hits and len(new_code) < max(1, len(code_files)):
        return "fix"
    if new_code or len(added) > 2 * max(len(removed), 1) and len(added) > 20:
        return "feat"
    if fix_hits:
        return "fix"
    return "chore"


def _scope(names):
    tops = {n.split("/")[0] for n in names if "/" in n}
    roots = [n for n in names if "/" not in n]
    if len(tops) == 1 and not roots:
        return tops.pop()
    return ""


def _target(names):
    short = [Path(n).name for n in names]
    if len(short) == 1:
        return short[0]
    if len(short) <= 3:
        return ", ".join(short[:-1]) + " e " + short[-1]
    return f"{len(short)} arquivos"


def _is_new(xy):
    return xy == "??" or "A" in xy


def _is_removed(xy):
    return "D" in xy


def _category(name):
    if _is_doc(name):
        return "documentação"
    if _is_test(name):
        return "testes"
    if _is_config(name):
        return "configuração"
    return "código"


def message_body(files, per_group=6):
    """Corpo do commit: arquivos agrupados por categoria, com marcas de novo/removido."""
    if len(files) < 2:
        return ""
    groups = {}
    for xy, name in files:
        mark = " (novo)" if _is_new(xy) else " (removido)" if _is_removed(xy) else ""
        groups.setdefault(_category(name), []).append(Path(name).name + mark)
    lines = []
    for label in ("código", "testes", "documentação", "configuração"):
        items = groups.get(label)
        if not items:
            continue
        shown = ", ".join(items[:per_group])
        extra = f" e mais {len(items) - per_group}" if len(items) > per_group else ""
        lines.append(f"- {label}: {shown}{extra}")
    return "\n".join(lines)


def _subject_desc(kind, files):
    names = [n for _, n in files]
    if all(_is_removed(xy) for xy, _ in files):
        return f"remove {_target(names)}"
    if kind == "docs":
        return f"atualiza documentação ({_target(names)})"
    if kind == "test":
        return f"atualiza testes ({_target(names)})"
    code = [(xy, n) for xy, n in files if _category(n) == "código"] or files
    code_names = [n for _, n in code]
    if kind == "feat":
        added = [n for xy, n in code if _is_new(xy)]
        return f"adiciona {_target(added)}" if added else f"amplia {_target(code_names)}"
    if kind == "fix":
        return f"corrige {_target(code_names)}"
    return f"atualiza {_target(names)}"


def suggest_message(path):
    st = status(path)
    files = st["changes"]
    if not files:
        raise GitError("não há mudanças pra commitar.")
    kind = classify(files, _diff(path))
    names = [n for _, n in files]
    scope = _scope(names)
    head = f"{kind}({scope})" if scope else kind
    subject = f"{head}: {_subject_desc(kind, files)}"
    body = message_body(files)
    return {
        "message": subject,
        "body": body,
        "full": f"{subject}\n\n{body}" if body else subject,
        "type": kind,
        "files": files,
        "status": st,
    }


def blocked_files(files):
    return [n for _, n in files if ziptool.is_env_file(Path(n).name)]


def commit(path, message, push=True):
    st = status(path)
    if not st["changes"]:
        raise GitError("não há mudanças pra commitar.")
    blocked = blocked_files(st["changes"])
    if blocked:
        raise GitError(
            "recusei: arquivos .env no commit (" + ", ".join(blocked) + "). Coloque no .gitignore."
        )
    code, _, err = _git(path, "add", "-A")
    if code != 0:
        raise GitError("git add falhou: " + err.strip())
    code, out, err = _git(path, "commit", "-m", message)
    if code != 0:
        raise GitError("git commit falhou: " + (err.strip() or out.strip()))
    _, short, _ = _git(path, "rev-parse", "--short", "HEAD")
    result = {"committed": True, "pushed": False, "push_output": "", "hash": short.strip()}
    if push:
        if not st["remotes"]:
            result["push_output"] = "sem remote configurado; commit ficou só local."
            return result
        remote = "origin" if "origin" in st["remotes"] else next(iter(st["remotes"]))
        args = ["push"] if st["upstream"] else ["push", "-u", remote, st["branch"]]
        code, out, err = _git(path, *args, timeout=90)
        result["pushed"] = code == 0
        result["push_output"] = (err.strip() or out.strip())[-400:]
    return result


def push(path):
    st = status(path)
    if not st["remotes"]:
        raise GitError("sem remote configurado.")
    remote = "origin" if "origin" in st["remotes"] else next(iter(st["remotes"]))
    args = ["push"] if st["upstream"] else ["push", "-u", remote, st["branch"]]
    code, out, err = _git(path, *args, timeout=90)
    if code != 0:
        raise GitError("git push falhou: " + (err.strip() or out.strip())[-300:])
    return (err.strip() or out.strip())[-300:] or "ok"


def status_text(name, st):
    lines = [f"Repositório {name} — branch {st['branch']}"]
    if st["remotes"]:
        lines.append("Remote: " + ", ".join(f"{k} → {v}" for k, v in st["remotes"].items()))
    else:
        lines.append("Sem remote configurado.")
    if st["upstream"] and (st["ahead"] or st["behind"]):
        lines.append(f"{st['ahead']} commit(s) à frente, {st['behind']} atrás do upstream.")
    if st["changes"]:
        lines.append(f"{len(st['changes'])} arquivo(s) com mudanças:")
        for xy, n in st["changes"][:15]:
            lines.append(f"  {xy.strip() or '?'}  {n}")
    else:
        lines.append("Árvore limpa.")
    return "\n".join(lines)


def dirty_repos(paths):
    out = []
    for name, p in paths:
        try:
            if is_repo(p):
                n = len(changes(p))
                if n:
                    out.append((name, n))
        except (GitError, subprocess.SubprocessError, OSError):
            continue
    return out
