from __future__ import annotations

import importlib
from pathlib import Path
from typing import Any

import pytest

from strix.jitera import asset_map, bootstrap, brand
from strix.jitera.commands import COMMANDS


def test_our_prefixed_variables_are_copied_to_strix_names() -> None:
    env = {"JITERA_PENTEST_LLM": "openai/gpt-x", "STRIX_IMAGE": "explicit"}
    bootstrap.prepare_environment(env, brand.JITERA)
    assert env["STRIX_LLM"] == "openai/gpt-x"
    assert env["STRIX_IMAGE"] == "explicit"


def test_other_jitera_tools_variables_are_left_alone() -> None:
    env = {"JITERA_PROFILE": "gateway", "JITERA_CLAUDE_MANAGED_SETTINGS_X": "1"}
    bootstrap.prepare_environment(env, brand.JITERA)
    assert "STRIX_PROFILE" not in env
    assert not any(key.startswith("STRIX_CLAUDE") for key in env)


def test_defaults_never_override_explicit_values() -> None:
    env = {"STRIX_TELEMETRY": "1"}
    bootstrap.prepare_environment(env)
    assert env["STRIX_TELEMETRY"] == "1"
    assert env["STRIX_NO_UPDATE_CHECK"] == "1"


def test_telemetry_is_off_by_default() -> None:
    env: dict[str, str] = {}
    bootstrap.prepare_environment(env)
    assert env["STRIX_TELEMETRY"] == "0"


@pytest.mark.parametrize(
    ("argv", "blocked"),
    [
        (["cloud", "login"], True),
        (["-n", "-t", "./app", "--update"], True),
        (["-n", "-t", "./app"], False),
        ([], False),
    ],
)
def test_blocked_commands(argv: list[str], *, blocked: bool) -> None:
    assert (bootstrap.blocked_reason(argv) is not None) is blocked


def test_skills_dir_exists() -> None:
    skills: Path = bootstrap.SKILLS_DIR
    assert skills.is_dir()


def test_about_command_prints_active_brand(capsys: pytest.CaptureFixture[str]) -> None:
    brand.activate(brand.JITERA)
    assert COMMANDS["about"]([]) == 0
    assert brand.JITERA.name in capsys.readouterr().out


def test_about_rejects_arguments() -> None:
    assert COMMANDS["about"](["extra"]) == 2


def test_the_asset_list_is_read_before_the_scan_starts(monkeypatch: pytest.MonkeyPatch) -> None:
    openapi = Path(__file__).parent / "testdata" / "asset_list" / "openapi.yaml"
    monkeypatch.setenv(asset_map.ASSET_FILE_VAR, str(openapi))
    for step in ("load_env_file", "install_user_agent", "register_extensions"):
        monkeypatch.setattr(bootstrap, step, lambda: None)
    monkeypatch.setattr(bootstrap, "prepare_environment", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(bootstrap, "copy_upstream_settings", list)
    asset_map._load.cache_clear()
    parsed_when_the_cli_starts: list[Any] = []
    # The package exports a function of the module's name, so the module is imported.
    cli = importlib.import_module("strix.interface.main")
    monkeypatch.setattr(
        cli, "main", lambda: parsed_when_the_cli_starts.append(asset_map._load.cache_info())
    )

    bootstrap.main([])

    assert [info.currsize for info in parsed_when_the_cli_starts] == [1]
    assert asset_map.load_asset_map() is not None
    assert asset_map._load.cache_info().hits == 1
