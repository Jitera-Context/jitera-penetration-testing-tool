"""A coverage row names an entry point of the scan's asset list by its operationId."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from strix.jitera import brand
from strix.jitera.asset_map import (
    ASSET_FILE_VAR,
    AssetMap,
    Operation,
    asset_file,
    load_asset_map,
    surface_key,
)
from strix.report.state import ReportState, set_global_report_state
from strix.tools.coverage.tools import (
    _record_impl,
    get_coverage_entries,
    hydrate_coverage_from_disk,
)


if TYPE_CHECKING:
    from collections.abc import Iterator


# The asset list of the AI Controller's own template tests, as its asset step
# writes it (deploy/secharness/agent/assets/testdata/ in the AI Controller at
# 59fd96b7f3): openapi.yaml, asyncapi.yaml and the canonical asset-list.json.
TESTDATA = Path(__file__).parent / "testdata" / "asset_list"


@pytest.fixture
def assets(monkeypatch: pytest.MonkeyPatch) -> AssetMap:
    monkeypatch.setenv(ASSET_FILE_VAR, str(TESTDATA / "openapi.yaml"))
    loaded = load_asset_map()
    assert loaded is not None
    return loaded


@pytest.fixture
def jitera(tmp_path: Path) -> Iterator[None]:
    hydrate_coverage_from_disk(tmp_path)
    brand.activate(brand.JITERA)
    yield
    # tests/jitera/conftest.py restores UPSTREAM after every test


def _record(surface: str, **overrides: Any) -> dict[str, Any]:
    kwargs = {
        "surface": surface,
        "risk_area": "WSTG-ATHZ-04",
        "outcome": "no_issue_found",
        "evidence": "Two tenants tested; both received 403.",
        "agent_id": "agent-1",
        "agent_name": "authz-tester",
    }
    kwargs.update(overrides)
    return _record_impl(**kwargs)


def test_no_asset_file_no_asset_list(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(ASSET_FILE_VAR, raising=False)
    assert asset_file() is None
    assert load_asset_map() is None

    monkeypatch.setenv(ASSET_FILE_VAR, str(tmp_path / "missing.yaml"))
    assert load_asset_map() is None

    not_openapi = tmp_path / "notes.yaml"
    not_openapi.write_text("title: notes\n", encoding="utf-8")
    monkeypatch.setenv(ASSET_FILE_VAR, str(not_openapi))
    assert load_asset_map() is None

    broken = tmp_path / "broken.yaml"
    broken.write_text("openapi: [unclosed\n", encoding="utf-8")
    monkeypatch.setenv(ASSET_FILE_VAR, str(broken))
    assert load_asset_map() is None


def test_the_list_holds_every_operation_and_channel(assets: AssetMap) -> None:
    listed = json.loads((TESTDATA / "asset-list.json").read_text(encoding="utf-8"))
    names = {operation["operation_id"] for operation in listed["operations"]}

    # Named as the asset list names them. OpenAPI holds one operation per path and
    # method, so web_health (GET /healthz on a second host) is in the JSON list only.
    assert set(assets.operations) == names - {"web_health"}
    assert assets.operations["getKey"].hosts == ("api.shop.example.com",)
    assert assets.operations["screenKeys"].hosts == ("shop.example.com",)
    assert assets.operations["notices"].path == "/ws/notices"
    assert assets.operations["wsLegacyWs"].path == "/legacy/ws"


@pytest.mark.parametrize(
    ("surface", "channel"),
    [
        ("notices", "notices"),
        ("notices_send", "notices"),
        ("NOTICES_SEND", "notices"),
        ("notices_receive", "notices"),
        ("wsLegacyWs_receive", "wsLegacyWs"),
    ],
)
def test_a_channel_is_named_by_its_channel_id(assets: AssetMap, surface: str, channel: str) -> None:
    assert surface_key(assets, surface) == (channel, None)


@pytest.mark.parametrize(("surface", "key"), [("getKey", "getKey"), (" getkey ", "getKey")])
def test_an_operation_id_is_the_surface(assets: AssetMap, surface: str, key: str) -> None:
    assert surface_key(assets, surface) == (key, None)


@pytest.mark.parametrize(
    "surface",
    [
        "GET /api/keys/123",
        "get https://api.shop.example.com/api/keys/7?expand=1",
        "/settings/keys/",
        "wss://api.shop.example.com/ws/notices",
    ],
)
def test_a_listed_path_is_refused_with_its_operation_id(assets: AssetMap, surface: str) -> None:
    key, error = surface_key(assets, surface)

    assert key == surface.strip()
    assert error is not None
    assert "operationId" in error


def test_a_path_two_operations_share_names_both(assets: AssetMap) -> None:
    _key, error = surface_key(assets, "/api/keys/9")

    assert error is not None
    assert "getKey (GET /api/keys/{id})" in error
    assert "deleteKey (DELETE /api/keys/{id})" in error


@pytest.mark.parametrize(
    "surface",
    [
        "POST /api/keys/9",
        "GET /api/unlisted",
        "https://shop.example.com/api/keys/1",
        "api.shop.example.com",
        "shop.example.com:443",
    ],
)
def test_what_the_list_does_not_hold_keeps_its_own_name(assets: AssetMap, surface: str) -> None:
    assert surface_key(assets, surface) == (surface, None)


@pytest.mark.parametrize(
    "surface", ["shop.example.com", "API.shop.example.com", "admin.shop.example.com:8443"]
)
def test_a_host_of_the_target_is_a_surface(assets: AssetMap, surface: str) -> None:
    # The list's servers and its title (the target) name its hosts.
    assert assets.hosts == frozenset({"shop.example.com", "api.shop.example.com"})
    assert surface_key(assets, surface) == (surface, None)


@pytest.mark.parametrize("surface", ["session.py", "KeysController.show", "getKey.v2"])
def test_a_dotted_word_is_not_a_host(assets: AssetMap, surface: str) -> None:
    key, error = surface_key(assets, surface)

    assert key == surface
    assert error is not None
    assert "not the target's (api.shop.example.com, shop.example.com)" in error
    assert "a check of the code alone by its repository file (<repository>/<path>)" in error


@pytest.mark.parametrize(
    "surface",
    [
        "shop-api/config/secrets.yml",
        "./web/.env",
        "legacy/app/models/user.rb:12-30",
        "shop-api/.github/workflows/ci.yml",
    ],
)
def test_a_repository_file_is_a_surface(assets: AssetMap, surface: str) -> None:
    assert surface_key(assets, surface) == (surface, None)


@pytest.mark.parametrize("surface", ["api/keys/9", "api.shop.example.com/api/keys/1"])
def test_a_listed_path_is_not_taken_for_a_file(assets: AssetMap, surface: str) -> None:
    _key, error = surface_key(assets, surface)

    assert error is not None
    assert "getKey (GET /api/keys/{id})" in error


def test_a_host_of_the_scans_targets_is_a_surface(assets: AssetMap) -> None:
    assert surface_key(assets, "cdn.other.example.net")[1] is not None
    assert surface_key(assets, "cdn.other.example.net", ("other.example.net",)) == (
        "cdn.other.example.net",
        None,
    )


def test_a_path_is_found_among_20000_operations_without_rescanning_them() -> None:
    # The asset list's bound. Each path's template is built once with the list,
    # not per lookup (an LRU cache smaller than the path count recompiled them all).
    operations = {
        f"op{i}": Operation(
            f"op{i}",
            "GET" if i % 2 else "POST",
            f"/api/res{i // 2}/{{id}}/items/{{itemId}}" if i // 2 % 2 == 0 else f"/api/res{i // 2}",
            ("api.shop.example.com",),
        )
        for i in range(20_000)
    }
    assets = AssetMap(Path("openapi.yaml"), operations)
    started = time.perf_counter()

    for _ in range(50):
        assert surface_key(assets, "GET /api/unlisted/1")[1] is None
        assert [op.operation_id for op in assets.find_path("GET", "/api/res4998/7/items/3")] == [
            "op9997"
        ]
        assert [op.operation_id for op in assets.find_path("", "/api/res5001")] == [
            "op10002",
            "op10003",
        ]
    assert time.perf_counter() - started < 1.0


def test_words_are_refused_with_the_closest_operations(assets: AssetMap) -> None:
    key, error = surface_key(assets, "keys settings page")

    assert key == "keys settings page"
    assert error is not None
    assert "The closest operations: screenKeys (GET /settings/keys)" in error


@pytest.mark.usefixtures("assets", "jitera")
def test_coverage_rows_use_the_lists_names() -> None:
    assert _record("getKey")["success"] is True
    refused = _record("GET /api/keys/2", risk_area="WSTG-ATHZ-02")
    assert _record("GET /internal/metrics", risk_area="WSTG-CONF-05")["success"] is True
    assert _record("notices_send", risk_area="WSTG-CLNT-10")["success"] is True
    refused_channel = _record("wss://api.shop.example.com/ws/notices", risk_area="WSTG-ATHZ-02")

    assert refused["success"] is False
    assert "surface='getKey'" in refused["errors"][0]
    assert refused_channel["success"] is False
    assert "surface='notices'" in refused_channel["errors"][0]
    assert [entry["surface"] for entry in get_coverage_entries()] == [
        "getKey",
        "GET /internal/metrics",
        "notices",
    ]


@pytest.mark.usefixtures("assets", "jitera")
def test_a_row_takes_a_host_of_the_scans_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    state = ReportState(run_name="test-run")
    state.set_scan_config(
        {
            "targets": [
                {"type": "web_application", "details": {"target_url": "https://other.example.net/"}}
            ]
        }
    )
    set_global_report_state(state)
    try:
        assert _record("cdn.other.example.net", risk_area="WSTG-CONF-10")["success"] is True
        assert _record("session.py", risk_area="WSTG-CONF-10")["success"] is False
    finally:
        set_global_report_state(None)


@pytest.mark.usefixtures("assets")
def test_upstream_ignores_the_asset_list(tmp_path: Path) -> None:
    hydrate_coverage_from_disk(tmp_path)

    assert _record("GET /api/keys/2", risk_area="IDOR")["success"] is True
