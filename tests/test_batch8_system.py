from pathlib import Path

from topy import engine, system_tools


def test_status_pc_routes_to_system_summary(env, monkeypatch):
    monkeypatch.setattr(system_tools, "pc_status", lambda: "CPU: 12%\nRAM: 40%\nLigado há: 2h")
    result = engine.handle("status pc")
    assert result["intent"] == "status_pc"
    assert "CPU: 12%" in result["text"] and "Ligado há" in result["text"]


def test_ports_command_routes(env, monkeypatch):
    monkeypatch.setattr(system_tools, "ports_report", lambda: "Porta 8000 — PID 123")
    result = engine.handle("portas")
    assert result["intent"] == "portas"
    assert "8000" in result["text"]


def test_kill_requires_confirmation_and_executes_only_after_accept(env, monkeypatch):
    monkeypatch.setattr(system_tools, "find_process", lambda target: {"pid": 4321, "name": "demo.exe"})
    calls = []
    monkeypatch.setattr(system_tools, "kill_process", lambda pid, name: calls.append((pid, name)) or "encerrado")
    preview = engine.handle("matar 8080")
    assert preview["pending"] is not None
    assert calls == []
    result = engine.handle_confirm(preview["pending"]["token"], True)
    assert "encerrado" in result["text"]
    assert calls == [(4321, "demo.exe")]


def test_kill_cancel_does_not_execute(env, monkeypatch):
    monkeypatch.setattr(system_tools, "find_process", lambda target: {"pid": 4321, "name": "demo.exe"})
    calls = []
    monkeypatch.setattr(system_tools, "kill_process", lambda *args: calls.append(args))
    preview = engine.handle("matar demo.exe")
    result = engine.handle_confirm(preview["pending"]["token"], False)
    assert result["text"] == "Cancelado."
    assert calls == []


def test_largest_files_command_lists_ten(env, tmp_path, monkeypatch):
    files = []
    for i in range(12):
        p = tmp_path / f"f{i}.bin"
        p.write_bytes(b"x" * (i + 1))
        files.append((i + 1, p))
    monkeypatch.setattr(system_tools, "largest_files", lambda folder, limit=10: (tmp_path, sorted(files, reverse=True)[:limit]))
    result = engine.handle(f"maiores arquivos {tmp_path}")
    assert result["intent"] == "maiores_arquivos"
    assert "f11.bin" in result["text"]
    assert "f0.bin" not in result["text"]


def test_organize_downloads_requires_preview_and_confirmation(env, tmp_path, monkeypatch):
    plan = [{"name": "foto.png", "category": "Imagens", "size": 10}]
    monkeypatch.setattr(system_tools, "downloads_preview", lambda: (tmp_path, plan))
    calls = []
    monkeypatch.setattr(system_tools, "organize_downloads", lambda root, items: calls.append((root, items)) or (["foto.png"], []))
    preview = engine.handle("organize downloads")
    assert preview["pending"] is not None
    assert "foto.png → Imagens/" in preview["text"]
    assert calls == []
    done = engine.handle_confirm(preview["pending"]["token"], True)
    assert "movi 1 arquivo" in done["text"]
    assert len(calls) == 1


def test_password_command_does_not_echo_secret(env, monkeypatch):
    monkeypatch.setattr(system_tools, "generate_password", lambda size: "SENHA-NAO-EXIBIR")
    result = engine.handle("senha 20")
    assert result["intent"] == "senha"
    assert "copiada" in result["text"]
    assert "SENHA-NAO-EXIBIR" not in result["text"]


def test_system_commands_are_in_help(env):
    help_text = engine.handle("ajuda")["text"].lower()
    for command in ("status pc", "portas", "matar", "maiores arquivos", "organize downloads", "senha"):
        assert command in help_text


def test_sidebar_is_full_height_and_new_chat_preserves_history_markup():
    html = (Path(__file__).parents[1] / "topy" / "static" / "index.html").read_text(encoding="utf-8")
    assert '<aside id="sidebar"' in html
    assert 'height:100vh' in html
    assert 'id="newchat"' in html and "Nova conversa" in html
    assert 'id="hist"' in html
    assert 'id="logo"' in html and 'width="58"' in html


def test_downloads_preview_only_includes_loose_supported_files(tmp_path, monkeypatch):
    downloads = tmp_path / "Downloads"
    downloads.mkdir()
    (downloads / "foto.png").write_bytes(b"img")
    (downloads / "manual.pdf").write_bytes(b"pdf")
    (downloads / "notas.txt").write_text("keep")
    nested = downloads / "nested"
    nested.mkdir()
    (nested / "inside.zip").write_bytes(b"zip")
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    root, plan = system_tools.downloads_preview()
    assert root == downloads.resolve()
    assert {x["name"] for x in plan} == {"foto.png", "manual.pdf"}


def test_organize_downloads_avoids_overwriting_existing_files(tmp_path):
    source = tmp_path / "foto.png"
    source.write_bytes(b"new")
    dest = tmp_path / "Imagens"
    dest.mkdir()
    (dest / "foto.png").write_bytes(b"old")
    moved, skipped = system_tools.organize_downloads(str(tmp_path), [
        {"name": "foto.png", "category": "Imagens"}
    ])
    assert moved == ["foto (1).png"]
    assert skipped == []
    assert (dest / "foto.png").read_bytes() == b"old"
    assert (dest / "foto (1).png").read_bytes() == b"new"


def test_password_rejects_unsafe_lengths():
    import pytest
    with pytest.raises(system_tools.SystemToolError):
        system_tools.generate_password(4)
    with pytest.raises(system_tools.SystemToolError):
        system_tools.generate_password(200)
