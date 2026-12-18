import os
import shutil
import subprocess
import sys
from pathlib import Path


class ActionError(Exception):
    pass


def _gb(n):
    return f"{n / 1024**3:.1f} GB"


def disk_report(path=None):
    targets = [Path.home()]
    if path and Path(path) != Path.home():
        targets.append(Path(path))
    lines = []
    for t in targets:
        u = shutil.disk_usage(t)
        lines.append(
            f"{t}: {_gb(u.free)} livres de {_gb(u.total)} ({u.used * 100 // u.total}% usado)"
        )
    return "\n".join(lines)


def _safe_root(path):
    p = Path(path).resolve()
    if not p.is_dir():
        raise ActionError("a pasta não existe.")
    if p == Path(p.anchor) or p == Path.home() or len(p.parts) < 3:
        raise ActionError("por segurança, só limpo dentro de uma pasta de projeto.")
    return p


def find_pycache(root):
    root = _safe_root(root)
    found = []
    for dp, dn, _ in os.walk(root):
        dn[:] = [d for d in dn if d != ".git" and not os.path.islink(os.path.join(dp, d))]
        if "__pycache__" in dn:
            found.append(Path(dp) / "__pycache__")
            dn.remove("__pycache__")
    return found


def _dir_size(p):
    total = 0
    for dp, _, fn in os.walk(p):
        for f in fn:
            try:
                total += os.path.getsize(os.path.join(dp, f))
            except OSError:
                pass
    return total


def pycache_preview(root):
    dirs = find_pycache(root)
    return len(dirs), sum(_dir_size(d) for d in dirs)


def clean_pycache(root):
    dirs = find_pycache(root)
    size = sum(_dir_size(d) for d in dirs)
    for d in dirs:
        shutil.rmtree(d, ignore_errors=True)
    return len(dirs), size


def _spawn(cmd):
    subprocess.Popen(
        cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True
    )


def open_folder(path):
    p = Path(path)
    if not p.is_dir():
        raise ActionError("a pasta não existe.")
    if sys.platform.startswith("win"):
        os.startfile(str(p))
    elif sys.platform == "darwin":
        _spawn(["open", str(p)])
    else:
        if not shutil.which("xdg-open"):
            raise ActionError("xdg-open não encontrado neste sistema.")
        _spawn(["xdg-open", str(p)])


def open_vscode(path):
    p = Path(path)
    if not p.exists():
        raise ActionError("o caminho não existe.")
    exe = shutil.which("code")
    if not exe:
        raise ActionError("comando 'code' não encontrado no PATH.")
    _spawn([exe, str(p)])


def fmt_size(n):
    if n < 1024:
        return f"{n} B"
    if n < 1024**2:
        return f"{n / 1024:.1f} KB"
    return f"{n / 1024**2:.1f} MB"
