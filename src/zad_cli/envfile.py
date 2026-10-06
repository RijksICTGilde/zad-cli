"""The `.env.zadctl` in the working directory: the one place this CLI writes.

Everything the CLI remembers lives here, next to the project it belongs to: the API URL,
the active project, its API key, the SSO token and the defaults. There is no file in the
home directory, on purpose.

A single store under ``~`` has one active project, so two terminals in two checkouts fight
over it: the one that logged in last decides what the other one talks to. Keeping the state
next to the code makes directories independent, which is the unit people actually work in.

The file holds secrets, so it is written 0600 and the CLI refuses to be quiet about one that
git would pick up.

**Why not plain `.env`.** That name belongs to whoever got to the directory first: docker
compose, a dotenv loader, a colleague's script. Writing there means editing a shared file and
setting it to 0600, which is a permission change nobody asked for on a file that is not ours,
and it puts an SSO token in the file most likely to be read by something else. `.env.zadctl`
is ours, and it is covered by the near-universal ``.env*`` ignore rule, so the token stays out
of commits without anyone having to think of it.

A `.env` that already carries `ZAD_` variables keeps being read exactly as before, because a
working setup should not stop working over a rename. At the first *write* the two cases split:
a `.env` holding nothing but `ZAD_` variables is effectively this tool's file and is renamed
to `.env.zadctl`, with a line saying so; one shared with other tools stays, and gets a
recommendation instead of a move, because someone else's settings live in it too.
"""

from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

ENV_FILENAME = ".env.zadctl"

# What this CLI wrote before it had a name of its own. Still read and still written when it
# is the file in use, so nothing breaks; see `active_is_legacy`.
LEGACY_ENV_FILENAME = ".env"

# Setting name -> the variable it is spelled as. Nothing else is written.
ENV_VARS: dict[str, str] = {
    "api_url": "ZAD_API_URL",
    "api_key": "ZAD_API_KEY",
    "project": "ZAD_PROJECT_ID",
    "token": "ZAD_SSO_TOKEN",
    "refresh_token": "ZAD_SSO_REFRESH_TOKEN",
    "output": "ZAD_OUTPUT_FORMAT",
    "table_style": "ZAD_TABLE_STYLE",
    "table_width": "ZAD_TABLE_WIDTH",
    "rollout": "ZAD_ROLLOUT",
    "yes": "ZAD_YES",
    "keycloak_url": "ZAD_KEYCLOAK_URL",
    "keycloak_realm": "ZAD_KEYCLOAK_REALM",
    "keycloak_client_id": "ZAD_KEYCLOAK_CLIENT_ID",
    "version_check": "ZAD_VERSION_CHECK",
}

SECRET_VARS = frozenset({"ZAD_API_KEY", "ZAD_SSO_TOKEN", "ZAD_SSO_REFRESH_TOKEN"})


def _read_file(path: Path) -> dict[str, str]:
    """One env file's contents as a mapping. Missing file is an empty one."""
    if not path.exists():
        return {}
    values: dict[str, str] = {}
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key.strip()] = value.strip().strip("\"'")
    return values


def env_path() -> Path:
    """The env file this run reads and writes, in the current directory.

    Three cases, in this order:

    1. `.env.zadctl` exists: that one, always. Making it is how you say you want it.
    2. no `.env.zadctl`, but a `.env` that carries `ZAD_` variables: that one. A setup that
       worked yesterday keeps working as a *read*; the first write either renames it (when it
       holds only ours) or keeps it (when other tools share it). See `write`.
    3. neither: `.env.zadctl`, which is what a first write creates.
    """
    cwd = Path.cwd()
    new = cwd / ENV_FILENAME
    if new.exists():
        return new
    legacy = cwd / LEGACY_ENV_FILENAME
    if legacy.exists() and any(key.startswith("ZAD_") for key in _read_file(legacy)):
        return legacy
    return new


def active_is_legacy() -> bool:
    """Whether this run is reading and writing a plain `.env` shared with other tools."""
    return env_path().name == LEGACY_ENV_FILENAME


def shadowed_legacy() -> Path | None:
    """A `.env` with ZAD_ variables that nothing reads, because `.env.zadctl` won.

    Being silent here is how an environment gets switched without anyone noticing: the
    `.env` still looks loaded, and the drift only shows as talking to the wrong API.
    """
    cwd = Path.cwd()
    new = cwd / ENV_FILENAME
    legacy = cwd / LEGACY_ENV_FILENAME
    if new.exists() and legacy.exists() and any(key.startswith("ZAD_") for key in _read_file(legacy)):
        return legacy
    return None


def read() -> dict[str, str]:
    """The active file's contents as a mapping. Missing file is an empty one."""
    return _read_file(env_path())


def get(var: str) -> str:
    """One variable from the file. The environment is read by settings, not here."""
    return read().get(var, "")


def _only_ours(text: str) -> bool:
    """Whether every setting line starts with ZAD_. Comments and blanks are nobody's."""

    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if not stripped.partition("=")[0].strip().startswith("ZAD_"):
            return False
    return True


def write(updates: dict[str, str | None]) -> Path:
    """Set or remove variables, keeping the rest of the file as it is.

    A value of ``None`` removes the line. Comments and unknown variables are preserved:
    this file is the user's, the CLI only edits the lines it owns.

    The one move this does make: a `.env` in use that holds *only* ZAD_ variables is renamed
    to `.env.zadctl` first. It was never anyone else's file, and every further write then lands
    where the recommendation says it should.
    """
    global _migrated_from
    path = env_path()
    if path.name == LEGACY_ENV_FILENAME and path.exists() and _only_ours(path.read_text()):
        target = path.with_name(ENV_FILENAME)
        path.rename(target)
        _migrated_from = path
        path = target
    lines = path.read_text().splitlines() if path.exists() else []
    remaining = dict(updates)

    out: list[str] = []
    for line in lines:
        stripped = line.strip()
        key = stripped.partition("=")[0].strip() if "=" in stripped and not stripped.startswith("#") else None
        if key in remaining:
            value = remaining.pop(key)
            if value is not None:
                out.append(f"{key}={value}")
            # None drops the line entirely.
            continue
        out.append(line)

    for key, value in remaining.items():
        if value is not None:
            out.append(f"{key}={value}")

    path.write_text("\n".join(out).rstrip("\n") + "\n")
    # It holds an API key and an access token; nobody else on the machine needs to read it.
    os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
    if path.name == LEGACY_ENV_FILENAME:
        global _wrote_legacy
        _wrote_legacy = True
    if any(key in SECRET_VARS and value is not None for key, value in updates.items()):
        _guard_git_ignore(path)
    return path


_wrote_legacy = False
_migrated_from: Path | None = None


def legacy_advice() -> str | None:
    """What to say about the env file after a write: a migration that happened, or None.

    Said after a write rather than on every command: that is the moment it is true and
    actionable, and it is the moment this CLI changed a file it does not own -- including
    its mode, since the file holds a token. A line on every unrelated command would be
    noise, and noise is how a recommendation gets filtered out.
    """
    if _migrated_from is not None:
        return (
            f"Moved your ZAD_ settings from {LEGACY_ENV_FILENAME} to {ENV_FILENAME}: the file held\n"
            f"  nothing but zadctl's, and {ENV_FILENAME} is covered by the usual `.env*` ignore\n"
            f"  rule, so the token stays out of git. Nothing else in it changed."
        )
    if not _wrote_legacy:
        return None
    return (
        f"Wrote to {LEGACY_ENV_FILENAME}, which other tools read too, and set it to 0600.\n"
        f"  It stays in use because it also holds settings that are not zadctl's.\n"
        f"  Recommended: keep zadctl's settings in {ENV_FILENAME} instead. It is covered by\n"
        f"  the usual `.env*` ignore rule, so the token stays out of git.\n"
        f"  Move them with: grep '^ZAD_' {LEGACY_ENV_FILENAME} > {ENV_FILENAME} && "
        f"chmod 600 {ENV_FILENAME}"
    )


def legacy_files() -> list[Path]:
    """The files a previous version wrote under ~, if they are still there.

    They are no longer read. Saying so once beats letting someone watch a stored API key
    stop working with no explanation, which is exactly what silence looks like from the
    other side.

    `Path.home()` is asked here and not at import: it raises where the user has no passwd
    entry, and a note about files from an older version may not be what breaks every command.
    """
    try:
        directory = Path.home() / ".config" / "zad"
    except (RuntimeError, OSError):
        return []
    return [p for p in (directory / "config.toml", directory / "credentials.toml") if p.exists()]


def _git(*args: str) -> subprocess.CompletedProcess[bytes] | None:
    """One git command in the current directory. ``None`` when git cannot be asked."""
    try:
        return subprocess.run(["git", *args], capture_output=True, cwd=str(Path.cwd()), timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None


def is_git_ignored(path: Path | None = None) -> bool | None:
    """Whether git would ignore this .env. ``None`` when there is no git to ask."""
    result = _git("check-ignore", "-q", str(path or env_path()))
    if result is None:
        return None
    if result.returncode in (0, 1):
        return result.returncode == 0
    return None


def _is_git_tracked(path: Path) -> bool:
    """Whether the file is already in git, where an ignore rule no longer helps."""
    result = _git("ls-files", "--error-unmatch", str(path))
    return result is not None and result.returncode == 0


def _exclude_file() -> Path | None:
    """This working tree's private exclude file, wherever git keeps it.

    Asked of git rather than composed, because `.git` is a file pointing elsewhere in a
    worktree and in a submodule.

    `os.fsdecode` and not `.decode()`: a path is bytes on this platform, and in a linked
    worktree git answers with the main repo's path, which strict utf-8 then refuses to read.
    """
    result = _git("rev-parse", "--git-path", "info/exclude")
    if result is None or result.returncode != 0:
        return None
    name = os.fsdecode(result.stdout).rstrip("\n")
    return Path(name) if name else None


def _add_to_exclude(filename: str) -> bool:
    """Add one filename to `.git/info/exclude`, at most once. Whether that succeeded.

    `.git/info/exclude` and not `.gitignore`: it is local, is never committed, and changes
    no tracked file of anyone else's.

    `os.fsdecode` and not `read_text()`: a pattern in this file names a path, so it can hold
    bytes that are not utf-8, and a guard that raises there defeats what it is guarding.
    """
    exclude = _exclude_file()
    if exclude is None:
        return False
    try:
        existing = os.fsdecode(exclude.read_bytes()) if exclude.exists() else ""
        patterns = [line.strip() for line in existing.splitlines() if not line.strip().startswith("#")]
        if filename not in patterns:
            exclude.parent.mkdir(parents=True, exist_ok=True)
            prefix = "" if not existing or existing.endswith("\n") else "\n"
            with exclude.open("a") as handle:
                handle.write(f"{prefix}{filename}\n")
    except OSError:
        return False
    return True


def _guard_git_ignore(path: Path) -> None:
    """Make sure git ignores the file we just wrote a secret to, and say so.

    Never fatal: the command the user asked for has already done its work, and a token
    that is merely unignored is not worth failing over.
    """
    global _git_ignore_reported
    if _git_ignore_reported or is_git_ignored(path) is not False:
        return

    from zad_cli.output.formatter import err_console

    _git_ignore_reported = True
    if _is_git_tracked(path):
        err_console.print(
            f"[yellow]! {path.name} is tracked by git and holds a secret. An ignore rule no longer\n"
            f"  helps: remove it from git, then rotate the secret with `zadctl logout` and\n"
            f"  `zadctl login`.[/yellow]"
        )
        return

    if _add_to_exclude(path.name) and is_git_ignored(path):
        err_console.print(
            f"[yellow]! {path.name} was not git-ignored here; added it to .git/info/exclude so the\n"
            f"  secret stays out of commits.[/yellow]"
        )
        return

    err_console.print(
        f"[yellow]! {path.name} holds a secret and git does not ignore it here. zadctl could not\n"
        f"  make it ignored -- add this line to .gitignore yourself, and look for a rule\n"
        f"  that un-ignores it:\n"
        f"    {path.name}[/yellow]"
    )


_git_ignore_reported = False
