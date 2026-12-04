"""A vulnerability report is rated with CVSS v4.0 (Jitera fork)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest

from strix.jitera import brand
from strix.jitera.report_cvss import CVSS_VERSION, read_cvss_vector
from strix.report.state import ReportState, set_global_report_state
from strix.tools.reporting.tool import (
    _collect_update_changes,
    _do_create,
    _do_update,
    create_vulnerability_report,
    update_vulnerability_report,
)


if TYPE_CHECKING:
    from pathlib import Path


_CRITICAL = "CVSS:4.0/AV:N/AC:L/AT:N/PR:N/UI:N/VC:H/VI:H/VA:H/SC:N/SI:N/SA:N"
_HIGH = "CVSS:4.0/AV:N/AC:L/AT:N/PR:L/UI:N/VC:H/VI:L/VA:N/SC:N/SI:N/SA:N"
_CVSS31 = {
    "attack_vector": "N",
    "attack_complexity": "L",
    "privileges_required": "L",
    "user_interaction": "N",
    "scope": "U",
    "confidentiality": "H",
    "integrity": "H",
    "availability": "N",
}


@pytest.fixture
def report_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ReportState:
    monkeypatch.chdir(tmp_path)
    state = ReportState(run_name="test-run")
    set_global_report_state(state)
    return state


def _fields(**overrides: Any) -> dict[str, Any]:
    fields: dict[str, Any] = {
        "title": "Any member reads another organization's order",
        "description": "The order API does not check the owner.",
        "impact": "Order data leak.",
        "target": "https://app.example.com",
        "technical_analysis": "No owner check.",
        "poc_description": "1. GET another order id",
        "poc_script_code": "GET /api/orders/2",
        "remediation_steps": "Check the owner.",
        "evidence": "Another org's order is returned.",
        "assumptions": "A member account.",
        "counterevidence": "None found.",
        "confidence": "high",
        "severity_change_conditions": "Lower if ids cannot be guessed.",
        "fix_effort": "low",
        "endpoint": "/api/orders/{id}",
        "method": "GET",
        "cve": None,
        "cwe": "CWE-639",
        "code_locations": None,
    }
    return {**fields, **overrides}


@pytest.mark.parametrize(
    ("vector", "score", "severity"),
    [
        (_CRITICAL, 9.3, "critical"),
        ("CVSS:4.0/AV:N/AC:L/AT:N/PR:N/UI:N/VC:H/VI:N/VA:N/SC:N/SI:N/SA:N", 8.7, "high"),
        ("CVSS:4.0/AV:N/AC:L/AT:N/PR:N/UI:A/VC:N/VI:N/VA:N/SC:L/SI:L/SA:N", 5.1, "medium"),
        ("CVSS:4.0/AV:P/AC:H/AT:P/PR:H/UI:A/VC:L/VI:N/VA:N/SC:N/SI:N/SA:N", 1.0, "low"),
        ("CVSS:4.0/AV:N/AC:L/AT:N/PR:N/UI:N/VC:N/VI:N/VA:N/SC:N/SI:N/SA:N", 0.0, "info"),
    ],
)
def test_the_score_and_rating_come_from_the_vector(
    vector: str, score: float, severity: str
) -> None:
    rating, errors = read_cvss_vector(vector)
    assert errors == []
    assert rating is not None
    assert (rating.score, rating.severity, rating.vector) == (score, severity, vector)


def test_the_vector_is_written_in_the_specifications_order() -> None:
    rating, errors = read_cvss_vector(
        " cvss:4.0/SA:N/si:n/SC:N/VA:H/VI:H/VC:H/UI:N/PR:N/AT:N/AC:L/ AV:N "
    )
    assert errors == []
    assert rating is not None
    assert rating.vector == _CRITICAL
    rating, errors = read_cvss_vector(_CRITICAL.removeprefix("CVSS:4.0/"))
    assert rating is not None
    assert rating.vector == _CRITICAL


@pytest.mark.parametrize(
    ("raw", "error"),
    [
        (None, "cvss_vector must be a CVSS v4.0 base vector"),
        ("  ", "cvss_vector must be a CVSS v4.0 base vector"),
        ("CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H", "is not a CVSS v4.0 vector"),
        ("AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H", "not CVSS v4.0 base metrics: 'S:U', 'C:H'"),
        (_CRITICAL + "/E:A", "not CVSS v4.0 base metrics: 'E:A'"),
        ("CVSS:4.0/AV:N/AC:L/AT:N/PR:N/UI:N", "missing VC, VI, VA, SC, SI, SA"),
        (_CRITICAL.replace("UI:N", "UI:R"), "UI must be one of N, P, A"),
        (_CRITICAL + "/AV:L", "AV is given twice"),
    ],
)
def test_a_vector_that_is_not_a_v4_base_vector_is_refused(raw: Any, error: str) -> None:
    rating, errors = read_cvss_vector(raw)
    assert rating is None
    assert len(errors) == 1
    assert error in errors[0]


def test_the_tools_take_a_cvss_v4_vector() -> None:
    create = create_vulnerability_report.params_json_schema
    assert "cvss_vector" in create["required"]
    assert "cvss_breakdown" not in create["properties"]
    assert "CVSS:4.0/" in create["properties"]["cvss_vector"]["description"]
    update = update_vulnerability_report.params_json_schema["properties"]
    assert "CVSS v4.0" in update["cvss_vector"]["description"]


async def test_a_report_records_its_cvss_v4_rating(report_state: ReportState) -> None:
    result = await _do_create(**_fields(), cvss_vector=_HIGH)
    assert result["success"] is True
    assert result["severity"] == "high"
    assert result["cvss_score"] == 7.1
    report = report_state.vulnerability_reports[0]
    assert report["cvss"] == 7.1
    assert report["severity"] == "high"
    assert report["cvss_vector"] == _HIGH
    assert report["cvss_version"] == CVSS_VERSION
    assert "cvss_breakdown" not in report


async def test_the_v4_vector_wins_over_a_v31_breakdown(report_state: ReportState) -> None:
    result = await _do_create(**_fields(), cvss_vector=_CRITICAL, cvss_breakdown=_CVSS31)
    assert result["success"] is True
    report = report_state.vulnerability_reports[0]
    assert (report["cvss"], report["cvss_vector"]) == (9.3, _CRITICAL)
    assert "cvss_breakdown" not in report


async def test_a_v31_breakdown_alone_is_still_read(report_state: ReportState) -> None:
    result = await _do_create(**_fields(), cvss_breakdown=_CVSS31)
    assert result["success"] is True
    report = report_state.vulnerability_reports[0]
    assert report["cvss"] == 8.1
    assert report["cvss_breakdown"] == _CVSS31
    assert "cvss_vector" not in report
    assert "cvss_version" not in report


async def test_a_report_without_a_rating_or_with_a_bad_one_is_refused(
    report_state: ReportState,
) -> None:
    unrated = await _do_create(**_fields())
    assert unrated["success"] is False
    assert any(e.startswith("cvss_vector must be a CVSS v4.0") for e in unrated["errors"])
    wrong = await _do_create(
        **_fields(), cvss_vector="CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H"
    )
    assert wrong["success"] is False
    assert report_state.vulnerability_reports == []


def test_a_revision_replaces_the_rating_with_its_vector() -> None:
    changes, errors = _collect_update_changes({"cvss_vector": _CRITICAL})
    assert errors == []
    assert changes == {
        "cvss_vector": _CRITICAL,
        "cvss_version": CVSS_VERSION,
        "cvss": 9.3,
        "severity": "critical",
    }
    changes, errors = _collect_update_changes({"cvss_vector": "AV:N"})
    assert changes == {}
    assert errors
    assert errors[0].startswith("cvss_vector: missing")
    changes, errors = _collect_update_changes({"cvss_vector": "null"})
    assert (changes, errors) == ({}, [])


async def test_a_v4_revision_drops_the_v31_breakdown(report_state: ReportState) -> None:
    await _do_create(**_fields(), cvss_breakdown=_CVSS31)
    result = _do_update(
        report_id="vuln-0001", update_reason="Rated with CVSS v4.0.", fields={"cvss_vector": _HIGH}
    )
    assert result["success"] is True
    report = report_state.vulnerability_reports[0]
    assert (report["cvss"], report["cvss_vector"], report["cvss_version"]) == (7.1, _HIGH, "4.0")
    assert "cvss_breakdown" not in report

    result = _do_update(
        report_id="vuln-0001",
        update_reason="Back to the v3.1 form.",
        fields={"cvss_breakdown": _CVSS31},
    )
    assert result["success"] is True
    report = report_state.vulnerability_reports[0]
    assert report["cvss_breakdown"] == _CVSS31
    assert "cvss_vector" not in report
    assert "cvss_version" not in report


async def test_under_jitera_a_dynamic_finding_is_not_re_rated_in_v31(
    report_state: ReportState,
) -> None:
    brand.activate(brand.JITERA)
    await _do_create(**_fields(), cvss_vector=_HIGH)

    result = _do_update(
        report_id="vuln-0001",
        update_reason="Back to the v3.1 form.",
        fields={"cvss_breakdown": _CVSS31},
    )

    assert result["success"] is False
    assert result["errors"][0].startswith("cvss_breakdown re-rates a dependency finding")
    assert "re-rate it with cvss_vector" in result["errors"][0]
    report = report_state.vulnerability_reports[0]
    assert (report["cvss"], report["cvss_vector"], report["cvss_version"]) == (7.1, _HIGH, "4.0")
    assert "cvss_breakdown" not in report


def test_under_jitera_a_dependency_finding_is_still_re_rated_in_v31(
    report_state: ReportState,
) -> None:
    brand.activate(brand.JITERA)
    report_id = report_state.add_vulnerability_report(
        title="CVE-2021-23337 in lodash 4.17.20",
        severity="high",
        cvss=7.2,
        finding_class="dependency_cve",
        dependency_metadata={"package_name": "lodash", "installed_version": "4.17.20"},
    )

    result = _do_update(
        report_id=report_id,
        update_reason="Only an admin reaches the template.",
        fields={"cvss_breakdown": _CVSS31, "contextual_cvss_reasoning": "Admin-only input."},
    )

    assert result["success"] is True
    metadata = report_state.vulnerability_reports[0]["dependency_metadata"]
    assert metadata["contextual_cvss_breakdown"] == _CVSS31


def test_a_dependency_finding_is_not_rated_with_a_v4_vector(report_state: ReportState) -> None:
    report_id = report_state.add_vulnerability_report(
        title="CVE-2021-23337 in lodash 4.17.20",
        severity="high",
        cvss=7.2,
        finding_class="dependency_cve",
        dependency_metadata={"package_name": "lodash", "installed_version": "4.17.20"},
    )
    result = _do_update(
        report_id=report_id, update_reason="Rated with CVSS v4.0.", fields={"cvss_vector": _HIGH}
    )
    assert result["success"] is False
    assert result["errors"][0].startswith("cvss_vector rates a dynamic finding")
    assert "cvss_vector" not in report_state.vulnerability_reports[0]
