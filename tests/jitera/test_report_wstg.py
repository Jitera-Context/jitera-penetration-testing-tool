"""The OWASP WSTG 4.2 tests, by id and name, as the guide's checklist lists them."""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path
from typing import TYPE_CHECKING

from strix.jitera.report_standards import WSTG_TESTS
from strix.jitera.report_wstg import WSTG_TEST_NAMES, WSTG_VERSION


if TYPE_CHECKING:
    from types import ModuleType


_ROOT = Path(__file__).resolve().parents[2]


def _generator() -> ModuleType:
    path = _ROOT / "fork/scripts/wstg-tests.py"
    spec = importlib.util.spec_from_file_location("wstg_tests", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_guide_has_97_tests_in_12_categories() -> None:
    assert WSTG_VERSION == "4.2"
    assert len(WSTG_TEST_NAMES) == 97
    assert all(re.fullmatch(r"WSTG-[A-Z]{4}-\d{2}", test) for test in WSTG_TEST_NAMES)
    assert len({test.split("-")[1] for test in WSTG_TEST_NAMES}) == 12
    assert set(WSTG_TEST_NAMES) == WSTG_TESTS
    assert WSTG_TEST_NAMES["WSTG-ATHZ-04"] == "Testing for Insecure Direct Object References"
    assert WSTG_TEST_NAMES["WSTG-INPV-13"] == "Testing for Format String Injection"


def test_the_module_is_the_generators_output() -> None:
    text = (_ROOT / "strix/jitera/report_wstg.py").read_text(encoding="utf-8")

    assert _generator().render(list(WSTG_TEST_NAMES.items())) == text


def test_the_removed_buffer_overflow_test_is_left_out() -> None:
    checklist = {
        "categories": {
            "Input Validation Testing": {
                "id": "WSTG-INPV",
                "tests": [
                    {"id": "WSTG-INPV-12", "name": "Testing for Command Injection"},
                    {"id": "WSTG-INPV-13", "name": "Testing for Buffer Overflow"},
                    {"id": "WSTG-INPV-13", "name": "Testing  for Format String Injection"},
                ],
            }
        }
    }

    rows = _generator().tests(json.dumps(checklist).encode())

    assert rows == [
        ("WSTG-INPV-12", "Testing for Command Injection"),
        ("WSTG-INPV-13", "Testing for Format String Injection"),
    ]
