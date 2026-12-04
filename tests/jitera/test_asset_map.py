"""A coverage row names an entry point of the scan's asset list by its operationId."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest

from strix.jitera import brand
from strix.jitera.asset_map import ASSET_FILE_VAR, asset_file, load_asset_map, surface_key
from strix.tools.coverage.tools import (
    _record_impl,
    get_coverage_entries,
    hydrate_coverage_from_disk,
)


if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from strix.jitera.asset_map import AssetMap


# The shape the AI Controller's asset step writes (resources/assets/).
_OPENAPI = """\
openapi: "3.1.0"
info: {title: shop.example.com, version: "shop-api@abc"}
servers:
  - url: "https://shop.example.com"
  - url: "https://api.shop.example.com"
components:
  securitySchemes:
    session: {type: apiKey, in: cookie, name: sid, description: "signed-in customer"}
paths:
  "/api/keys/{id}":
    get:
      operationId: getKey
      tags: ["shop api", api]
      servers: [{url: "https://api.shop.example.com"}]
      security: [{session: []}]
      x-wstg: [WSTG-ATHZ-04]
    delete:
      operationId: deleteKey
      servers: [{url: "https://api.shop.example.com"}]
  "/settings/keys":
    get:
      operationId: screenKeys
      tags: [storefront, screen]
  "/hooks/stripe":
    post:
      operationId: stripeHook
"""
_ASYNCAPI = """\
asyncapi: "3.0.0"
channels:
  notices:
    address: "/ws/notices"
operations:
  notices_send:
    action: send
    channel: {"$ref": "#/channels/notices"}
"""


@pytest.fixture
def assets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AssetMap:
    folder = tmp_path / "assets"
    folder.mkdir()
    (folder / "openapi.yaml").write_text(_OPENAPI, encoding="utf-8")
    (folder / "asyncapi.yaml").write_text(_ASYNCAPI, encoding="utf-8")
    monkeypatch.setenv(ASSET_FILE_VAR, str(folder / "openapi.yaml"))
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
    assert set(assets.operations) == {
        "getKey",
        "deleteKey",
        "screenKeys",
        "stripeHook",
        "notices_send",
    }
    assert assets.operations["getKey"].hosts == ("api.shop.example.com",)
    assert assets.operations["screenKeys"].hosts == ("shop.example.com", "api.shop.example.com")
    assert assets.operations["notices_send"].path == "/ws/notices"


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


def test_words_are_refused_with_the_closest_operations(assets: AssetMap) -> None:
    key, error = surface_key(assets, "keys settings page")

    assert key == "keys settings page"
    assert error is not None
    assert "The closest operations: screenKeys (GET /settings/keys)" in error


@pytest.mark.usefixtures("assets", "jitera")
def test_coverage_rows_use_the_lists_names() -> None:
    assert _record("getKey")["success"] is True
    refused = _record("GET /api/keys/2", risk_area="WSTG-ATHZ-02")
    assert _record("GET /internal/debug", risk_area="WSTG-CONF-05")["success"] is True

    assert refused["success"] is False
    assert "surface='getKey'" in refused["errors"][0]
    assert [entry["surface"] for entry in get_coverage_entries()] == [
        "getKey",
        "GET /internal/debug",
    ]


@pytest.mark.usefixtures("assets")
def test_upstream_ignores_the_asset_list(tmp_path: Path) -> None:
    hydrate_coverage_from_disk(tmp_path)

    assert _record("GET /api/keys/2", risk_area="IDOR")["success"] is True
