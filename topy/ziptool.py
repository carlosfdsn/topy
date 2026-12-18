import os
import re
import zipfile
from pathlib import Path

from . import config

EXCLUDE_DIRS = {"node_modules", ".venv", "__pycache__", ".git"}
ENV_SAFE = {".env.example", ".env.sample", ".env.template"}
MAX_SCAN_BYTES = 1_000_000
MAX_FINDINGS = 50

PATTERNS = [
    ("AWS Access Key", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("GitHub Token", re.compile(r"gh[pousr]_[A-Za-z0-9]{36,}")),
    ("Chave estilo OpenAI/Anthropic", re.compile(r"sk-[A-Za-z0-9_\-]{20,}")),
    ("Google API Key", re.compile(r"AIza[0-9A-Za-z_\-]{35}")),
    ("Slack Token", re.compile(r"xox[baprs]-[0-9A-Za-z-]{10,}")),
    ("Chave privada", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----")),
    (
        "Segredo atribuído",
        re.compile(
            r"(?i)(?:api[_-]?key|secret|token|passw(?:or)?d|senha)\s*[:=]\s*['\"][^'\"\s]{8,}['\"]"
        ),
    ),
]


def is_env_file(name):
    return name == ".env" or (name.startswith(".env.") and name not in ENV_SAFE)


def mask(value):
    return value[:4] + "…***"


def looks_secret(raw):
    return any(p.search(raw) for _, p in PATTERNS)


def iter_files(root):
    root = Path(root)
    for dp, dn, fn in os.walk(root):
        dn[:] = [d for d in dn if d not in EXCLUDE_DIRS and not os.path.islink(os.path.join(dp, d))]
        for name in fn:
            full = Path(dp) / name
            if full.is_symlink() or not full.is_file():
                continue
            yield full, is_env_file(name)


def _scan_file(path):
    try:
        if path.stat().st_size > MAX_SCAN_BYTES:
            return []
        data = path.read_bytes()
    except OSError:
        return []
    if b"\x00" in data[:2048]:
        return []
    found = []
    for n, line in enumerate(data.decode("utf-8", "ignore").splitlines(), 1):
        for kind, pat in PATTERNS:
            m = pat.search(line)
            if m:
                found.append({"line": n, "kind": kind, "preview": mask(m.group(0))})
                break
    return found


def audit(root):
    root = Path(root)
    findings, env_files = [], []
    scanned = 0
    for path, excluded in iter_files(root):
        rel = str(path.relative_to(root))
        if excluded:
            env_files.append(rel)
            continue
        scanned += 1
        for f in _scan_file(path):
            if len(findings) < MAX_FINDINGS:
                findings.append({"file": rel, **f})
    gitignore = root / ".gitignore"
    ignored = False
    if gitignore.is_file():
        try:
            ignored = any(
                l.strip() in (".env", ".env*", "*.env", "/.env")
                for l in gitignore.read_text(errors="ignore").splitlines()
            )
        except OSError:
            ignored = False
    return {
        "scanned": scanned,
        "findings": findings,
        "env_files": env_files,
        "env_ignored": ignored,
        "has_git": (root / ".git").exists(),
    }


def audit_text(root, report):
    lines = [f"Auditoria de {Path(root).name}: {report['scanned']} arquivos verificados."]
    if report["env_files"]:
        lines.append(
            "Arquivos .env encontrados (ficam FORA do zip): " + ", ".join(report["env_files"][:8]) + "."
        )
        if report["has_git"] and not report["env_ignored"]:
            lines.append("Atenção: .env não está no .gitignore. Adicione pra não subir no GitHub.")
    if report["findings"]:
        lines.append(f"{len(report['findings'])} possíveis segredos expostos no código:")
        for f in report["findings"][:10]:
            lines.append(f"  • {f['file']}:{f['line']} — {f['kind']} ({f['preview']})")
    else:
        lines.append("Nenhum segredo exposto encontrado.")
    return "\n".join(lines)


def make_zip(root, out_dir=None):
    root = Path(root).resolve()
    out_dir = Path(out_dir or config.ZIP_DIR)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = config.now().strftime("%Y%m%d-%H%M%S")
    target = out_dir / f"{root.name}-{stamp}.zip"
    count, size_in = 0, 0
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        for path, excluded in iter_files(root):
            if excluded or path == target:
                continue
            z.write(path, Path(root.name) / path.relative_to(root))
            count += 1
            size_in += path.stat().st_size
    return {"zip": str(target), "files": count, "bytes_in": size_in, "bytes_out": target.stat().st_size}


MAX_EXTRACT_FILES = 5000
MAX_EXTRACT_BYTES = 1_000_000_000

def extract_zip(archive):
    """Extrai um ZIP ao lado dele, bloqueando traversal, links e arquivos excessivos."""
    archive = Path(archive).expanduser().resolve()
    if not archive.is_file() or archive.suffix.lower() != ".zip":
        raise ValueError("informe o caminho de um arquivo .zip existente.")
    target = archive.with_suffix("")
    if target.exists():
        raise FileExistsError(f"a pasta de destino já existe: {target}")
    target.mkdir(parents=True)
    total = 0
    try:
        with zipfile.ZipFile(archive) as z:
            infos = z.infolist()
            if len(infos) > MAX_EXTRACT_FILES:
                raise ValueError("o ZIP contém arquivos demais para extração automática.")
            for info in infos:
                name = info.filename.replace("\\", "/")
                if name.startswith("/") or any(part == ".." for part in name.split("/")):
                    raise ValueError("o ZIP contém um caminho inseguro.")
                # Links simbólicos não são extraídos.
                mode = (info.external_attr >> 16) & 0o170000
                if mode == 0o120000:
                    raise ValueError("o ZIP contém link simbólico; extração bloqueada.")
                total += info.file_size
                if total > MAX_EXTRACT_BYTES:
                    raise ValueError("o conteúdo descompactado excede o limite de 1 GB.")
                destination = (target / name).resolve()
                if target.resolve() not in destination.parents and destination != target.resolve():
                    raise ValueError("o ZIP tenta gravar fora da pasta de destino.")
            z.extractall(target)
    except Exception:
        import shutil
        shutil.rmtree(target, ignore_errors=True)
        raise
    return {"folder": str(target), "files": sum(1 for x in target.rglob("*") if x.is_file()), "bytes": total}
