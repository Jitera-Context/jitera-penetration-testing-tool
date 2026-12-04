"""A coverage row names the OWASP WSTG 4.2 test it ran by its id (Jitera fork)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest

from strix.jitera import brand
from strix.jitera.coverage_keys import closest_wstg, risk_area_key
from strix.tools.coverage.tools import (
    _record_impl,
    get_coverage_entries,
    hydrate_coverage_from_disk,
)


if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


@pytest.fixture(autouse=True)
def coverage_store(tmp_path: Path) -> Path:
    hydrate_coverage_from_disk(tmp_path)
    return tmp_path


@pytest.fixture
def jitera() -> Iterator[None]:
    brand.activate(brand.JITERA)
    yield
    # tests/jitera/conftest.py restores UPSTREAM after every test


def _record(**overrides: str) -> dict[str, Any]:
    kwargs = {
        "surface": "getKey",
        "risk_area": "WSTG-ATHZ-04",
        "outcome": "no_issue_found",
        "evidence": "Two tenants tested; both received 403.",
        "agent_id": "agent-1",
        "agent_name": "authz-tester",
    }
    kwargs.update(overrides)
    return _record_impl(**kwargs)


@pytest.mark.usefixtures("jitera")
@pytest.mark.parametrize(
    "risk_area",
    ["WSTG-ATHZ-04", "wstg-athz-04", "WSTG-v42-ATHZ-04", "WSTG-ATHZ-04 (keys across teams)"],
)
def test_a_row_is_keyed_by_the_test_id(risk_area: str) -> None:
    assert _record(risk_area=risk_area)["success"] is True

    assert get_coverage_entries()[0]["risk_area"] == "WSTG-ATHZ-04"


@pytest.mark.usefixtures("jitera")
def test_words_are_refused_with_the_closest_tests() -> None:
    result = _record(risk_area="SQL injection")

    assert result["success"] is False
    assert get_coverage_entries() == []
    (error,) = result["errors"]
    assert "not an OWASP WSTG 4.2 test id" in error
    assert "The closest: WSTG-INPV-05 (Testing for SQL Injection)" in error


@pytest.mark.usefixtures("jitera")
def test_two_spellings_of_one_test_are_one_row() -> None:
    assert _record(risk_area="WSTG-ATHZ-04")["success"] is True

    second = _record(risk_area="wstg-athz-04", outcome="ruled_out", evidence="Checked again.")

    assert second["success"] is False
    assert len(get_coverage_entries()) == 1


@pytest.mark.usefixtures("jitera")
def test_one_row_names_one_test() -> None:
    result = _record(risk_area="WSTG-ATHZ-04, WSTG-ATHZ-02")

    assert result["success"] is False
    assert "more than one WSTG test" in result["errors"][0]


@pytest.mark.usefixtures("jitera")
def test_an_id_the_guide_does_not_define_is_refused() -> None:
    result = _record(risk_area="WSTG-ATHZ-05")

    assert result["success"] is False
    assert "WSTG-ATHZ-04" in result["errors"][0]


def test_upstream_keeps_free_text_risk_areas() -> None:
    assert brand.current() is brand.UPSTREAM

    assert _record(risk_area="IDOR / object-level authorization")["success"] is True
    assert get_coverage_entries()[0]["risk_area"] == "IDOR / object-level authorization"


@pytest.mark.parametrize(
    ("text", "first"),
    [
        ("SQL injection", "WSTG-INPV-05"),
        ("IDOR", "WSTG-ATHZ-04"),
        ("SSRF", "WSTG-INPV-19"),
        ("Stored XSS", "WSTG-INPV-02"),
        ("CORS misconfiguration", "WSTG-CLNT-07"),
        ("WSTG-AUTHZ-04", "WSTG-ATHZ-04"),
        ("account lockout", "WSTG-ATHN-03"),
        ("GraphQL introspection", "WSTG-APIT-01"),
    ],
)
def test_the_closest_tests_come_first(text: str, first: str) -> None:
    closest = closest_wstg(text)

    assert closest[0] == first
    assert len(closest) <= 5


def test_nothing_close_gives_examples() -> None:
    assert closest_wstg("zzqx") == []

    key, error = risk_area_key("zzqx")

    assert key == "zzqx"
    assert error is not None
    assert '"WSTG-ATHZ-04"' in error
