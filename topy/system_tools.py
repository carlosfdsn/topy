"""Operações locais de sistema com dependências opcionais e escopo conservador."""
from __future__ import annotations

import csv
import io
import os
import platform
import secrets
import shutil
import signal
import string
import subprocess
import time
from pathlib import Path


class SystemToolError(Exception):
    pass


def _run(args: list[str], timeout: float = 4) -> str:
    try:
        p = subprocess.run(args, capture_output=True, text=True, errors="replace", timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise SystemToolError(f"não consegui consultar o sistema ({exc.__class__.__name__}).") from exc
    return p.stdout or ""


def _cpu_percent() -> float | None:
    system = platform.system()
    try:
        if system == "Windows":
            import ctypes
            from ctypes import wintypes
            class FILETIME(ctypes.Structure):
                _fields_ = [("low", wintypes.DWORD), ("high", wintypes.DWORD)]
                def value(self): return (self.high << 32) | self.low
            def sample():
                idle, kernel, user = FILETIME(), FILETIME(), FILETIME()
                if not ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
                    raise OSError("GetSystemTimes")
                return idle.value(), kernel.value() + user.value()
            a = sample(); time.sleep(.12); b = sample()
            total = b[1] - a[1]; idle = b[0] - a[0]
            return round(max(0.0, min(100.0, (total - idle) * 100 / total)), 1) if total else None
        if system == "Linux":
            def sample():
                with open("/proc/stat", encoding="ascii") as f:
                    vals = [int(x) for x in f.readline().split()[1:]]
                idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
                return idle, sum(vals)
            a = sample(); time.sleep(.12); b = sample()
            total, idle = b[1] - a[1], b[0] - a[0]
            return round(max(0.0, min(100.0, (total-idle)*100/total)), 1) if total else None
        out = _run(["ps", "-A", "-o", "%cpu"], 3)
        vals = [float(x) for x in out.splitlines()[1:] if x.strip().replace('.', '', 1).isdigit()]
        return round(min(100.0, sum(vals) / max(1, os.cpu_count() or 1)), 1) if vals else None
    except (OSError, ValueError, IndexError, AttributeError):
        return None


def _memory():
    system = platform.system()
    try:
        if system == "Windows":
            import ctypes
            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            s = MEMORYSTATUSEX(); s.dwLength = ctypes.sizeof(s)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s)):
                return s.ullTotalPhys, s.ullAvailPhys, s.dwMemoryLoad
        elif system == "Linux":
            vals = {}
            with open("/proc/meminfo", encoding="ascii") as f:
                for line in f:
                    k, v = line.split(":", 1)
                    if k in ("MemTotal", "MemAvailable"):
                        vals[k] = int(v.split()[0]) * 1024
            total, avail = vals.get("MemTotal", 0), vals.get("MemAvailable", 0)
            if total: return total, avail, round((total-avail)*100/total)
        elif system == "Darwin":
            total = int(_run(["sysctl", "-n", "hw.memsize"]).strip())
            page = int(_run(["pagesize"]).strip() or "4096")
            vm = _run(["vm_stat"])
            free = 0
            for line in vm.splitlines():
                if line.startswith(("Pages free:", "Pages inactive:", "Pages speculative:")):
                    free += int(line.split(":", 1)[1].strip().rstrip("."))
            avail = free * page
            if total: return total, avail, round((total-avail)*100/total)
    except (OSError, ValueError, IndexError, AttributeError):
        pass
    return None


def _uptime_seconds():
    system = platform.system()
    try:
        if system == "Windows":
            import ctypes
            return int(ctypes.windll.kernel32.GetTickCount64() / 1000)
        if system == "Linux":
            return int(float(Path("/proc/uptime").read_text().split()[0]))
        out = _run(["sysctl", "-n", "kern.boottime"])
        import re
        match = re.search(r"sec\s*=\s*(\d+)", out)
        if match: return max(0, int(time.time()) - int(match.group(1)))
    except (OSError, ValueError, IndexError, AttributeError):
        pass
    return None


def _duration(seconds):
    if seconds is None: return "indisponível"
    days, rem = divmod(seconds, 86400); hours, rem = divmod(rem, 3600); mins = rem // 60
    parts = []
    if days: parts.append(f"{days}d")
    parts.extend([f"{hours}h", f"{mins}min"])
    return " ".join(parts)


def pc_status():
    cpu = _cpu_percent(); mem = _memory()
    lines = [f"CPU: {cpu:.1f}% em uso" if cpu is not None else "CPU: leitura indisponível"]
    if mem:
        total, avail, used = mem
        lines.append(f"RAM: {used}% em uso ({(total-avail)/1024**3:.1f}/{total/1024**3:.1f} GB)")
    else: lines.append("RAM: leitura indisponível")
    lines.append(f"Ligado há: {_duration(_uptime_seconds())}")
    return "\n".join(lines)


def _process_name(pid: int) -> str:
    if platform.system() == "Windows":
        out = _run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"])
        try:
            row = next(csv.reader(io.StringIO(out)))
            return row[0] if len(row) > 1 and row[1].strip().isdigit() else ""
        except (StopIteration, csv.Error): return ""
    proc = Path(f"/proc/{pid}/comm")
    if proc.exists():
        try: return proc.read_text(errors="replace").strip()
        except OSError: pass
    out = _run(["ps", "-p", str(pid), "-o", "comm="])
    return out.strip().splitlines()[0] if out.strip() else ""


def _list_ports():
    system = platform.system()
    items = []
    if system == "Windows":
        out = _run(["netstat", "-ano", "-p", "tcp"])
        for line in out.splitlines():
            p = line.split()
            if len(p) >= 5 and p[0].upper().startswith("TCP") and p[3].upper() in {"LISTENING", "ESTABLISHED", "BOUND"}:
                local = p[1]; port = local.rsplit(":", 1)[-1].strip("[]")
                if port.isdigit():
                    pid = int(p[-1]); items.append({"port": int(port), "address": local, "state": p[3], "pid": pid, "process": _process_name(pid) or "desconhecido"})
    elif system == "Linux":
        try:
            out = _run(["ss", "-ltnp"])
            for line in out.splitlines()[1:]:
                p = line.split()
                if len(p) >= 5:
                    local = p[3]; port = local.rsplit(":", 1)[-1]
                    import re
                    pidm = re.search(r"pid=(\d+)", line); pid = int(pidm.group(1)) if pidm else None
                    if port.isdigit(): items.append({"port": int(port), "address": local, "state": p[0], "pid": pid, "process": _process_name(pid) if pid else "sem permissão/indisponível"})
        except SystemToolError:
            # Fallback sem ss: lê sockets TCP em escuta no procfs.
            import re
            inode_to_pid = {}
            for proc in Path("/proc").iterdir():
                if not proc.name.isdigit(): continue
                try:
                    for fd in (proc / "fd").iterdir():
                        target = os.readlink(fd)
                        m = re.fullmatch(r"socket:\[(\d+)\]", target)
                        if m: inode_to_pid[m.group(1)] = int(proc.name)
                except OSError: continue
            for table in (Path("/proc/net/tcp"), Path("/proc/net/tcp6")):
                try: lines = table.read_text().splitlines()[1:]
                except OSError: continue
                for line in lines:
                    cols = line.split()
                    if len(cols) < 10 or cols[3] != "0A": continue
                    try:
                        addr_hex, port_hex = cols[1].rsplit(":", 1); port = int(port_hex, 16)
                        inode = cols[9]; pid = inode_to_pid.get(inode)
                        address = f"{addr_hex}:{port}"
                        items.append({"port": port, "address": address, "state": "LISTEN", "pid": pid, "process": _process_name(pid) if pid else "sem permissão/indisponível"})
                    except (ValueError, IndexError): continue
    elif system == "Darwin":
        out = _run(["lsof", "-nP", "-iTCP", "-sTCP:LISTEN"])
        for line in out.splitlines()[1:]:
            p = line.split()
            if len(p) >= 9:
                import re
                m = re.search(r":(\d+)$", p[-1]); pid = int(p[1]) if p[1].isdigit() else None
                if m: items.append({"port": int(m.group(1)), "address": p[-1], "state": "LISTEN", "pid": pid, "process": p[0]})
    unique = {(x["port"], x["pid"], x["address"]): x for x in items}
    return sorted(unique.values(), key=lambda x: (x["port"], x["pid"] or 0))


def ports_report():
    items = _list_ports()
    if not items: return "Não encontrei portas TCP em escuta (ou não há permissão para listá-las)."
    lines = [f"Portas TCP locais ({len(items)} entrada(s)): "]
    for x in items[:80]:
        lines.append(f"• {x['address']} — {x['state']} — PID {x['pid'] or '?'} — {x['process']}")
    if len(items) > 80: lines.append(f"… e mais {len(items)-80} entrada(s).")
    return "\n".join(lines)


def find_process(target: str):
    target = target.strip()
    if not target: raise SystemToolError("informe uma porta ou o nome exato do processo.")
    if target.isdigit():
        port = int(target)
        if not 1 <= port <= 65535: raise SystemToolError("porta deve estar entre 1 e 65535.")
        matches = [x for x in _list_ports() if x["port"] == port and x["pid"]]
        pids = sorted({x["pid"] for x in matches})
        if not pids: raise SystemToolError(f"não encontrei processo associado à porta {port}.")
        if len(pids) > 1: raise SystemToolError(f"a porta {port} aparece associada a vários processos; use o nome/PID mostrado em 'portas'.")
        pid = pids[0]
    else:
        # Nome exato, nunca substring: evita encerrar processos parecidos por engano.
        if platform.system() == "Windows":
            out = _run(["tasklist", "/FO", "CSV", "/NH"])
            found = []
            for row in csv.reader(io.StringIO(out)):
                if len(row) >= 2 and row[1].isdigit() and row[0].casefold() == target.casefold(): found.append(int(row[1]))
        else:
            out = _run(["ps", "-A", "-o", "pid=,comm="])
            found = []
            for line in out.splitlines():
                p = line.strip().split(None, 1)
                if len(p) == 2 and Path(p[1]).name.casefold() == Path(target).name.casefold() and p[0].isdigit(): found.append(int(p[0]))
        if len(found) != 1: raise SystemToolError("nome não encontrado ou ambíguo. Use 'portas' e informe uma porta com um único processo.")
        pid = found[0]
    name = _process_name(pid)
    if not name: raise SystemToolError("o processo já encerrou ou não pode ser identificado.")
    if pid in {0, 1, os.getpid(), os.getppid()} or name.casefold() in {"system", "system idle process", "registry", "launchd", "init", "kernel_task"}:
        raise SystemToolError("por segurança, esse processo protegido não pode ser encerrado pelo Topy.")
    return {"pid": pid, "name": name}


def kill_process(pid: int, expected_name: str):
    current = _process_name(int(pid))
    if not current or current.casefold() != expected_name.casefold():
        raise SystemToolError("o processo mudou ou já foi encerrado; consulte 'portas' novamente.")
    if int(pid) in {0, 1, os.getpid(), os.getppid()}:
        raise SystemToolError("processo protegido.")
    if platform.system() == "Windows":
        out = _run(["taskkill", "/PID", str(pid), "/T", "/F"], 8)
        if "SUCCESS" not in out.upper() and _process_name(pid): raise SystemToolError("o Windows não confirmou o encerramento.")
    else:
        try: os.kill(int(pid), signal.SIGTERM)
        except OSError as exc: raise SystemToolError(f"não consegui encerrar o processo ({exc.__class__.__name__}).") from exc
    return f"Solicitei o encerramento de {expected_name} (PID {pid})."


def resolve_folder(value: str) -> Path:
    raw = value.strip().strip('"').strip("'")
    if raw.casefold() in {"downloads", "download", "pasta downloads"}:
        p = Path.home() / "Downloads"
    else:
        p = Path(os.path.expandvars(raw)).expanduser()
    try: p = p.resolve(strict=True)
    except OSError as exc: raise SystemToolError("não encontrei essa pasta.") from exc
    if not p.is_dir(): raise SystemToolError("o caminho informado não é uma pasta.")
    return p


def largest_files(folder: str, limit: int = 10):
    root = resolve_folder(folder); found = []
    for base, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = [d for d in dirs if not (Path(base) / d).is_symlink()]
        for name in files:
            p = Path(base) / name
            try:
                if p.is_file() and not p.is_symlink(): found.append((p.stat().st_size, p))
            except OSError: continue
    found.sort(key=lambda x: x[0], reverse=True)
    return root, found[:limit]


LIST_LIMIT = 50


def list_folder(root, limit: int = LIST_LIMIT):
    """Primeiro nível de uma pasta: subpastas primeiro, depois arquivos (ordem alfabética).
    Entradas que dão erro de permissão são ignoradas e contadas em `skipped`."""
    root = Path(root)
    dirs, files, skipped = [], [], 0
    try:
        with os.scandir(root) as it:
            for entry in it:
                try:
                    if entry.is_dir():
                        dirs.append((entry.name, None))
                    else:
                        files.append((entry.name, entry.stat(follow_symlinks=False).st_size))
                except OSError:
                    skipped += 1
    except PermissionError as exc:
        raise SystemToolError("sem permissão para ler essa pasta.") from exc
    except OSError as exc:
        raise SystemToolError("não consegui ler essa pasta.") from exc
    dirs.sort(key=lambda x: x[0].casefold())
    files.sort(key=lambda x: x[0].casefold())
    entries = dirs + files
    return {
        "root": root, "entries": entries[:limit], "hidden": entries[limit:],
        "dirs": len(dirs), "files": len(files), "skipped": skipped,
    }


def list_folder_text(info) -> str:
    dirs, files, hidden = info["dirs"], info["files"], info["hidden"]
    if not dirs and not files:
        out = [f"📂 {info['root']} — pasta vazia."]
    else:
        out = [f"📂 {info['root']} — {dirs} pasta(s), {files} arquivo(s)"]
        for name, size in info["entries"]:
            out.append(f"📁 {name}/" if size is None else f"📄 {name} — {_format_size(size)}")
        if hidden:
            h_dirs = sum(1 for _, size in hidden if size is None)
            out.append(f"… e mais {len(hidden)} item(ns) não exibido(s) ({h_dirs} pasta(s), {len(hidden) - h_dirs} arquivo(s)).")
    if info["skipped"]:
        out.append(f"({info['skipped']} item(ns) ignorado(s) por erro de permissão.)")
    return "\n".join(out)


IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg", ".tif", ".tiff", ".heic"}
ZIP_EXT = {".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz"}
INSTALL_EXT = {".exe", ".msi", ".msix", ".appx", ".deb", ".rpm", ".dmg", ".pkg", ".apk"}
PDF_EXT = {".pdf"}
CATEGORIES = {"Imagens": IMAGE_EXT, "PDFs": PDF_EXT, "Zips": ZIP_EXT, "Instaladores": INSTALL_EXT}


def downloads_preview():
    root = resolve_folder("Downloads")
    plan = []
    for p in sorted(root.iterdir(), key=lambda x: x.name.casefold()):
        if p.is_file() and not p.is_symlink():
            for folder, exts in CATEGORIES.items():
                if p.suffix.casefold() in exts:
                    plan.append({"name": p.name, "category": folder, "size": p.stat().st_size})
                    break
    return root, plan


def organize_downloads(root_str: str, plan: list[dict]):
    root = Path(root_str).resolve(strict=True)
    moved = []; skipped = []
    for item in plan:
        src = (root / item["name"]).resolve()
        dest_dir = root / item["category"]
        if src.parent != root or not src.is_file() or src.is_symlink() or item["category"] not in CATEGORIES:
            skipped.append(item["name"]); continue
        dest_dir.mkdir(exist_ok=True)
        dest = dest_dir / src.name
        if dest.exists():
            stem, suffix, n = src.stem, src.suffix, 1
            while (dest_dir / f"{stem} ({n}){suffix}").exists(): n += 1
            dest = dest_dir / f"{stem} ({n}){suffix}"
        shutil.move(str(src), str(dest)); moved.append(dest.name)
    return moved, skipped


def generate_password(length: int):
    if not 8 <= length <= 128: raise SystemToolError("use um tamanho entre 8 e 128 caracteres.")
    groups = [string.ascii_lowercase, string.ascii_uppercase, string.digits, "!@#$%&*+-_=?."]
    chars = [secrets.choice(group) for group in groups]
    chars.extend(secrets.choice("".join(groups)) for _ in range(length - len(chars)))
    secrets.SystemRandom().shuffle(chars)
    password = "".join(chars)
    copied = False
    try:
        import pyperclip
        pyperclip.copy(password)
        copied = True
    except Exception:
        copied = False
    if not copied:
        commands = (["clip"] if platform.system() == "Windows" else
                    ["pbcopy"] if platform.system() == "Darwin" else
                    ([shutil.which("wl-copy")] if shutil.which("wl-copy") else
                     [shutil.which("xclip"), "-selection", "clipboard"] if shutil.which("xclip") else
                     [shutil.which("xsel"), "--clipboard", "--input"] if shutil.which("xsel") else []))
        if commands:
            try:
                subprocess.run(commands, input=password, text=True, capture_output=True, timeout=3, check=True)
                copied = True
            except (OSError, subprocess.SubprocessError):
                copied = False
    if not copied:
        raise SystemToolError("não consegui acessar o clipboard deste sistema; verifique a área de transferência e tente novamente.")
    return password


def _format_size(size: int) -> str:
    if size < 1024: return f"{size} B"
    if size < 1024**2: return f"{size/1024:.1f} KB"
    if size < 1024**3: return f"{size/1024**2:.1f} MB"
    return f"{size/1024**3:.2f} GB"
