"""A scan given an asset list works from it instead of mapping the code.

Regression for staging test 472f8f54: with code attached, the deep scan's
prompts demanded full code understanding before any attack, so its mapping
agent spent 330 of 422 model calls reading files one at a time and no attack
agent ever started.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from strix import skills
from strix.agents.prompt import _resolve_skills, render_system_prompt
from strix.jitera.asset_map import ASSET_FILE_VAR
from strix.jitera.bootstrap import SKILLS_DIR


_MAPPING_DEMANDS = (
    "MAP entire repository structure and architecture",
    "Map every file, module, and code path in the repository",
    "Static coverage floor: execute at least one structural AST mapping pass",
    "Build a quick source map before deep exploitation",
)


@pytest.fixture(autouse=True)
def jitera_skills(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(skills, "_EXTRA_SKILL_DIRS", [Path(SKILLS_DIR)])


@pytest.fixture
def asset_list(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "openapi.yaml"
    path.write_text('openapi: "3.1.0"\npaths: {}\n', encoding="utf-8")
    monkeypatch.setenv(ASSET_FILE_VAR, str(path))
    return path


def _prompt(*, coverage_tools: bool = True) -> str:
    prompt = render_system_prompt(
        scan_mode="deep", is_whitebox=True, is_root=True, coverage_tools=coverage_tools
    )
    assert prompt
    return prompt


@pytest.mark.usefixtures("asset_list")
def test_with_an_asset_list_the_mapping_phase_is_done() -> None:
    prompt = _prompt()

    assert "PHASE 1 - THE ASSET LIST (MAPPING IS DONE)" in prompt
    assert "ROOT AGENT: do not spawn mapping or code-understanding subagents" in prompt
    assert "Read code only for the operation under test" in prompt
    assert "# Working from the asset list" in prompt
    assert 'record_coverage(surface="getApiKeys", risk_area="WSTG-ATHZ-04"' in prompt
    for demand in _MAPPING_DEMANDS:
        assert demand not in prompt


@pytest.mark.usefixtures("asset_list")
@pytest.mark.parametrize("is_root", [True, False])
def test_with_an_asset_list_each_repository_still_gets_its_tool_passes(*, is_root: bool) -> None:
    prompt = render_system_prompt(scan_mode="deep", is_whitebox=True, is_root=is_root)

    # The secrets and dependency passes stay, as tool runs: the system prompt and
    # deep mode say so, and the SAST playbook gives them in place of its mapping baseline.
    line = (
        "Per repository, one secrets pass (`gitleaks` and/or `trufflehog`) and one "
        "dependency pass (`trivy fs`): tool runs, not reading"
    )
    assert prompt.count(line) == 2
    assert "## Per-Repository Passes" in prompt
    assert "Baseline Coverage Bundle" not in prompt
    assert "sg-targets.txt" not in prompt.split("## Opengrep First Pass", 1)[0]
    assert "recorded with its repository file as the surface" in prompt


def test_without_an_asset_list_the_prompt_is_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(ASSET_FILE_VAR, raising=False)

    prompt = _prompt()

    assert "THE ASSET LIST" not in prompt
    assert "# Working from the asset list" not in prompt
    for demand in _MAPPING_DEMANDS:
        assert demand in prompt
    assert "Baseline Coverage Bundle" in prompt
    assert "Per repository, one secrets pass" not in prompt


def test_a_missing_or_unreadable_asset_file_is_no_asset_list(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(ASSET_FILE_VAR, str(tmp_path / "missing.yaml"))
    assert "THE ASSET LIST" not in _prompt()

    notes = tmp_path / "notes.yaml"
    notes.write_text("title: not an OpenAPI document\n", encoding="utf-8")
    monkeypatch.setenv(ASSET_FILE_VAR, str(notes))
    assert "THE ASSET LIST" not in _prompt()


@pytest.mark.usefixtures("asset_list")
def test_without_coverage_tools_the_skill_names_none() -> None:
    prompt = _prompt(coverage_tools=False)

    assert "# Working from the asset list" in prompt
    assert "record_coverage(" not in prompt


def test_the_asset_map_skill_replaces_the_source_mapping_playbook() -> None:
    with_list = _resolve_skills(
        requested=None, scan_mode="deep", is_whitebox=True, is_root=False, has_asset_list=True
    )
    without = _resolve_skills(requested=None, scan_mode="deep", is_whitebox=True, is_root=False)

    assert "coordination/asset_map" in with_list
    assert "coordination/source_aware_whitebox" not in with_list
    assert "custom/source_aware_sast" in with_list
    assert "coordination/asset_map" not in without
    assert "coordination/source_aware_whitebox" in without
