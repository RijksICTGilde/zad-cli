"""Tests for CLI entry point."""

import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

# Env that disables Rich color codes (bold/dim may still appear)
# ZAD_CATALOG_OFFLINE keeps the service catalog on the bundled snapshot, so no test
# reaches out to a real API.
# A throwaway HOME: conftest isolates the credentials store for in-process tests, but a
# subprocess gets none of that and would read the developer's own ~/.config/zad. That made
# the suite depend on whoever ran it: a machine with an active project stored took a
# different branch than a clean checkout.
_ISOLATED_HOME = tempfile.mkdtemp(prefix="zad-test-home-")
_PLAIN_ENV = {**os.environ, "HOME": _ISOLATED_HOME, "NO_COLOR": "1", "TERM": "dumb", "ZAD_CATALOG_OFFLINE": "1"}

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


def _strip_ansi(text: str) -> str:
    return _ANSI_RE.sub("", text)


def _run_help(*args: str) -> subprocess.CompletedProcess:
    """Run a CLI command with --help and return the result."""
    return subprocess.run(
        [sys.executable, "-m", "zad_cli", *args, "--help"],
        capture_output=True,
        text=True,
        env=_PLAIN_ENV,
        cwd=_ISOLATED_HOME,
    )


def test_help_exits_zero():
    result = _run_help()
    out = _strip_ansi(result.stdout)
    assert result.returncode == 0
    assert "CLI for ZAD" in out
    assert "--api-key" in out
    assert "--project" in out
    assert "ZAD_PROJECT_ID" in out
    assert "--verbose" in out


def test_version_flag():
    result = subprocess.run(
        [sys.executable, "-m", "zad_cli", "--version"],
        capture_output=True,
        text=True,
        env=_PLAIN_ENV,
        cwd=_ISOLATED_HOME,
    )
    assert result.returncode == 0
    assert "zadctl" in result.stdout


def test_version_subcommand_reports_client_and_target():
    """1.0 turned `zadctl version` from a deprecated alias into the CLI+server report.

    --client-only keeps the test off the network; the server half is covered in
    tests/test_client.py against a mocked /version.
    """
    result = subprocess.run(
        [sys.executable, "-m", "zad_cli", "version", "--client-only"],
        capture_output=True,
        text=True,
        env=_PLAIN_ENV,
        cwd=_ISOLATED_HOME,
    )
    assert result.returncode == 0
    assert "zad_cli" in result.stdout
    assert "api_url" in result.stdout


def test_project_help_without_api_key():
    result = _run_help("project")
    out = _strip_ansi(result.stdout)
    assert result.returncode == 0
    assert "list" in out
    assert "status" in out
    assert "delete" in out
    assert "refresh" in out
    assert "subdomains" in out
    assert "check-subdomain" in out


def test_deployment_help_shows_create():
    result = _run_help("deployment")
    out = _strip_ansi(result.stdout)
    assert result.returncode == 0
    assert "create" in out
    assert "delete" in out
    assert "update-image" in out
    # check-subdomain was moved to project
    assert "check-subdomain" not in out


def test_deploy_create_takes_positional_name():
    """deployment create takes deployment name as positional argument."""
    result = subprocess.run(
        [sys.executable, "-m", "zad_cli", "deployment", "create", "test"],
        capture_output=True,
        text=True,
        env={
            "PATH": "/usr/bin:/bin",
            "HOME": _ISOLATED_HOME,
            "NO_COLOR": "1",
            "TERM": "dumb",
            "ZAD_CATALOG_OFFLINE": "1",
        },
        cwd=_ISOLATED_HOME,
    )
    err = _strip_ansi(result.stderr)
    assert result.returncode != 0
    # Should fail on the missing project/key, not on argument parsing: components are
    # optional now, so a bare `deployment create <name>` is a valid request.
    assert "ZAD_PROJECT_ID" in err or "ZAD_API_KEY" in err, err


def test_component_help_shows_delete():
    result = _run_help("component")
    out = _strip_ansi(result.stdout)
    assert result.returncode == 0
    assert "delete" in out
    assert "add" in out
    assert "list" in out


def test_service_help_shows_catalog_and_config():
    """1.0 replaced `service add`/`service delete` with the per-layer config commands."""
    result = _run_help("service")
    out = _strip_ansi(result.stdout)
    assert result.returncode == 0
    assert "list" in out
    assert "describe" in out
    assert "config" in out
    assert "types" in out


def test_service_config_help_shows_verbs():
    result = _run_help("service", "config")
    out = _strip_ansi(result.stdout)
    assert result.returncode == 0
    for verb in ("get", "set", "clear", "schema"):
        assert verb in out


def test_task_list_uses_filter_project():
    """task list should use --filter-project to clearly distinguish from global -p."""
    result = _run_help("task", "list")
    out = _strip_ansi(result.stdout)
    assert result.returncode == 0
    assert "--filter-project" in out


def test_deployment_create_has_yes_flag():
    """deployment create (upsert) should require confirmation via --yes."""
    result = _run_help("deployment", "create")
    out = _strip_ansi(result.stdout)
    assert result.returncode == 0
    assert "--yes" in out


def test_logs_takes_positional_deployment():
    """logs should accept deployment as a positional argument."""
    result = _run_help("logs")
    out = _strip_ansi(result.stdout)
    assert result.returncode == 0
    # Typer >=0.27 renders argument metavars lowercase; older versions uppercase.
    assert re.search(r"logs \[OPTIONS\] \[?deployment\]?", out, re.IGNORECASE)


def test_clone_help_shows_check():
    result = _run_help("clone")
    out = _strip_ansi(result.stdout)
    assert result.returncode == 0
    assert "check" in out


def test_all_subcommands_have_help():
    """Verify every sub-command group responds to --help."""
    subcommands = [
        "config",
        "project",
        "deployment",
        "component",
        "service",
        "resource",
        "task",
        "backup",
        "restore",
        "clone",
        "logs",
        "open",
    ]
    for cmd in subcommands:
        result = _run_help(cmd)
        assert result.returncode == 0, f"{cmd} --help failed: {result.stderr}"


# --- Global options in any position ---

_MINIMAL_ENV = {"PATH": "/usr/bin:/bin", "NO_COLOR": "1", "TERM": "dumb", "ZAD_CATALOG_OFFLINE": "1"}


def test_global_option_after_subcommand():
    """Global options like --output should work after the subcommand."""
    result = subprocess.run(
        [sys.executable, "-m", "zad_cli", "metrics", "overview", "--output", "json"],
        capture_output=True,
        text=True,
        env=_MINIMAL_ENV,
        cwd=_ISOLATED_HOME,
    )
    err = _strip_ansi(result.stderr)
    assert "No such option" not in err


def test_global_option_equals_form():
    """--output=json form should also work after the subcommand."""
    result = subprocess.run(
        [sys.executable, "-m", "zad_cli", "deployment", "list", "--output=yaml"],
        capture_output=True,
        text=True,
        env=_MINIMAL_ENV,
        cwd=_ISOLATED_HOME,
    )
    err = _strip_ansi(result.stderr)
    assert "No such option" not in err


def test_global_flag_after_subcommand():
    """Global flags like --verbose should work after the subcommand."""
    result = subprocess.run(
        [sys.executable, "-m", "zad_cli", "metrics", "overview", "--verbose"],
        capture_output=True,
        text=True,
        env=_MINIMAL_ENV,
        cwd=_ISOLATED_HOME,
    )
    err = _strip_ansi(result.stderr)
    assert "No such option" not in err


def test_config_init_leaves_someone_elses_env_alone(tmp_path):
    """A `.env` without ZAD_ variables is not ours, and we do not touch it.

    It used to be edited in place and chmod'ed to 0600, which is a permission change nobody
    asked for on a file docker compose or a dotenv loader is also reading -- and it put an
    SSO token in the file most likely to be read by something else.
    """
    env_file = tmp_path / ".env"
    env_file.write_text(
        "# Database config\nDATABASE_URL=postgres://localhost/mydb\n\nSENTRY_DSN=https://sentry.io/123\n"
    )

    clean_env = {k: v for k, v in _PLAIN_ENV.items() if not k.startswith("ZAD_")}
    result = subprocess.run(
        [sys.executable, "-m", "zad_cli", "config", "init"],
        capture_output=True,
        text=True,
        cwd=str(tmp_path),
        env=clean_env,
        # y (confirm update) + default url (Enter) + api key + project id
        input="y\n\nmy-new-key\nmy-project\n",
    )
    assert result.returncode == 0, f"stderr: {result.stderr}"

    assert env_file.read_text() == (
        "# Database config\nDATABASE_URL=postgres://localhost/mydb\n\nSENTRY_DSN=https://sentry.io/123\n"
    ), "the other tool's .env was modified"

    ours = (tmp_path / ".env.zadctl").read_text()
    assert "ZAD_API_KEY=my-new-key" in ours
    assert "ZAD_PROJECT_ID=my-project" in ours


def test_config_init_clears_project_id_with_dash(tmp_path):
    """config init should remove ZAD_PROJECT_ID when user enters '-'."""
    env_file = tmp_path / ".env"
    env_file.write_text("ZAD_API_KEY=old-key\nZAD_PROJECT_ID=old-project\n")

    clean_env = {k: v for k, v in _PLAIN_ENV.items() if not k.startswith("ZAD_")}
    result = subprocess.run(
        [sys.executable, "-m", "zad_cli", "config", "init"],
        capture_output=True,
        text=True,
        cwd=str(tmp_path),
        env=clean_env,
        # y (confirm) + default url (Enter) + accept masked key (Enter) + '-' to clear project
        input="y\n\n\n-\n",
    )
    assert result.returncode == 0, f"stderr: {result.stderr}"

    # A .env holding only ours migrates to .env.zadctl at the first write.
    assert not env_file.exists()
    content = (tmp_path / ".env.zadctl").read_text()
    assert "ZAD_API_KEY=old-key" in content
    assert "ZAD_PROJECT_ID" not in content


def test_config_init_creates_new_env(tmp_path):
    """config init should create a new .env.zadctl when none exists."""
    clean_env = {k: v for k, v in _PLAIN_ENV.items() if not k.startswith("ZAD_")}
    result = subprocess.run(
        [sys.executable, "-m", "zad_cli", "config", "init"],
        capture_output=True,
        text=True,
        cwd=str(tmp_path),
        env=clean_env,
        # No confirmation needed (file doesn't exist) + default url + key + '-' default for project (accept)
        input="\ntest-api-key\ntest-project\n",
    )
    assert result.returncode == 0, f"stderr: {result.stderr}"

    env_file = tmp_path / ".env.zadctl"
    assert env_file.exists()
    content = env_file.read_text()
    assert "ZAD_API_KEY" in content
    assert "test-api-key" in content
    assert "ZAD_PROJECT_ID" in content
    assert "test-project" in content
    # Default URL should NOT be written
    assert "ZAD_API_URL" not in content


def test_config_init_removes_custom_url_when_set_to_default(tmp_path):
    """config init should remove ZAD_API_URL when user resets it to the default."""
    env_file = tmp_path / ".env"
    env_file.write_text("ZAD_API_KEY=my-key\nZAD_API_URL=https://custom.example.com\nZAD_PROJECT_ID=proj\n")

    from zad_cli.settings import DEFAULT_API_URL

    clean_env = {k: v for k, v in _PLAIN_ENV.items() if not k.startswith("ZAD_")}
    result = subprocess.run(
        [sys.executable, "-m", "zad_cli", "config", "init"],
        capture_output=True,
        text=True,
        cwd=str(tmp_path),
        env=clean_env,
        # y (confirm) + type default url explicitly + accept masked key + accept project
        input=f"y\n{DEFAULT_API_URL}\n\n\n",
    )
    assert result.returncode == 0, f"stderr: {result.stderr}"

    # A .env holding only ours migrates to .env.zadctl at the first write.
    assert not env_file.exists()
    content = (tmp_path / ".env.zadctl").read_text()
    assert "ZAD_API_URL" not in content
    assert "ZAD_API_KEY" in content
    assert "ZAD_PROJECT_ID" in content


def test_dotenv_loaded_from_cwd(tmp_path):
    """'.env' in the user's CWD should be loaded even when zad is installed elsewhere."""
    env_file = tmp_path / ".env"
    env_file.write_text("ZAD_API_KEY=test-key-from-cwd\nZAD_PROJECT_ID=test-proj\n")
    # Remove ZAD vars from env so load_dotenv can set them from .env
    clean_env = {k: v for k, v in _PLAIN_ENV.items() if not k.startswith("ZAD_")}
    result = subprocess.run(
        [sys.executable, "-m", "zad_cli", "project", "status"],
        capture_output=True,
        text=True,
        cwd=str(tmp_path),
        env=clean_env,
    )
    err = _strip_ansi(result.stderr)
    # Should NOT complain about missing project - it should read it from .env
    assert "project is required" not in err


def test_admin_help_shows_list_and_delete():
    result = _run_help("admin")
    out = _strip_ansi(result.stdout)
    assert result.returncode == 0
    assert "list" in out
    assert "delete" in out


def test_admin_delete_has_yes_and_dry_run_flags():
    result = _run_help("admin", "delete")
    out = _strip_ansi(result.stdout)
    assert "--yes" in out
    assert "--dry-run" in out


def test_admin_delete_dry_run_shows_endpoint():
    """--dry-run must short-circuit before any confirmation or API call."""
    result = subprocess.run(
        [sys.executable, "-m", "zad_cli", "admin", "delete", "mark-1", "--dry-run", "--output", "json"],
        capture_output=True,
        text=True,
        env={**_MINIMAL_ENV, "ZAD_API_KEY": "k", "ZAD_PROJECT_ID": "p"},
        cwd=_ISOLATED_HOME,
    )
    out = _strip_ansi(result.stdout)
    assert result.returncode == 0
    assert "/v2/admin/marked-for-deletion/mark-1" in out
    assert '"method": "DELETE"' in out


def test_admin_help_shows_orphan_commands():
    result = _run_help("admin")
    out = _strip_ansi(result.stdout)
    assert result.returncode == 0
    assert "orphan-report" in out
    assert "orphan-confirm" in out


def test_admin_orphan_report_dry_run_not_applicable_help():
    """orphan-report is read-only: no --yes / --dry-run flags."""
    result = _run_help("admin", "orphan-report")
    out = _strip_ansi(result.stdout)
    assert result.returncode == 0
    assert "--dry-run" not in out
    assert "--yes" not in out


def test_admin_orphan_confirm_dry_run_shows_endpoint():
    """--dry-run must short-circuit before any confirmation or API call."""
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "zad_cli",
            "admin",
            "orphan-confirm",
            "--item",
            "postgresql_database:regel_k4c_pr104",
            "--dry-run",
            "--output",
            "json",
        ],
        capture_output=True,
        text=True,
        env={**_MINIMAL_ENV, "ZAD_API_KEY": "k", "ZAD_PROJECT_ID": "p"},
        cwd=_ISOLATED_HOME,
    )
    out = _strip_ansi(result.stdout)
    assert result.returncode == 0
    assert "/v2/admin/orphans/confirm" in out
    assert '"method": "POST"' in out
    assert "regel_k4c_pr104" in out


def test_admin_orphan_confirm_requires_item():
    """No --item is a user error: exit 1, no API call."""
    result = subprocess.run(
        [sys.executable, "-m", "zad_cli", "admin", "orphan-confirm"],
        capture_output=True,
        text=True,
        env={**_MINIMAL_ENV, "ZAD_API_KEY": "k", "ZAD_PROJECT_ID": "p"},
        cwd=_ISOLATED_HOME,
    )
    assert result.returncode == 1
    assert "item is required" in _strip_ansi(result.stderr).lower()


def test_admin_orphan_confirm_rejects_bad_format():
    """An item missing the TYPE:NAME separator is rejected client-side."""
    result = subprocess.run(
        [sys.executable, "-m", "zad_cli", "admin", "orphan-confirm", "--item", "justaname"],
        capture_output=True,
        text=True,
        env={**_MINIMAL_ENV, "ZAD_API_KEY": "k", "ZAD_PROJECT_ID": "p"},
        cwd=_ISOLATED_HOME,
    )
    assert result.returncode == 1
    assert "invalid item format" in _strip_ansi(result.stderr).lower()


def test_admin_orphan_confirm_rejects_unknown_type():
    result = subprocess.run(
        [sys.executable, "-m", "zad_cli", "admin", "orphan-confirm", "--item", "bogus_type:name"],
        capture_output=True,
        text=True,
        env={**_MINIMAL_ENV, "ZAD_API_KEY": "k", "ZAD_PROJECT_ID": "p"},
        cwd=_ISOLATED_HOME,
    )
    assert result.returncode == 1
    assert "invalid item type" in _strip_ansi(result.stderr).lower()


def test_admin_orphan_confirm_keycloak_requires_realm():
    """keycloak_client without a realm is rejected before any API call."""
    result = subprocess.run(
        [sys.executable, "-m", "zad_cli", "admin", "orphan-confirm", "--item", "keycloak_client:my-client"],
        capture_output=True,
        text=True,
        env={**_MINIMAL_ENV, "ZAD_API_KEY": "k", "ZAD_PROJECT_ID": "p"},
        cwd=_ISOLATED_HOME,
    )
    assert result.returncode == 1
    assert "requires a realm" in _strip_ansi(result.stderr).lower()


def test_restore_help_shows_deployment_and_pvc_snapshots():
    result = _run_help("restore")
    out = _strip_ansi(result.stdout)
    assert result.returncode == 0
    assert "deployment" in out
    assert "pvc-snapshots" in out


def test_restore_deployment_dry_run_includes_payload():
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "zad_cli",
            "restore",
            "deployment",
            "staging",
            "--resource-type",
            "database",
            "--snapshot-id",
            "k1234abcd",
            "--component",
            "backend",
            "--reference",
            "staging-db",
            "--dry-run",
            "--output",
            "json",
        ],
        capture_output=True,
        text=True,
        env={**_MINIMAL_ENV, "ZAD_API_KEY": "k", "ZAD_PROJECT_ID": "my-project"},
        cwd=_ISOLATED_HOME,
    )
    out = _strip_ansi(result.stdout)
    assert result.returncode == 0
    assert "/v1/restore/project/my-project/deployment/staging" in out
    assert '"snapshot_id": "k1234abcd"' in out


def test_restore_pvc_snapshots_is_read_only():
    """pvc-snapshots is a list command: no --yes / --dry-run."""
    result = _run_help("restore", "pvc-snapshots")
    out = _strip_ansi(result.stdout)
    assert result.returncode == 0
    assert "--yes" not in out
    assert "--dry-run" not in out


# --- component update -------------------------------------------------------


def _component_update(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "zad_cli", "component", "update", *args],
        capture_output=True,
        text=True,
        env={**_MINIMAL_ENV, "ZAD_API_KEY": "k", "ZAD_PROJECT_ID": "p"},
        cwd=_ISOLATED_HOME,
    )


def test_component_update_has_yes_and_dry_run_flags():
    out = _strip_ansi(_run_help("component", "update").stdout)
    assert "--yes" in out
    assert "--dry-run" in out


def test_component_update_dry_run_shows_patch_and_fields():
    """--dry-run must short-circuit before any confirmation or API call."""
    result = _component_update(
        "web", "--image", "ghcr.io/org/app:v2", "--cpu-limit", "500m", "--dry-run", "--output", "json"
    )
    out = _strip_ansi(result.stdout)
    assert result.returncode == 0
    assert '"method": "PATCH"' in out
    assert "/v2/projects/p/components/web" in out
    assert "ghcr.io/org/app:v2" in out
    assert "500m" in out


def test_component_update_without_fields_is_rejected():
    """A PATCH with an empty payload is meaningless: fail before calling the API."""
    result = _component_update("web", "--dry-run")
    assert result.returncode != 0
    assert "at least one field" in _strip_ansi(result.stderr).lower()


def test_component_update_ports_are_sent_as_list():
    result = _component_update("web", "--ports", "8080", "--ports", "8443", "--dry-run", "--output", "json")
    out = _strip_ansi(result.stdout)
    assert result.returncode == 0
    assert "8080" in out
    assert "8443" in out


def test_component_update_clear_ports_sends_empty_list():
    """The API clears ports with [], and every listed port must be >= 1, so
    clearing needs its own flag rather than a sentinel port value."""
    result = _component_update("web", "--clear-ports", "--dry-run", "--output", "json")
    out = _strip_ansi(result.stdout)
    assert result.returncode == 0
    assert '"ports": []' in out.replace("\n", "").replace("  ", "") or '"ports":[]' in out.replace(" ", "")


def test_component_update_clear_ports_conflicts_with_ports():
    result = _component_update("web", "--clear-ports", "--ports", "8080", "--dry-run")
    assert result.returncode != 0
    assert "cannot be combined" in _strip_ansi(result.stderr).lower()


def test_component_update_rejects_unknown_service():
    result = _component_update("web", "--service", "not-a-real-service", "--dry-run")
    assert result.returncode != 0


def test_component_update_rejects_port_and_ports_together():
    """The API takes 'port' or 'ports', not both; reject it before sending."""
    result = _component_update("web", "--port", "80", "--ports", "8443", "--dry-run")
    assert result.returncode != 0
    assert "either --port or --ports" in _strip_ansi(result.stderr).lower()


def test_component_add_rejects_port_and_ports_together():
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "zad_cli",
            "component",
            "add",
            "web",
            "--image",
            "ghcr.io/org/app:1",
            "--deployment",
            "prod",
            "--port",
            "80",
            "--ports",
            "8443",
            "--dry-run",
        ],
        capture_output=True,
        text=True,
        env={**_MINIMAL_ENV, "ZAD_API_KEY": "k", "ZAD_PROJECT_ID": "p"},
        cwd=_ISOLATED_HOME,
    )
    assert result.returncode != 0
    assert "either --port or --ports" in _strip_ansi(result.stderr).lower()


def _plural_help(noun: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "zad_cli", noun, "--help"],
        capture_output=True,
        text=True,
        env=_PLAIN_ENV,
        cwd=_ISOLATED_HOME,
    )


@pytest.mark.parametrize(
    ("plural", "singular"),
    [
        ("deployments", "deployment"),
        ("services", "service"),
        ("components", "component"),
        ("projects", "project"),
        ("tasks", "task"),
        ("backups", "backup"),
        ("attachments", "attachment"),
        ("aliases", "alias"),
    ],
)
def test_the_plural_reaches_the_same_group(plural: str, singular: str) -> None:
    """Nouns are singular because the noun names the kind, not the count. Everybody types
    the plural anyway when listing, and being corrected for a word the CLI understood is
    friction that adds up."""
    plural_help = _plural_help(plural)
    singular_help = _plural_help(singular)

    assert plural_help.returncode == 0, plural_help.stderr

    # The same group, not merely a group. The usage line is dropped because it echoes the
    # word you typed; everything below it is the group's own help and must match exactly.
    # Whitespace is collapsed because a shorter noun shifts Rich's padding, not to be
    # lenient about the content.
    def body(text: str) -> str:
        lines = _strip_ansi(text).splitlines()
        # Found by content: Rich opens with a blank line, so the usage is not line zero.
        usage = next((i for i, line in enumerate(lines) if "Usage:" in line), -1)
        return " ".join(" ".join(lines[usage + 1 :]).split())

    assert body(plural_help.stdout) == body(singular_help.stdout)


@pytest.mark.parametrize("typo", ["deploymentss", "aliasess", "stats", "bestaatniet"])
def test_a_typo_is_still_refused(typo: str) -> None:
    """The fallback strips a plural ending, not a fixed number of characters: cutting two
    off anything would make `deploymentss` reach `deployment`, and a typo that silently
    works is worse than one that is refused."""
    assert _plural_help(typo).returncode != 0


@pytest.mark.parametrize(
    ("variable", "value", "message"),
    [
        ("ZAD_VERSION_CHECK", "soms", "version_check must be one of"),
        ("ZAD_OUTPUT_FORMAT", "bogus", "output must be one of"),
        ("ZAD_TABLE_STYLE", "bogus", "table_style must be one of"),
    ],
)
def test_a_setting_it_cannot_honour_is_one_line_and_not_a_traceback(variable: str, value: str, message: str) -> None:
    """Three of the checks in `Settings.resolve` raise where ZAD_ROLLOUT and ZAD_YES print.

    Uncaught, the raise reached Click and became a Rich traceback panel, so a mistyped
    standing preference looked like a crash in the CLI rather than a value it refused. The
    entry point now ends them all the same way: one line on stderr, exit 1.
    """
    result = subprocess.run(
        [sys.executable, "-m", "zad_cli", "version", "--client-only"],
        capture_output=True,
        text=True,
        env={**_PLAIN_ENV, variable: value},
        cwd=_ISOLATED_HOME,
    )
    err = _strip_ansi(result.stderr)
    assert result.returncode == 1, err
    assert message in err
    assert "Traceback" not in err


def _zadctl_in(directory: Path, *args: str, **env: str) -> subprocess.CompletedProcess:
    """The real entry point in `directory`, with none of the developer's ZAD_* variables."""
    clean = {k: v for k, v in _PLAIN_ENV.items() if not k.startswith("ZAD_")}
    return subprocess.run(
        [sys.executable, "-m", "zad_cli", *args],
        capture_output=True,
        text=True,
        env={**clean, "ZAD_CATALOG_OFFLINE": "1", **env},
        cwd=directory,
    )


@pytest.mark.parametrize(
    ("variable", "value", "key", "fixed"),
    [
        ("ZAD_VERSION_CHECK", "of", "version_check", "off"),
        ("ZAD_OUTPUT_FORMAT", "jsn", "output", "json"),
        ("ZAD_TABLE_STYLE", "line", "table_style", "lines"),
    ],
)
def test_config_set_puts_right_a_setting_the_env_file_got_wrong(
    tmp_path: Path, variable: str, value: str, key: str, fixed: str
) -> None:
    """A value every other command refuses must not also lock out the command that fixes it.

    The refusal stays for everything else, so a typo is still loud; `zadctl config` is the
    one group that runs anyway, and says what it found.
    """
    (tmp_path / ".env.zadctl").write_text(f"{variable}={value}\n")

    refused = _zadctl_in(tmp_path, "version", "--client-only")
    assert refused.returncode == 1, refused.stderr

    fixing = _zadctl_in(tmp_path, "config", "set", key, fixed)
    assert fixing.returncode == 0, fixing.stderr
    assert value in _strip_ansi(fixing.stderr)
    assert f"{variable}={fixed}" in (tmp_path / ".env.zadctl").read_text()

    after = _zadctl_in(tmp_path, "version", "--client-only")
    assert after.returncode == 0, after.stderr


def test_config_unset_takes_out_a_bad_value(tmp_path: Path) -> None:
    (tmp_path / ".env.zadctl").write_text("ZAD_VERSION_CHECK=of\n")

    done = _zadctl_in(tmp_path, "config", "unset", "version_check")

    assert done.returncode == 0, done.stderr
    assert "ZAD_VERSION_CHECK" not in (tmp_path / ".env.zadctl").read_text()
    assert _zadctl_in(tmp_path, "version", "--client-only").returncode == 0


def test_an_exported_bad_value_still_lets_config_run(tmp_path: Path) -> None:
    """Exported, the fix is in the shell and not in the file, and the warning says so by
    naming the value; `config set` still writes, so the file is right once the export goes."""
    done = _zadctl_in(tmp_path, "config", "set", "version_check", "off", ZAD_VERSION_CHECK="of")

    assert done.returncode == 0, done.stderr
    assert "of" in _strip_ansi(done.stderr)


def test_config_list_still_refuses_what_it_cannot_resolve(tmp_path: Path) -> None:
    """`config list` reports the resolved settings, and there are none to report: it says
    so the way every other command does instead of showing a value nothing will use."""
    (tmp_path / ".env.zadctl").write_text("ZAD_VERSION_CHECK=of\n")

    done = _zadctl_in(tmp_path, "config", "list")

    assert done.returncode == 1
    assert "version_check must be one of" in _strip_ansi(done.stderr)
    assert "Traceback" not in done.stderr
