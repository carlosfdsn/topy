import os
import subprocess
import zipfile
from pathlib import Path

import pytest

from topy import actions, clipboard, engine, gittool, paths, ziptool


@pytest.fixture
def project(tmp_path):
    p = tmp_path / "proj"
    (p / "node_modules").mkdir(parents=True)
    (p / "node_modules" / "x.js").write_text("x")
    (p / ".git").mkdir()
    (p / ".git" / "config").write_text("c")
    (p / "__pycache__").mkdir()
    (p / "__pycache__" / "a.pyc").write_text("b")
    (p / ".venv").mkdir()
    (p / ".venv" / "v").write_text("v")
    (p / ".env").write_text("API_KEY=abc\n")
    (p / "app.py").write_text('API_KEY = "sk-abcdefghijklmnopqrstuvwxyz123456"\nprint(1)\n')
    (p / "README.md").write_text("ok")
    return p


def test_audit_and_zip(project, tmp_path):
    rep = ziptool.audit(project)
    assert rep["findings"] and rep["findings"][0]["file"] == "app.py"
    assert ".env" in rep["env_files"]
    assert "sk-abcdefghijklmnopqrstuvwxyz123456" not in ziptool.audit_text(project, rep)
    z = ziptool.make_zip(project, tmp_path / "out")
    names = zipfile.ZipFile(z["zip"]).namelist()
    assert sorted(names) == ["proj/README.md", "proj/app.py"]


def test_zip_command_needs_confirmation_when_secrets(env, project, tmp_path):
    paths.set_alias("proj", str(project))
    r = engine.handle("zip proj")
    assert r["pending"] and "segredos" not in r["text"] or r["pending"]
    done = engine.handle("sim")
    assert "Zip criado" in done["text"]


def test_zip_clean_project_runs_directly(env, project):
    (project / "app.py").write_text("print(1)\n")
    paths.set_alias("proj", str(project))
    r = engine.handle("zip proj")
    assert not r["pending"] and "Zip criado" in r["text"]


@pytest.fixture
def repo(tmp_path, monkeypatch):
    for k in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{k}_NAME", "T")
        monkeypatch.setenv(f"GIT_{k}_EMAIL", "t@t.dev")
    p = tmp_path / "repo"
    p.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=p, check=True)
    return p


def test_git_suggest_and_commit(repo):
    (repo / "src").mkdir()
    (repo / "src" / "api.py").write_text("def a():\n    return 1\n")
    s = gittool.suggest_message(repo)
    assert s["message"].startswith("feat(src):")
    r = gittool.commit(repo, s["message"], push=False)
    assert r["committed"]
    (repo / "src" / "api.py").write_text("def a():\n    return 2  # fix bug\n")
    assert gittool.suggest_message(repo)["message"].startswith("fix")
    (repo / "README.md").write_text("x")
    (repo / "src" / "api.py").write_text("def a():\n    return 1\n")
    subprocess.run(["git", "checkout", "--", "src/api.py"], cwd=repo)
    assert gittool.suggest_message(repo)["message"].startswith("docs")


def test_git_blocks_env(repo):
    (repo / ".env").write_text("SECRET=1")
    (repo / "a.py").write_text("x=1")
    with pytest.raises(gittool.GitError):
        gittool.commit(repo, "feat: x", push=False)


def test_git_chat_flow_requires_confirmation(env, repo):
    (repo / "a.py").write_text("x = 1\n")
    paths.set_alias("repo", str(repo))
    r = engine.handle("commit local repo")
    assert r["pending"] and "git commit" in r["text"]
    assert subprocess.run(["git", "log"], cwd=repo, capture_output=True).returncode != 0
    assert "Commit feito" in engine.handle("sim")["text"]
    assert "Árvore limpa" in engine.handle("git status repo")["text"]
    assert "Sem remote" in engine.handle("push repo")["text"]


def test_git_not_a_repo(env, tmp_path):
    d = tmp_path / "plain"
    d.mkdir()
    paths.set_alias("plain", str(d))
    assert "não é um repositório" in engine.handle("git status plain")["text"]


def test_remote_credentials_masked(repo):
    subprocess.run(["git", "remote", "add", "origin", "https://user:tok@github.com/a/b.git"], cwd=repo, check=True)
    assert gittool.remotes(repo)["origin"] == "https://***@github.com/a/b.git"


def test_clean_pycache_with_confirmation(env, project):
    paths.set_alias("proj", str(project))
    r = engine.handle("limpe pycache proj")
    assert r["pending"]
    engine.handle("sim")
    assert not (project / "__pycache__").exists()
    assert (project / "app.py").exists()


def test_clean_refuses_home():
    with pytest.raises(actions.ActionError):
        actions.find_pycache(Path.home())
    with pytest.raises(actions.ActionError):
        actions.find_pycache("/")


def test_disk_report(env):
    assert "livres" in engine.handle("disco")["text"]


def test_cancel_pending(env, project):
    paths.set_alias("proj", str(project))
    engine.handle("limpe pycache proj")
    assert engine.handle("não")["text"] == "Cancelado."
    assert (project / "__pycache__").exists()


def test_clipboard_analysis(env):
    assert "chave" in clipboard.analyze("AWS=AKIAABCDEFGHIJKLMNOP")
    assert "AKIA" not in clipboard.analyze("AWS=AKIAABCDEFGHIJKLMNOP")
    assert "link de" in clipboard.analyze("https://example.com/a")
    assert "aprenda que" in clipboard.analyze("Go é uma linguagem compilada criada no Google")
    assert "vazio" in clipboard.analyze("  ")
    assert engine.handle_clipboard("PETR4")["text"].startswith("Clipboard (ticker")
