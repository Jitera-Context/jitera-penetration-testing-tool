"""A vulnerability report names the OWASP requirements and tests behind a
finding (Jitera fork)."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

import pytest

from strix.jitera.report_standards import (
    ASVS_REQUIREMENTS,
    ASVS_VERSION,
    MAX_IDS,
    OWASP_API_RISKS,
    OWASP_LLM_RISKS,
    WSTG_TESTS,
    normalize_standards,
    normalize_top10,
)
from strix.report.state import ReportState, set_global_report_state
from strix.tools.reporting.tool import _collect_update_changes, _do_create


if TYPE_CHECKING:
    from pathlib import Path


_CVSS = {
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


def test_the_lists_are_the_standards_own() -> None:
    # ASVS 5.0.0 has 345 requirements in 17 chapters, each cited as
    # v5.0.0-<chapter>.<section>.<requirement>; WSTG 4.2 has 97 tests.
    assert ASVS_VERSION == "5.0.0"
    assert len(ASVS_REQUIREMENTS) == 345
    assert all(re.fullmatch(r"v5\.0\.0-\d{1,2}\.\d{1,2}\.\d{1,2}", r) for r in ASVS_REQUIREMENTS)
    assert {r.split("-")[1].split(".")[0] for r in ASVS_REQUIREMENTS} == {
        str(chapter) for chapter in range(1, 18)
    }
    assert {"v5.0.0-1.1.1", "v5.0.0-1.3.6", "v5.0.0-8.2.2", "v5.0.0-17.3.2"} <= ASVS_REQUIREMENTS
    assert {"v5.0.0-1.1.3", "v5.0.0-8.2.5", "v5.0.0-12.6.1", "v5.0.0-17.4.1"}.isdisjoint(
        ASVS_REQUIREMENTS
    )
    assert len(WSTG_TESTS) == 97
    assert {"WSTG-INFO-01", "WSTG-ATHZ-04", "WSTG-APIT-01"} <= WSTG_TESTS


def test_ids_are_written_as_their_standard_writes_them() -> None:
    asvs, wstg, errors = normalize_standards(
        [" V5.0.0-V8.2.2 ", "ASVS 5.0.0 1.3.6", "OWASP ASVS v5.0.0 V2.4.1", "v5.0.0-8.2.2", ""],
        ["wstg-athz-04", "WSTG-v42-INPV-05", "WSTG-ATHZ-04"],
    )
    assert asvs == ["v5.0.0-8.2.2", "v5.0.0-1.3.6", "v5.0.0-2.4.1"]
    assert wstg == ["WSTG-ATHZ-04", "WSTG-INPV-05"]
    assert errors == []
    assert normalize_standards("v5.0.0-8.2.2", "WSTG-ATHZ-04") == (
        ["v5.0.0-8.2.2"],
        ["WSTG-ATHZ-04"],
        [],
    )
    assert normalize_standards(None, None) == ([], [], [])
    assert normalize_standards({"x": 1}, 7) == ([], [], [])


def test_an_id_the_standard_does_not_define_is_refused() -> None:
    asvs, wstg, errors = normalize_standards(
        ["v5.0.0-12.6.1", "v5.0.0-99.1.1", "Access control"], ["WSTG-XXXX-01"]
    )
    assert asvs == []
    assert wstg == []
    assert len(errors) == 4
    assert errors[0].startswith(
        "asvs[0]: 'v5.0.0-12.6.1' is not an OWASP ASVS 5.0.0 requirement id"
    )
    assert errors[3].startswith("wstg[0]: 'WSTG-XXXX-01' is not a test of the OWASP WSTG 4.2")


def test_an_asvs_id_names_its_version() -> None:
    # 4.1.3 is least privilege in ASVS 4.0.3 and a header rule in ASVS 5.0.0:
    # a number without its edition, or another edition's id, is never guessed.
    asvs, _, errors = normalize_standards(
        ["4.1.3", "V4.1.3", "ASVS 4.1.3", "ASVS 4.0.3 4.1.3", "v4.0.3-4.1.3"], None
    )
    assert asvs == []
    assert len(errors) == 5
    assert all('e.g. "v5.0.0-8.2.2"' in error for error in errors)


def test_a_report_keeps_at_most_ten_of_each() -> None:
    many = sorted(ASVS_REQUIREMENTS)[:15]
    asvs, _, errors = normalize_standards(many, None)
    assert errors == []
    assert asvs == many[:MAX_IDS]


async def test_a_report_keeps_the_standards_it_names(report_state: ReportState) -> None:
    fields = {
        "title": "A member can make themselves an organization admin",
        "description": "The role API does not check the sender's role.",
        "impact": "Organization takeover.",
        "target": "https://app.example.com",
        "technical_analysis": "The handler trusts the role field.",
        "poc_description": "1. PATCH your own member with role admin",
        "poc_script_code": "PATCH /api/v1/orgs/1/members/2",
        "remediation_steps": "Check the sender's role.",
        "evidence": "The response returns role admin.",
        "assumptions": "A member account.",
        "counterevidence": "No role check found on the endpoint.",
        "confidence": "high",
        "severity_change_conditions": "Lower if only admins can reach the endpoint.",
        "fix_effort": "low",
        "cvss_breakdown": _CVSS,
        "endpoint": "/api/v1/orgs/{orgId}/members/{userId}",
        "method": "PATCH",
        "cve": None,
        "cwe": "CWE-862",
        "code_locations": None,
    }
    result = await _do_create(**fields, asvs=["V5.0.0-V8.2.1"], wstg=["WSTG-ATHZ-03"])
    assert result["success"] is True
    report = report_state.vulnerability_reports[0]
    assert report["asvs"] == ["v5.0.0-8.2.1"]
    assert report["wstg"] == ["WSTG-ATHZ-03"]

    plain = await _do_create(**{**fields, "title": "Another", "endpoint": "/api/v1/other"})
    assert plain["success"] is True
    assert "asvs" not in report_state.vulnerability_reports[1]
    assert "wstg" not in report_state.vulnerability_reports[1]

    refused = await _do_create(**{**fields, "title": "A third"}, asvs=["4.1.3"])
    assert refused["success"] is False
    assert any(e.startswith("asvs[0]") for e in refused["errors"])


def test_a_revision_replaces_or_removes_the_standards() -> None:
    changes, errors = _collect_update_changes({"asvs": ["v5.0.0-8.2.2"], "wstg": ["WSTG-ATHZ-04"]})
    assert errors == []
    assert changes["asvs"] == ["v5.0.0-8.2.2"]
    assert changes["wstg"] == ["WSTG-ATHZ-04"]
    changes, errors = _collect_update_changes({"asvs": []})
    assert errors == []
    assert changes["asvs"] == []
    assert "wstg" not in changes
    changes, errors = _collect_update_changes({"wstg": ["WSTG-NOPE-01"]})
    assert errors and errors[0].startswith("wstg[0]")
    changes, errors = _collect_update_changes({})
    assert "asvs" not in changes
    assert "wstg" not in changes


def test_a_revision_stores_and_clears_the_standards(report_state: ReportState) -> None:
    report_id = report_state.add_vulnerability_report(
        title="t", severity="high", asvs=["v5.0.0-8.2.2"], wstg=["WSTG-ATHZ-04"]
    )
    report_state.update_vulnerability_report(
        report_id, update_reason="named the right test", fields={"wstg": ["WSTG-ATHZ-02"]}
    )
    report = report_state.vulnerability_reports[0]
    assert report["asvs"] == ["v5.0.0-8.2.2"]
    assert report["wstg"] == ["WSTG-ATHZ-02"]
    report_state.update_vulnerability_report(
        report_id, update_reason="not an ASVS failure", fields={"asvs": []}
    )
    assert report_state.vulnerability_reports[0]["asvs"] == []


def test_api_and_llm_risks_are_written_as_their_lists_write_them() -> None:
    assert len(OWASP_API_RISKS) == 10
    assert len(OWASP_LLM_RISKS) == 10
    api, llm, errors = normalize_top10(
        ["API1:2023", "api3", "OWASP API10:2023 Unsafe Consumption of APIs", "API1"],
        "llm1",
    )
    assert api == ["API1:2023", "API3:2023", "API10:2023"]
    assert llm == ["LLM01:2025"]
    assert errors == []


def test_another_editions_risk_is_refused() -> None:
    api, llm, errors = normalize_top10(["API1:2019", "API11:2023", "BOLA"], ["LLM01:2023", "LLM11"])
    assert api == []
    assert llm == []
    assert len(errors) == 5
    assert errors[0].startswith(
        "owasp_api[0]: 'API1:2019' is not a risk of the OWASP API Security Top 10:2023"
    )
    assert errors[3].startswith(
        "owasp_llm[0]: 'LLM01:2023' is not a risk of the OWASP Top 10 for LLM Applications 2025"
    )


async def test_a_report_keeps_the_risks_it_names(report_state: ReportState) -> None:
    fields = {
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
        "cvss_breakdown": _CVSS,
        "endpoint": "/api/orders/{id}",
        "method": "GET",
        "cve": None,
        "cwe": "CWE-639",
        "code_locations": None,
    }
    result = await _do_create(**fields, owasp_api=["API1"], owasp_llm=None)
    assert result["success"] is True
    report = report_state.vulnerability_reports[0]
    assert report["owasp_api"] == ["API1:2023"]
    assert "owasp_llm" not in report
    refused = await _do_create(**{**fields, "title": "Another"}, owasp_llm=["LLM11"])
    assert refused["success"] is False
    assert any(e.startswith("owasp_llm[0]") for e in refused["errors"])
    changes, errors = _collect_update_changes({"owasp_api": [], "owasp_llm": ["LLM01:2025"]})
    assert errors == []
    assert changes["owasp_api"] == []
    assert changes["owasp_llm"] == ["LLM01:2025"]
