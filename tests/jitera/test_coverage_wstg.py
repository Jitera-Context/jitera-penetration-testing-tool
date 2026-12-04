"""The report's gap check finds a skill's class in a row keyed by a WSTG 4.2 test.

Jitera keys a coverage row by the WSTG test it ran ("WSTG-INPV-05"). Matched
by phrasing alone, no such row names a class, so every skill an agent carried
would be published as never examined.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from strix.jitera.coverage_wstg import SKILL_WSTG, skill_wstg_tests, wstg_tested_skills
from strix.jitera.report_standards import WSTG_TESTS, canonical_wstg
from strix.skills import get_available_skills
from tests.test_report_coverage import _document, _entry, _graph


_JITERA_SKILLS = Path(__file__).resolve().parents[2] / "strix" / "jitera" / "skills"


def _gaps(risk_area: str, skill: str = "sql_injection") -> list[dict[str, object]]:
    doc = _document(
        entries=[_entry(risk_area=risk_area, surface="searchProducts")],
        agent_graph=_graph(metadata={"agent-1": {"skills": [skill]}}),
    )
    return [gap for gap in doc["gaps"] if gap["kind"] == "unrecorded_risk_class"]


@pytest.mark.parametrize("risk_area", ["WSTG-INPV-05", "wstg-inpv-05", "WSTG-v42-INPV-05"])
def test_a_row_keyed_by_the_class_test_is_not_a_gap(risk_area: str) -> None:
    assert _gaps(risk_area) == []


def test_a_row_keyed_by_another_test_leaves_the_gap() -> None:
    assert len(_gaps("WSTG-INPV-01")) == 1


def test_a_skill_with_several_tests_counts_any_of_them() -> None:
    assert _gaps("WSTG-CLNT-01", skill="xss") == []
    assert _gaps("WSTG-SESS-09", skill="authentication_jwt") == []
    assert len(_gaps("WSTG-SESS-05", skill="authentication_jwt")) == 1


def test_a_free_text_row_still_counts_by_its_phrasing() -> None:
    assert _gaps("SQL injection") == []


def test_an_id_the_guide_does_not_define_names_no_class() -> None:
    agents = [{"agent_id": "agent-1", "skills": ["sql_injection"]}]
    for risk_area in ("WSTG-INPV-99", ""):
        assert (
            wstg_tested_skills([{"risk_area": risk_area, "agent_id": "agent-1"}], agents) == set()
        )
    assert skill_wstg_tests("not_a_skill") == ()


# WSTG-INPV-11 (code injection) is the nearest test of eight classes.
_INPV_11_CLASSES = {
    "rce": "rce-tester",
    "prototype_pollution": "pp-tester",
    "insecure_deserialization": "deser-tester",
    "path_traversal_lfi_rfi": "lfi-tester",
}


def _graph_of_testers() -> dict[str, object]:
    ids = {skill: f"agent-{i}" for i, skill in enumerate(_INPV_11_CLASSES, start=1)}
    return _graph(
        statuses=dict.fromkeys(ids.values(), "completed"),
        names={ids[skill]: name for skill, name in _INPV_11_CLASSES.items()},
        metadata={ids[skill]: {"skills": [f"vulnerabilities/{skill}"]} for skill in ids},
    )


def test_a_row_credits_only_the_classes_its_agent_carries() -> None:
    doc = _document(
        entries=[_entry(risk_area="WSTG-INPV-11", surface="runReport", agent_id="agent-1")],
        agent_graph=_graph_of_testers(),
    )

    unexamined = {
        str(gap["risk_area"]) for gap in doc["gaps"] if gap["kind"] == "unrecorded_risk_class"
    }
    # The rce tester's row records rce; the classes nobody examined stay gaps.
    assert unexamined == {
        "prototype pollution",
        "insecure deserialization",
        "path traversal lfi rfi",
    }


def test_a_row_without_its_agent_credits_no_class() -> None:
    doc = _document(
        entries=[_entry(risk_area="WSTG-INPV-05", surface="searchProducts", agent_id="gone")],
        agent_graph=_graph(metadata={"agent-1": {"skills": ["sql_injection"]}}),
    )

    assert [gap["risk_area"] for gap in doc["gaps"] if gap["kind"] == "unrecorded_risk_class"] == [
        "sql injection"
    ]


def _vulnerability_skills(*, with_jitera: bool) -> set[str]:
    names = {skill["name"] for skill in get_available_skills()["vulnerabilities"]}
    if with_jitera:
        names |= {path.stem for path in (_JITERA_SKILLS / "vulnerabilities").glob("*.md")}
    return names


def test_every_vulnerability_skill_maps_to_a_wstg_test() -> None:
    missing = _vulnerability_skills(with_jitera=True) - set(SKILL_WSTG)

    assert not missing, f"map these skills to the WSTG 4.2 tests of their class: {sorted(missing)}"


def test_the_table_names_real_skills() -> None:
    stale = set(SKILL_WSTG) - _vulnerability_skills(with_jitera=True)

    assert not stale, f"WSTG tests for skills that no longer exist: {sorted(stale)}"


def test_the_table_names_only_wstg_tests() -> None:
    unknown = {test for tests in SKILL_WSTG.values() for test in tests} - WSTG_TESTS

    assert not unknown
    assert all(tests for tests in SKILL_WSTG.values())


@pytest.mark.parametrize(
    ("item", "expected"),
    [
        ("WSTG-ATHZ-04", "WSTG-ATHZ-04"),
        (" wstg-athz-04 ", "WSTG-ATHZ-04"),
        ("WSTG-v42-ATHZ-04", "WSTG-ATHZ-04"),
        ("WSTG-ATHZ-05", None),
        ("ATHZ-04", None),
        ("IDOR", None),
    ],
)
def test_canonical_wstg(item: str, expected: str | None) -> None:
    assert canonical_wstg(item) == expected
