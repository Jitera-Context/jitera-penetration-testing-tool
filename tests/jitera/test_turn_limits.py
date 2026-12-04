"""Mapping and recon sub-agents get a soft turn limit by the skills they carry.

Regression for staging test 472f8f54: one code-mapping agent made 330 of the
scan's 422 model calls, and no attack agent ever started. Upstream's runner
takes per-skill limits, but its CLI never passed any.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

from strix import skills
from strix.interface import cli
from strix.jitera import brand
from strix.jitera.bootstrap import SKILLS_DIR, prepare_environment
from strix.jitera.turn_limits import (
    DEFAULT_TURN_LIMITS,
    TURN_LIMITS_VAR,
    parse_turn_limits,
    subagent_turn_limits,
)
from strix.skills import get_all_skill_names, skill_turn_limit


def test_pairs_become_limits() -> None:
    assert parse_turn_limits("nmap=60, source_aware_sast = 100,,") == {
        "nmap": 60,
        "source_aware_sast": 100,
    }
    assert parse_turn_limits("") == {}


@pytest.mark.parametrize("value", ["nmap", "nmap=", "nmap=sixty", "nmap=0", "=60"])
def test_a_malformed_pair_is_skipped(value: str) -> None:
    assert parse_turn_limits(f"{value},katana=60") == {"katana": 60}


def test_the_jitera_default_limits_the_mapping_and_recon_skills(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(skills, "_EXTRA_SKILL_DIRS", [Path(SKILLS_DIR)])
    env: dict[str, str] = {}
    prepare_environment(env, brand.JITERA)
    limits = subagent_turn_limits(env)

    assert env[TURN_LIMITS_VAR] == DEFAULT_TURN_LIMITS
    assert set(limits) <= get_all_skill_names()
    assert skill_turn_limit(["nmap", "katana"], limits) == 60
    assert skill_turn_limit(["reconnaissance/asset_discovery"], limits) == 60
    assert skill_turn_limit(["source_aware_sast"], limits) == 100
    assert skill_turn_limit(["sql_injection", "xss"], limits) is None


def test_an_explicit_setting_wins_and_empty_sets_none() -> None:
    env = {"JITERA_PENTEST_SUBAGENT_TURN_LIMITS": "katana=20"}
    prepare_environment(env, brand.JITERA)
    assert subagent_turn_limits(env) == {"katana": 20}

    env = {"JITERA_PENTEST_SUBAGENT_TURN_LIMITS": ""}
    prepare_environment(env, brand.JITERA)
    assert subagent_turn_limits(env) == {}


async def test_the_cli_passes_the_limits_to_the_scan(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(TURN_LIMITS_VAR, "nmap=7")
    captured: dict[str, Any] = {}

    async def run_scan(**kwargs: Any) -> None:
        captured.update(kwargs)

    monkeypatch.setattr(cli, "run_strix_scan", run_scan)
    monkeypatch.setattr(cli, "_resolve_sandbox_image", lambda: "test-image")
    monkeypatch.setattr(cli, "set_global_report_state", lambda _state: None)
    monkeypatch.setattr(cli.atexit, "register", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(cli.signal, "signal", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(cli.session_manager, "cleanup", AsyncMock())
    args = SimpleNamespace(
        targets_info=[{"original": "https://example.com"}], run_name="limits-run", instruction=""
    )

    await cli.run_cli(args)

    assert captured["subagent_turn_limits"] == {"nmap": 7}
