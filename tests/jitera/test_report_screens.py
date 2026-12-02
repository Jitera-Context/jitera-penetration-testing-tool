"""A vulnerability report names the screens a finding shows on (Jitera fork)."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from strix.jitera.report_screens import MAX_SCREENS, normalize_screens, validate_screens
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


def test_screens_keep_their_fields_as_text() -> None:
    assert normalize_screens(
        [
            {"url": " /settings/members ", "title": "Members", "label": "UI-only control", "x": 1},
            {"title": "All screens", "label": "Response headers", "url": None},
            {"url": "", "title": "  "},
            "not a screen",
        ]
    ) == [
        {"url": "/settings/members", "title": "Members", "label": "UI-only control"},
        {"title": "All screens", "label": "Response headers"},
    ]
    assert normalize_screens(None) is None
    assert normalize_screens({"url": "/a"}) is None
    assert normalize_screens([{"label": "no page"}]) is None
    assert len(normalize_screens([{"url": f"/p{i}"} for i in range(30)]) or []) == MAX_SCREENS
    assert normalize_screens([{"title": "x" * 500}]) == [{"title": "x" * 200}]


def test_a_screens_url_is_a_page_address_or_path() -> None:
    assert (
        validate_screens(
            [
                {"url": "https://app.example.com/requests/1"},
                {"url": "/requests/{id}"},
                {"title": "All screens"},
            ]
        )
        == []
    )
    errors = validate_screens([{"url": "javascript:alert(1)"}, {"url": "settings"}])
    assert len(errors) == 2
    assert errors[0].startswith("screens[0]: url must be")


async def test_a_report_keeps_the_screens_it_names(report_state: ReportState) -> None:
    result = await _do_create(
        title="A member can make themselves an organization admin",
        description="The role API does not check the sender's role.",
        impact="Organization takeover.",
        target="https://app.example.com",
        technical_analysis="The handler trusts the role field.",
        poc_description="1. PATCH your own member with role admin",
        poc_script_code="PATCH /api/v1/orgs/1/members/2",
        remediation_steps="Check the sender's role.",
        evidence="The response returns role admin.",
        assumptions="A member account.",
        counterevidence="No role check found on the endpoint.",
        confidence="high",
        severity_change_conditions="Lower if only admins can reach the endpoint.",
        fix_effort="low",
        cvss_breakdown=_CVSS,
        endpoint="/api/v1/orgs/{orgId}/members/{userId}",
        method="PATCH",
        cve=None,
        cwe="CWE-862",
        code_locations=None,
        screens=[{"url": "/settings/members", "title": "Members", "label": "UI-only control"}],
    )
    assert result["success"] is True
    assert report_state.vulnerability_reports[0]["screens"] == [
        {"url": "/settings/members", "title": "Members", "label": "UI-only control"}
    ]

    refused = await _do_create(
        title="Another",
        description="d",
        impact="i",
        target="https://app.example.com",
        technical_analysis="t",
        poc_description="p",
        poc_script_code="c",
        remediation_steps="r",
        evidence="e",
        assumptions="a",
        counterevidence="none found",
        confidence="high",
        severity_change_conditions="s",
        fix_effort="low",
        cvss_breakdown=_CVSS,
        endpoint=None,
        method=None,
        cve=None,
        cwe=None,
        code_locations=None,
        screens=[{"url": "settings"}],
    )
    assert refused["success"] is False
    assert any(e.startswith("screens[0]") for e in refused["errors"])


def test_a_revision_replaces_the_screens() -> None:
    changes, errors = _collect_update_changes(
        {"screens": [{"title": "All screens", "label": "Response headers"}]}
    )
    assert errors == []
    assert changes["screens"] == [{"title": "All screens", "label": "Response headers"}]
    changes, errors = _collect_update_changes({"screens": [{"label": "no page"}]})
    assert "screens" not in changes
    assert errors == ["screens were dropped as unusable - every screen needs a 'url' or a 'title'"]
    changes, errors = _collect_update_changes({"screens": [{"url": "nope"}]})
    assert errors and errors[0].startswith("screens[0]")
