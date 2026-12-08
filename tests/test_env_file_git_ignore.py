"""A secret written into a git working tree must not be one commit away from leaving it.

On 8 December 2026 `zadctl login` wrote a production token into the working tree of a repo
without an `.env*` ignore rule. The file was untracked, so it stood ready to be added, and
the CLI said nothing. A write that carries a secret now makes git ignore the file, locally,
and says so once.
"""

from __future__ import annotations

import os
import subprocess

import pytest

from zad_cli import envfile


@pytest.fixture(autouse=True)
def _fresh(monkeypatch: pytest.MonkeyPatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    # A developer's global excludesfile may already ignore .env.zadctl.
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setattr(envfile, "_wrote_legacy", False)
    monkeypatch.setattr(envfile, "_migrated_from", None)
    monkeypatch.setattr(envfile, "_git_ignore_reported", False)
    return tmp_path


def _git(*args: str, cwd) -> None:
    subprocess.run(["git", *args], cwd=str(cwd), check=True, capture_output=True)


def _repo(path) -> None:
    _git("init", "-q", cwd=path)
    _git("config", "user.email", "test@example.com", cwd=path)
    _git("config", "user.name", "Test", cwd=path)


def _exclude_patterns(repo) -> list[str]:
    """The rules in `.git/info/exclude`, read as git reads them.

    Comments and blank lines are skipped, because `git init` writes a few of its own from
    the default template and those are not rules.
    """
    path = repo / ".git" / "info" / "exclude"
    text = path.read_text() if path.exists() else ""
    return [line.strip() for line in text.splitlines() if line.strip() and not line.strip().startswith("#")]


def _is_ignored(repo, name: str) -> bool:
    result = subprocess.run(["git", "check-ignore", "-q", name], cwd=str(repo), capture_output=True)
    return result.returncode == 0


def test_a_secret_in_an_unignored_repo_gets_excluded_and_announced(_fresh, capsys):
    _repo(_fresh)

    envfile.write({"ZAD_SSO_TOKEN": "tok-secret-value"})

    assert _is_ignored(_fresh, envfile.ENV_FILENAME)
    assert _exclude_patterns(_fresh).count(envfile.ENV_FILENAME) == 1
    err = capsys.readouterr().err
    assert envfile.ENV_FILENAME in err
    assert ".git/info/exclude" in err


def test_a_second_write_repeats_neither_the_line_nor_the_message(_fresh, capsys):
    _repo(_fresh)
    envfile.write({"ZAD_SSO_TOKEN": "tok-one"})
    capsys.readouterr()

    envfile.write({"ZAD_SSO_TOKEN": "tok-two"})

    assert _exclude_patterns(_fresh).count(envfile.ENV_FILENAME) == 1
    assert capsys.readouterr().err == ""


def test_a_repo_that_already_ignores_env_files_is_left_alone(_fresh, capsys):
    _repo(_fresh)
    (_fresh / ".gitignore").write_text(".env*\n")

    envfile.write({"ZAD_API_KEY": "key-secret-value"})

    assert _exclude_patterns(_fresh) == []
    assert capsys.readouterr().err == ""


def test_outside_a_working_tree_nothing_is_said(_fresh, capsys):
    envfile.write({"ZAD_SSO_TOKEN": "tok-secret-value"})

    assert capsys.readouterr().err == ""


def test_a_write_without_a_secret_does_not_touch_git(_fresh, capsys):
    _repo(_fresh)

    envfile.write({"ZAD_OUTPUT_FORMAT": "json"})

    assert _exclude_patterns(_fresh) == []
    assert capsys.readouterr().err == ""


def test_a_tracked_env_file_asks_for_a_rotation_and_still_writes(_fresh, capsys):
    _repo(_fresh)
    (_fresh / envfile.ENV_FILENAME).write_text("ZAD_PROJECT_ID=p1\n")
    _git("add", envfile.ENV_FILENAME, cwd=_fresh)
    _git("commit", "-qm", "add env file", cwd=_fresh)

    envfile.write({"ZAD_SSO_TOKEN": "tok-secret-value"})

    assert "ZAD_SSO_TOKEN=tok-secret-value" in (_fresh / envfile.ENV_FILENAME).read_text()
    err = capsys.readouterr().err
    assert "zadctl login" in err
    assert _exclude_patterns(_fresh) == []


def test_in_a_worktree_the_line_lands_where_git_says(_fresh, monkeypatch, capsys):
    main = _fresh / "main"
    main.mkdir()
    _repo(main)
    (main / "README").write_text("x\n")
    _git("add", "README", cwd=main)
    _git("commit", "-qm", "initial", cwd=main)
    linked = _fresh / "linked"
    _git("worktree", "add", "-q", str(linked), "-b", "side", cwd=main)
    monkeypatch.chdir(linked)

    envfile.write({"ZAD_SSO_TOKEN": "tok-secret-value"})

    named = subprocess.run(
        ["git", "rev-parse", "--git-path", "info/exclude"], cwd=str(linked), capture_output=True, text=True
    ).stdout.strip()
    rules = [line.strip() for line in (linked / named).read_text().splitlines() if not line.startswith("#")]
    assert _is_ignored(linked, envfile.ENV_FILENAME)
    assert rules.count(envfile.ENV_FILENAME) == 1


def test_a_worktree_under_a_non_utf8_path_still_gets_its_rule(_fresh, monkeypatch, capsys):
    """A path is bytes here, and git answers with the main repo's path in a linked worktree.

    Decoding that as strict utf-8 raised before the warning could be printed, which left the
    secret on disk, unignored, and the CLI quiet about it -- the very thing this guards.
    """
    main = _fresh / os.fsdecode(b"repo-\xff\xfe")
    try:
        main.mkdir()
    except OSError:
        pytest.skip("this filesystem refuses a path that is not utf-8 (APFS)")
    _repo(main)
    (main / "README").write_text("x\n")
    _git("add", "README", cwd=main)
    _git("commit", "-qm", "initial", cwd=main)
    linked = _fresh / "linked"
    _git("worktree", "add", "-q", str(linked), "-b", "side", cwd=main)
    monkeypatch.chdir(linked)

    envfile.write({"ZAD_SSO_TOKEN": "tok-secret-value"})

    assert _is_ignored(linked, envfile.ENV_FILENAME)
    assert "secret stays out of commits" in capsys.readouterr().err


def test_no_message_ever_carries_the_secret(_fresh, capsys):
    _repo(_fresh)
    (_fresh / envfile.ENV_FILENAME).write_text("ZAD_PROJECT_ID=p1\n")
    _git("add", envfile.ENV_FILENAME, cwd=_fresh)
    _git("commit", "-qm", "add env file", cwd=_fresh)

    envfile.write({"ZAD_SSO_TOKEN": "tok-secret-value", "ZAD_API_KEY": "key-secret-value"})

    captured = capsys.readouterr()
    assert "tok-secret-value" not in captured.err + captured.out
    assert "key-secret-value" not in captured.err + captured.out


def test_an_unwritable_exclude_file_warns_and_still_writes(_fresh, capsys):
    _repo(_fresh)
    exclude = _fresh / ".git" / "info" / "exclude"
    exclude.parent.mkdir(exist_ok=True)
    exclude.write_text("")
    exclude.chmod(0o444)
    try:
        envfile.write({"ZAD_SSO_TOKEN": "tok-secret-value"})
    finally:
        exclude.chmod(0o644)

    assert "ZAD_SSO_TOKEN=tok-secret-value" in (_fresh / envfile.ENV_FILENAME).read_text()
    err = capsys.readouterr().err
    assert "does not ignore it" in err
    assert envfile.ENV_FILENAME in err


def test_when_git_cannot_name_the_exclude_file_the_warning_says_so(_fresh, monkeypatch, capsys):
    _repo(_fresh)
    monkeypatch.setattr(envfile, "_exclude_file", lambda: None)

    envfile.write({"ZAD_SSO_TOKEN": "tok-secret-value"})

    assert "ZAD_SSO_TOKEN=tok-secret-value" in (_fresh / envfile.ENV_FILENAME).read_text()
    assert "does not ignore it" in capsys.readouterr().err


def test_a_commented_out_line_is_not_a_rule(_fresh, capsys):
    _repo(_fresh)
    info = _fresh / ".git" / "info"
    info.mkdir(exist_ok=True)
    (info / "exclude").write_text(f"# {envfile.ENV_FILENAME}\n")

    envfile.write({"ZAD_SSO_TOKEN": "tok-secret-value"})

    assert _is_ignored(_fresh, envfile.ENV_FILENAME)
    assert "secret stays out of commits" in capsys.readouterr().err


def test_an_exclude_file_with_non_utf8_rules_still_gets_its_line(_fresh, capsys):
    """A rule in this file names a path, so it can hold bytes that are not utf-8.

    Reading it as strict utf-8 raised after the secret was already on disk, which left the
    command with a traceback and the file unignored -- the thing the guard exists to prevent.
    """
    _repo(_fresh)
    info = _fresh / ".git" / "info"
    info.mkdir(exist_ok=True)
    (info / "exclude").write_bytes(b"build-\xff\xfe/\n")

    envfile.write({"ZAD_SSO_TOKEN": "tok-secret-value"})

    assert _is_ignored(_fresh, envfile.ENV_FILENAME)
    assert "secret stays out of commits" in capsys.readouterr().err


def test_a_rule_that_un_ignores_the_file_claims_nothing(_fresh, capsys):
    _repo(_fresh)
    (_fresh / ".gitignore").write_text(f".env*\n!{envfile.ENV_FILENAME}\n")

    envfile.write({"ZAD_SSO_TOKEN": "tok-secret-value"})

    assert not _is_ignored(_fresh, envfile.ENV_FILENAME)
    err = capsys.readouterr().err
    assert "secret stays out of commits" not in err
    assert "does not ignore it" in err
