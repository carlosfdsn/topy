import re
import subprocess

import pytest

from topy import brain, engine, gittool, paths, research, system_tools


# ---------- 1. identidade: usuário x assistente ----------


@pytest.mark.parametrize("question", ["qual meu nome", "Qual o meu nome?", "como eu me chamo", "qual é o meu nome?"])
def test_user_name_unknown_is_honest_and_never_topy(env, question):
    result = engine.handle(question)
    assert result["intent"] == "identidade_usuario"
    assert "Topy" not in result["text"]
    assert "aprenda que meu nome é <nome>" in result["text"]


def test_user_name_after_teaching(env):
    assert "Carlos Eduardo" in engine.handle("aprenda que meu nome é Carlos Eduardo")["text"]
    for question in ("qual meu nome", "como eu me chamo", "qual é o meu nome?"):
        result = engine.handle(question)
        assert result["text"] == "Seu nome é Carlos Eduardo."
    assert "Carlos Eduardo" in engine.handle("quem eu sou")["text"]


def test_user_name_latest_teaching_wins(env):
    engine.handle("aprenda que meu nome é Carlos")
    engine.handle("aprenda que meu nome é Pedro")
    assert engine.handle("qual meu nome")["text"] == "Seu nome é Pedro."


def test_user_name_from_legacy_graph_fact(env):
    brain.learn("meu nome", "é", "Ana", "usuario", 2.0)
    assert engine.handle("qual meu nome")["text"] == "Seu nome é Ana."


def test_who_am_i_without_name_teaches_format(env):
    result = engine.handle("quem eu sou")
    assert result["intent"] == "identidade_usuario"
    assert "aprenda que meu nome é <nome>" in result["text"]


@pytest.mark.parametrize("question", ["qual seu nome", "quem é você", "quem e voce", "como você se chama"])
def test_assistant_name_is_still_topy(env, question):
    engine.handle("aprenda que meu nome é Carlos")
    result = engine.handle(question)
    assert result["intent"] == "identidade"
    assert "Topy" in result["text"]
    assert "Carlos" not in result["text"]


# ---------- 2. listar pasta ----------


@pytest.fixture
def folder(tmp_path):
    root = tmp_path / "pasta"
    root.mkdir()
    (root / "sub").mkdir()
    (root / "a.txt").write_text("x" * 2048)
    return root


@pytest.mark.parametrize("template", ["listar pasta {p}", "o que tem nessa pasta {p}", "ls {p}", "Listar pasta {p}?"])
def test_list_folder_natural_phrases(env, folder, template):
    result = engine.handle(template.format(p=folder))
    assert result["intent"] == "listar_pasta"
    assert str(folder) in result["text"]
    assert "📁 sub/" in result["text"]
    assert "📄 a.txt — 2.0 KB" in result["text"]
    assert result["text"].index("sub/") < result["text"].index("a.txt")


def test_list_folder_by_alias(env, folder):
    paths.set_alias("meuproj", str(folder))
    result = engine.handle("ls meuproj")
    assert result["intent"] == "listar_pasta"
    assert "a.txt" in result["text"]


def test_list_folder_limits_output(env, folder):
    for i in range(60):
        (folder / f"f{i:02d}.bin").write_bytes(b"1")
    result = engine.handle(f"listar pasta {folder}")
    lines = result["text"].splitlines()
    assert sum(1 for l in lines if l.startswith(("📁", "📄"))) == 50
    assert "… e mais 12 item(ns) não exibido(s) (0 pasta(s), 12 arquivo(s))." in result["text"]
    assert "1 pasta(s), 61 arquivo(s)" in lines[0]


def test_list_folder_ignores_permission_errors_per_entry(env, folder, monkeypatch):
    real_scandir = system_tools.os.scandir

    class Boom:
        name = "bloqueado.bin"

        def is_dir(self):
            return False

        def stat(self, follow_symlinks=True):
            raise PermissionError("negado")

    class Wrapped:
        def __init__(self, path):
            self.inner = real_scandir(path)

        def __enter__(self):
            return iter([*list(self.inner.__enter__()), Boom()])

        def __exit__(self, *a):
            return self.inner.__exit__(*a)

    monkeypatch.setattr(system_tools.os, "scandir", Wrapped)
    result = engine.handle(f"listar pasta {folder}")
    assert "a.txt" in result["text"]
    assert "bloqueado.bin" not in result["text"]
    assert "1 item(ns) ignorado(s) por erro de permissão" in result["text"]


def test_list_folder_without_permission_reports_cleanly(env, folder, monkeypatch):
    def deny(path):
        raise PermissionError("negado")

    monkeypatch.setattr(system_tools.os, "scandir", deny)
    result = engine.handle(f"listar pasta {folder}")
    assert result["intent"] == "erro"
    assert "sem permissão" in result["text"]


def test_list_folder_empty_missing_and_file(env, tmp_path):
    empty = tmp_path / "vazia"
    empty.mkdir()
    assert "pasta vazia" in engine.handle(f"listar pasta {empty}")["text"]
    assert "Não achei a pasta" in engine.handle(f"listar pasta {tmp_path}/nao-existe")["text"]
    f = tmp_path / "x.txt"
    f.write_text("oi")
    assert "é um arquivo" in engine.handle(f"ls {f}")["text"]
    assert "Qual pasta?" in engine.handle("listar pasta")["text"]


def test_list_folder_in_help_system_section(env):
    from topy import replies

    system = next(c for c in replies.HELP_CATEGORIES if c["id"] == "sistema")
    assert any(i["cmd"].startswith("listar pasta") for i in system["items"])
    assert "listar pasta" in engine.handle("ajuda")["text"].lower()


# ---------- 3. como / onde <ação> ----------


def _no_wiki(monkeypatch):
    monkeypatch.setattr(research, "wikipedia", lambda *a, **k: None)


def test_how_to_buy_prefers_practical_web_results_over_headlines(env, monkeypatch):
    _no_wiki(monkeypatch)
    monkeypatch.setattr(
        research,
        "web",
        lambda q, limit=4: [
            {
                "title": "Como comprar bitcoin passo a passo",
                "snippet": "Crie conta em uma corretora, deposite via Pix e compre bitcoin.",
                "url": "https://guia.example.com/bitcoin",
                "domain": "guia.example.com",
            }
        ],
    )
    calls = env
    result = engine.handle("como comprar bitcoin")
    assert result["intent"] == "como_onde"
    assert "Como comprar bitcoin — resultados práticos" in result["text"]
    assert "https://guia.example.com/bitcoin" in result["text"]
    assert result["sources"] and result["sources"][0]["url"] == "https://guia.example.com/bitcoin"
    assert calls == []


def test_where_to_buy_uses_onde_label(env, monkeypatch):
    _no_wiki(monkeypatch)
    monkeypatch.setattr(
        research,
        "web",
        lambda q, limit=4: [{"title": "Onde comprar iPhone", "snippet": "Lojas e preços.", "url": "https://l.example.com/i", "domain": "l.example.com"}],
    )
    result = engine.handle("aonde comprar iphone")
    assert result["intent"] == "como_onde"
    assert "Onde comprar iphone — resultados práticos" in result["text"]


def test_how_to_summarizes_graph_knowledge_first(env, monkeypatch):
    _no_wiki(monkeypatch)
    brain.learn("bitcoin", "é", "uma criptomoeda descentralizada", "usuario", 2.0)
    monkeypatch.setattr(research, "web", lambda q, limit=4: [])
    monkeypatch.setattr(research, "news", lambda q, limit=6: [])
    result = engine.handle("como comprar bitcoin")
    assert result["text"].startswith("Sobre bitcoin:")
    assert "criptomoeda descentralizada" in result["text"]


def test_how_to_summarizes_wikipedia_when_graph_is_empty(env, monkeypatch):
    monkeypatch.setattr(
        research,
        "wikipedia",
        lambda topic, rejected=None: {"title": "Notebook", "extract": "Notebook é um computador portátil.", "url": "https://pt.wikipedia.org/wiki/Notebook"},
    )
    monkeypatch.setattr(research, "web", lambda q, limit=4: [])
    monkeypatch.setattr(research, "news", lambda q, limit=6: [])
    result = engine.handle("onde comprar notebook")
    assert result["text"].startswith("Sobre notebook: Notebook é um computador portátil.")
    assert any("wikipedia.org" in s["url"] for s in result["sources"])


def test_how_to_news_fallback_drops_opinion_and_market_headlines(env, monkeypatch):
    _no_wiki(monkeypatch)
    monkeypatch.setattr(research, "web", lambda q, limit=4: [])
    items = [
        {"title": "Ibovespa fecha em alta e dólar cai com ações de bancos", "summary": "", "link": "https://n.example.com/1", "source": "N", "date": ""},
        {"title": "Opinião: vale a pena comprar bitcoin agora?", "summary": "", "link": "https://n.example.com/2", "source": "N", "date": ""},
        {"title": "Como comprar bitcoin pela primeira vez: guia passo a passo", "summary": "", "link": "https://n.example.com/3", "source": "N", "date": ""},
    ]
    monkeypatch.setattr(research, "news", lambda q, limit=6: items)
    result = engine.handle("como comprar bitcoin")
    assert "guia passo a passo" in result["text"]
    assert "Ibovespa" not in result["text"]
    assert "Opinião" not in result["text"]
    assert [s["url"] for s in result["sources"]] == ["https://n.example.com/3"]


def test_how_to_keeps_market_headlines_when_topic_is_market(env, monkeypatch):
    _no_wiki(monkeypatch)
    monkeypatch.setattr(research, "web", lambda q, limit=4: [])
    items = [{"title": "Como comprar ações na bolsa pela primeira vez", "summary": "", "link": "https://n.example.com/a", "source": "N", "date": ""}]
    monkeypatch.setattr(research, "news", lambda q, limit=6: items)
    assert "Como comprar ações na bolsa" in engine.handle("como comprar ações na bolsa")["text"]


def test_how_to_without_results_is_honest(env, monkeypatch):
    _no_wiki(monkeypatch)
    monkeypatch.setattr(research, "web", lambda q, limit=4: [])
    monkeypatch.setattr(research, "news", lambda q, limit=6: [])
    result = engine.handle("como comprar bitcoin")
    assert result["intent"] == "como_onde"
    assert "Não achei um guia confiável" in result["text"]
    assert "estude sobre bitcoin" in result["text"]


# ---------- 4. mensagem de commit e fluxo de auto commit ----------

CONVENTIONAL = re.compile(r"^(feat|fix|docs|test|chore|refactor)(\([\w.-]+\))?: \S.*")


def _git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    for k in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{k}_NAME", "T")
        monkeypatch.setenv(f"GIT_{k}_EMAIL", "t@t.dev")
    p = tmp_path / "repo"
    p.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=p, check=True)
    (p / "base.py").write_text("x = 1\n")
    subprocess.run(["git", "add", "-A"], cwd=p, check=True)
    subprocess.run(["git", "commit", "-qm", "chore: base"], cwd=p, check=True)
    paths.set_alias("repo", str(p))
    return p


@pytest.fixture
def remote(tmp_path, repo):
    bare = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True)
    subprocess.run(["git", "remote", "add", "origin", str(bare)], cwd=repo, check=True)
    return bare


def test_commit_message_new_code_is_feat_with_scope(repo):
    (repo / "src").mkdir()
    (repo / "src" / "api.py").write_text("def a():\n    return 1\n")
    s = gittool.suggest_message(repo)
    assert s["message"] == "feat(src): adiciona api.py"
    assert s["body"] == ""


def test_commit_message_fix_docs_test_chore_types(repo):
    (repo / "base.py").write_text("x = 2  # fix bug\n")
    assert gittool.suggest_message(repo)["message"].startswith("fix: corrige base.py")
    _git(repo, "checkout", "--", "base.py")
    (repo / "README.md").write_text("# oi\n")
    assert gittool.suggest_message(repo)["message"].startswith("docs: atualiza documentação")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "docs: x")
    (repo / "tests").mkdir()
    (repo / "tests" / "test_a.py").write_text("def test_a():\n    pass\n")
    assert gittool.suggest_message(repo)["message"].startswith("test(tests): atualiza testes")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "test: x")
    (repo / "pyproject.toml").write_text("[project]\n")
    assert gittool.suggest_message(repo)["message"].startswith("chore: atualiza pyproject.toml")


def test_commit_message_mixed_change_has_conventional_subject_and_grouped_body(repo):
    (repo / "base.py").write_text("x = 1\ny = 2\n")
    (repo / "novo.py").write_text("def f():\n    return 1\n")
    (repo / "README.md").write_text("# doc\n")
    (repo / "tests").mkdir()
    (repo / "tests" / "test_novo.py").write_text("def test_f():\n    pass\n")
    s = gittool.suggest_message(repo)
    assert CONVENTIONAL.match(s["message"])
    assert s["message"].startswith("feat: adiciona novo.py")
    assert "- código: base.py, novo.py (novo)" in s["body"]
    assert "- testes: test_novo.py (novo)" in s["body"]
    assert "- documentação: README.md (novo)" in s["body"]
    assert s["full"] == s["message"] + "\n\n" + s["body"]


def test_auto_commit_declining_push_keeps_only_local_commit(env, repo, remote):
    (repo / "feature.py").write_text("def feature():\n    return 1\n")
    asked = engine.handle("auto commit repo")
    assert asked["intent"] == "git"
    assert "Commit feito em repo" in asked["text"]
    assert "feat: adiciona feature.py" in asked["text"]
    assert "Quer publicar agora (git push" in asked["text"]
    assert asked["pending"] and asked["pending"]["token"]
    # commit local existe, nada foi enviado
    assert _git(repo, "log", "-1", "--format=%s").stdout.strip() == "feat: adiciona feature.py"
    assert _git(remote, "rev-parse", "--verify", "main").returncode != 0
    refused = engine.handle("não")
    assert "não publiquei" in refused["text"]
    assert _git(remote, "rev-parse", "--verify", "main").returncode != 0
    assert "Árvore limpa" in engine.handle("git status repo")["text"]
    assert "Não há nada pendente" in engine.handle_confirm(asked["pending"]["token"], True)["text"]


def test_auto_commit_confirming_push_publishes_and_reports(env, repo, remote):
    (repo / "feature.py").write_text("def feature():\n    return 1\n")
    asked = engine.handle("auto commit repo")
    assert asked["pending"]
    done = engine.handle("sim")
    assert done["intent"] == "git"
    assert "Push feito em repo (main)" in done["text"]
    assert _git(remote, "log", "-1", "--format=%s", "main").stdout.strip() == "feat: adiciona feature.py"
    assert "Árvore limpa" in engine.handle("git status repo")["text"]


def test_auto_commit_confirm_via_token(env, repo, remote):
    (repo / "feature.py").write_text("def feature():\n    return 1\n")
    asked = engine.handle("auto commit repo")
    done = engine.handle_confirm(asked["pending"]["token"], True)
    assert "Push feito" in done["text"]
    assert _git(remote, "rev-parse", "--verify", "main").returncode == 0


def test_auto_commit_without_remote_does_not_ask_for_push(env, repo):
    (repo / "feature.py").write_text("def feature():\n    return 1\n")
    result = engine.handle("auto commit repo")
    assert result["pending"] is None
    assert "Sem remote configurado" in result["text"]
    assert _git(repo, "log", "-1", "--format=%s").stdout.strip() == "feat: adiciona feature.py"


def test_auto_commit_push_failure_keeps_local_commit(env, repo, tmp_path):
    subprocess.run(["git", "remote", "add", "origin", str(tmp_path / "nao-existe.git")], cwd=repo, check=True)
    (repo / "feature.py").write_text("def feature():\n    return 1\n")
    engine.handle("auto commit repo")
    failed = engine.handle("sim")
    assert "Push não concluído" in failed["text"]
    assert "commit continua salvo localmente" in failed["text"]
    assert _git(repo, "log", "-1", "--format=%s").stdout.strip() == "feat: adiciona feature.py"


def test_commit_command_uses_same_flow_and_accepts_custom_message(env, repo, remote):
    (repo / "feature.py").write_text("def feature():\n    return 1\n")
    asked = engine.handle("commit repo: feat: mensagem minha")
    assert asked["pending"]
    assert _git(repo, "log", "-1", "--format=%s").stdout.strip() == "feat: mensagem minha"
    engine.handle("não")


def test_auto_commit_blocks_env_files(env, repo, remote):
    (repo / ".env").write_text("SECRET=1")
    (repo / "a.py").write_text("x = 1\n")
    result = engine.handle("auto commit repo")
    assert "Não commitei" in result["text"] and ".env" in result["text"]
    assert result["pending"] is None
    assert _git(repo, "log", "-1", "--format=%s").stdout.strip() == "chore: base"


def test_auto_commit_clean_tree_and_unknown_project(env, repo):
    assert "não há mudanças" in engine.handle("auto commit repo")["text"]
    assert "Não achei o projeto" in engine.handle("auto commit fantasma")["text"]


def test_commit_local_still_confirms_before_committing(env, repo):
    (repo / "feature.py").write_text("def feature():\n    return 1\n")
    preview = engine.handle("commit local repo")
    assert preview["pending"]
    assert _git(repo, "log", "-1", "--format=%s").stdout.strip() == "chore: base"
    assert "Commit feito" in engine.handle("sim")["text"]


def test_auto_commit_in_help_dev_section(env):
    from topy import replies

    dev = next(c for c in replies.HELP_CATEGORIES if c["id"] == "dev")
    assert any(i["cmd"].startswith("auto commit") for i in dev["items"])
