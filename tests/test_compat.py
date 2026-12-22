"""Whether this zadctl and the API still fit together: the platform says so, the CLI listens.

The contract is the one proposed for the Operations Manager in RIG-Cluster#353, not live
yet: `User-Agent: zadctl/<version>` on every request, `426` with `minimum` and `upgrade` below
the supported minimum, the `X-ZADCTL-Recommended` header when a newer version is advised, and
both limits under `clients.zadctl` in the public `/version`.
"""

from __future__ import annotations

import json

import httpx
import pytest
import respx
from typer.testing import CliRunner

from zad_cli import __version__, auth, compat
from zad_cli.api import registry, spec
from zad_cli.api.client import ZadClient
from zad_cli.cli import app

runner = CliRunner()
API = "https://api.example.com/api"
WEB = "https://api.example.com"
KC = "https://keycloak.test.example"
ISSUER = f"{KC}/realms/operations-manager"

TOO_OLD = {
    "detail": "zadctl 0.1.0 wordt niet meer ondersteund",
    "client": "zadctl",
    "version": "0.1.0",
    "minimum": "99.0.0",
    "upgrade": "https://example.org/upgrade",
}


@pytest.fixture(autouse=True)
def _environment(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("ZAD_API_KEY", "test-key")
    monkeypatch.setenv("ZAD_PROJECT_ID", "p")
    monkeypatch.setenv("ZAD_API_URL", API)
    monkeypatch.setenv("ZAD_KEYCLOAK_URL", KC)
    compat._reset()
    yield
    compat._reset()


def run(*args: str):
    return runner.invoke(app, list(args))


# --- Comparing versions ---


@pytest.mark.parametrize(
    ("current", "required", "expected"),
    [
        ("0.14.1", "0.15.0", True),
        ("0.14.1", "0.14.1", False),
        ("0.15.0", "0.14.9", False),
        ("0.9.0", "0.10.0", True),  # numbers, not strings
        ("0.14.1", "0.15", False),  # a limit that is not X.Y.Z is not guessed at
        ("0.14.1+local", "99.0.0", False),  # nor is a version of ours that is not X.Y.Z
        ("0.14.1", None, False),
        ("0.14.1", "nonsense", False),
    ],
)
def test_below_compares_numbers_and_never_guesses(current, required, expected):
    assert compat.below(required, current) is expected


# --- Who is asking ---


@respx.mock
def test_api_requests_say_which_zadctl_sent_them():
    route = respx.get(f"{API}/v2/projects/p").mock(return_value=httpx.Response(200, json={}))
    ZadClient(api_url=API, api_key="k").project_detail("p")
    assert route.calls[0].request.headers["User-Agent"] == f"zadctl/{__version__}"


@respx.mock
def test_the_version_endpoint_is_asked_as_zadctl_too():
    route = respx.get(f"{WEB}/version").mock(return_value=httpx.Response(200, json={"name": "ZAD"}))
    ZadClient(api_url=API, api_key="k").server_version()
    assert route.calls[0].request.headers["User-Agent"] == f"zadctl/{__version__}"


@respx.mock
def test_the_catalog_is_asked_as_zadctl_too(monkeypatch: pytest.MonkeyPatch):
    """Behaviour, not decoration: the header is what lets the platform answer the catalog with a 426."""
    monkeypatch.delenv("ZAD_CATALOG_OFFLINE")
    route = respx.get(f"{API}/v2/services").mock(return_value=httpx.Response(200, json={"services": []}))
    registry.load_catalog(API, refresh=True)
    assert route.calls[0].request.headers["User-Agent"] == f"zadctl/{__version__}"


@respx.mock
def test_the_live_spec_is_asked_as_zadctl_too(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("ZAD_CATALOG_OFFLINE")
    route = respx.get(f"{WEB}/openapi.json").mock(return_value=httpx.Response(200, json={"paths": {}}))
    spec.load_live_spec(API, refresh=True)
    assert route.calls[0].request.headers["User-Agent"] == f"zadctl/{__version__}"


@respx.mock
def test_keycloak_is_asked_as_zadctl_too():
    discovery = respx.get(f"{ISSUER}/.well-known/openid-configuration").mock(
        return_value=httpx.Response(
            200,
            json={
                "issuer": ISSUER,
                "token_endpoint": f"{ISSUER}/protocol/openid-connect/token",
                "authorization_endpoint": f"{ISSUER}/protocol/openid-connect/auth",
            },
        )
    )
    token = respx.post(f"{ISSUER}/protocol/openid-connect/token").mock(return_value=httpx.Response(400, json={}))
    endpoints = auth.Endpoints.discover(ISSUER)
    auth._post(endpoints.token, {"grant_type": "refresh_token"})
    assert discovery.calls[0].request.headers["User-Agent"] == f"zadctl/{__version__}"
    assert token.calls[0].request.headers["User-Agent"] == f"zadctl/{__version__}"


# --- Below the minimum: 426 ---


@respx.mock
def test_a_426_names_the_minimum_and_how_to_upgrade():
    route = respx.get(f"{API}/v2/projects/p").mock(return_value=httpx.Response(426, json=TOO_OLD))
    result = run("project", "describe")
    output = " ".join(result.output.split())
    assert result.exit_code == 1
    assert f"zadctl {__version__} is too old for this API, at least 99.0.0 is needed" in output
    assert "https://example.org/upgrade" in output
    assert route.call_count == 1  # an old version does not get younger by asking again


@respx.mock
def test_a_426_in_json_is_an_object_ci_can_branch_on():
    respx.get(f"{API}/v2/projects/p").mock(return_value=httpx.Response(426, json=TOO_OLD))
    result = run("-o", "json", "project", "describe")
    error = json.loads(result.stdout)
    assert result.exit_code == 1
    assert error["fault"] == "UserConfig"
    assert error["status_code"] == 426


@respx.mock
def test_a_426_without_a_readable_body_still_has_the_header():
    respx.get(f"{API}/v2/projects/p").mock(
        return_value=httpx.Response(426, text="Upgrade Required", headers={"X-ZADCTL-Minimum": "98.0.0"})
    )
    result = run("project", "describe")
    assert "at least 98.0.0 is needed" in " ".join(result.output.split())


# --- One way to upgrade, wherever it is said ---


UPGRADE_ADVICE = (
    "Upgrade the way you installed it: download the binary again from "
    "https://github.com/RijksICTGilde/zad-cli/releases/latest, "
    "or run `uv tool upgrade zad-cli` for an install with uv."
)


@respx.mock
def test_every_too_old_message_gives_the_same_upgrade_advice(monkeypatch: pytest.MonkeyPatch, capsys):
    """The 426, the login refusal and the recommendation say one thing, the link the platform uses."""
    advice = UPGRADE_ADVICE
    body = {key: value for key, value in TOO_OLD.items() if key != "upgrade"}
    respx.get(f"{API}/v2/projects/p").mock(return_value=httpx.Response(426, json=body))
    assert advice in " ".join(run("project", "describe").output.split())

    monkeypatch.delenv("ZAD_CATALOG_OFFLINE")
    respx.get(f"{WEB}/version").mock(
        return_value=httpx.Response(200, json={"clients": {"zadctl": {"minimum": "99.0.0", "recommended": None}}})
    )
    assert advice in " ".join(run("login").output.split())

    compat.say_recommended("99.0.0")
    assert advice in " ".join(capsys.readouterr().err.split())


# --- Below the recommendation: a warning, once ---


@respx.mock
def test_the_recommendation_is_said_once_per_run(capsys: pytest.CaptureFixture[str]):
    respx.get(f"{API}/v2/projects/p").mock(
        return_value=httpx.Response(200, json={}, headers={"X-ZADCTL-Recommended": "99.0.0"})
    )
    client = ZadClient(api_url=API, api_key="k")
    client.project_detail("p")
    client.project_detail("p")
    err = " ".join(capsys.readouterr().err.split())
    assert err.count("99.0.0 is recommended for this API") == 1


@respx.mock
def test_no_warning_when_this_version_already_is_the_recommended_one(capsys: pytest.CaptureFixture[str]):
    respx.get(f"{API}/v2/projects/p").mock(
        return_value=httpx.Response(200, json={}, headers={"X-ZADCTL-Recommended": __version__})
    )
    ZadClient(api_url=API, api_key="k").project_detail("p")
    assert "recommended" not in capsys.readouterr().err


# --- Before signing in ---


def _keycloak_route():
    return respx.get(f"{ISSUER}/.well-known/openid-configuration").mock(return_value=httpx.Response(500))


@respx.mock
def test_login_refuses_a_version_below_the_minimum_before_keycloak(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("ZAD_CATALOG_OFFLINE")
    respx.get(f"{WEB}/version").mock(
        return_value=httpx.Response(200, json={"name": "ZAD", "clients": {"zadctl": {"minimum": "99.0.0"}}})
    )
    keycloak = _keycloak_route()
    result = run("login")
    assert result.exit_code == 1
    assert "too old for this API, at least 99.0.0 is needed" in " ".join(result.output.split())
    assert not keycloak.called


@respx.mock
def test_login_warns_below_the_recommendation_and_goes_on(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("ZAD_CATALOG_OFFLINE")
    respx.get(f"{WEB}/version").mock(
        return_value=httpx.Response(200, json={"clients": {"zadctl": {"minimum": None, "recommended": "99.0.0"}}})
    )
    keycloak = _keycloak_route()
    result = run("login")
    assert "99.0.0 is recommended for this API" in " ".join(result.output.split())
    assert keycloak.called


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(200, json={"name": "ZAD", "version": "abc123"}),  # an older server
        httpx.Response(404),
        httpx.Response(200, text="not json"),
    ],
)
@respx.mock
def test_login_goes_on_when_the_server_says_nothing_about_it(monkeypatch: pytest.MonkeyPatch, answer):
    monkeypatch.delenv("ZAD_CATALOG_OFFLINE")
    respx.get(f"{WEB}/version").mock(return_value=answer)
    keycloak = _keycloak_route()
    run("login")
    assert keycloak.called


@respx.mock
def test_login_goes_on_when_the_version_endpoint_is_unreachable(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("ZAD_CATALOG_OFFLINE")
    respx.get(f"{WEB}/version").mock(side_effect=httpx.ConnectError("no route"))
    keycloak = _keycloak_route()
    run("login")
    assert keycloak.called


# --- What `zadctl version` shows ---


@respx.mock
def test_version_shows_the_limits_the_server_gives():
    respx.get(f"{WEB}/version").mock(
        return_value=httpx.Response(
            200, json={"name": "ZAD", "clients": {"zadctl": {"minimum": "0.1.0", "recommended": "0.2.0"}}}
        )
    )
    info = json.loads(run("-o", "json", "version").stdout)
    assert info["server"]["zadctl"] == {"minimum": "0.1.0", "recommended": "0.2.0"}


@pytest.mark.parametrize(
    "server",
    [
        {"name": "ZAD"},  # an older server
        {"name": "ZAD", "clients": {"zadctl": {"minimum": None, "recommended": None}}},  # limits not set
    ],
)
@respx.mock
def test_version_leaves_the_limits_out_when_there_are_none(server):
    respx.get(f"{WEB}/version").mock(return_value=httpx.Response(200, json=server))
    info = json.loads(run("-o", "json", "version").stdout)
    assert "zadctl" not in info["server"]


@respx.mock
def test_version_shows_only_the_limit_that_is_set():
    respx.get(f"{WEB}/version").mock(
        return_value=httpx.Response(200, json={"clients": {"zadctl": {"minimum": None, "recommended": "0.2.0"}}})
    )
    info = json.loads(run("-o", "json", "version").stdout)
    assert info["server"]["zadctl"] == {"recommended": "0.2.0"}


# --- Below the minimum, on the catalog ---
#
# The catalog is fetched without a key and falls back to a cache or the bundled snapshot
# when the API does not answer. A 426 is an answer: it must not become "the API did not
# answer, point at another api_url", which sends someone to fix the wrong thing.


def _catalog_says_too_old(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ZAD_CATALOG_OFFLINE")
    respx.get(f"{API}/v2/services").mock(return_value=httpx.Response(426, json=TOO_OLD))
    respx.get(url__startswith=f"{API}/v2/services/").mock(return_value=httpx.Response(426, json=TOO_OLD))
    # Outside /api/, so the platform never answers it with a 426.
    respx.get(f"{WEB}/openapi.json").mock(return_value=httpx.Response(404))


@pytest.mark.parametrize(
    "args",
    [
        ("service", "list"),
        ("service", "describe", "postgresql-database"),
        ("guide",),
    ],
)
@respx.mock
def test_a_426_on_the_catalog_says_too_old_not_unreachable(monkeypatch: pytest.MonkeyPatch, args):
    _catalog_says_too_old(monkeypatch)
    result = run("--refresh-catalog", *args)
    output = " ".join(result.output.split())
    assert result.exit_code == 1
    assert f"zadctl {__version__} is too old for this API, at least 99.0.0 is needed" in output
    assert "did not answer" not in output
    assert "bundled service catalog" not in output


@respx.mock
def test_a_426_on_the_catalog_in_json_is_the_same_object(monkeypatch: pytest.MonkeyPatch):
    _catalog_says_too_old(monkeypatch)
    result = run("-o", "json", "--refresh-catalog", "service", "list")
    error = json.loads(result.stdout)
    assert result.exit_code == 1
    assert error["fault"] == "UserConfig"
    assert error["status_code"] == 426


@respx.mock
def test_a_426_on_one_service_is_not_hidden_behind_a_cached_catalog(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("ZAD_CATALOG_OFFLINE")
    snapshot = json.loads(registry.SNAPSHOT_PATH.read_text())
    respx.get(f"{API}/v2/services").mock(return_value=httpx.Response(200, json=snapshot))
    respx.get(f"{API}/v2/services/postgresql-database").mock(return_value=httpx.Response(426, json=TOO_OLD))
    respx.get(f"{WEB}/openapi.json").mock(return_value=httpx.Response(404))
    result = run("service", "describe", "postgresql-database")
    assert result.exit_code == 1
    assert "too old for this API" in " ".join(result.output.split())
