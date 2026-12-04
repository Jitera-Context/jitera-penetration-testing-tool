"""The report's gap check finds a skill's class in a row keyed by a WSTG 4.2 test.

Jitera keys a coverage row by the WSTG test it ran ("WSTG-INPV-05"). Matched
by phrasing alone, no such row names a class, so every skill an agent carried
would be published as never examined.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from strix.jitera.coverage_wstg import SKILL_WSTG, entry_tests_skill, skill_wstg_tests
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
    assert entry_tests_skill({"risk_area": "WSTG-INPV-99"}, "sql_injection") is False
    assert entry_tests_skill({"risk_area": ""}, "sql_injection") is False
    assert skill_wstg_tests("not_a_skill") == ()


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
