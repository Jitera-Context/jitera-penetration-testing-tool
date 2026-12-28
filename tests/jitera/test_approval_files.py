"""A headless scan's risky actions wait for a decision in a folder."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import pytest

from strix.config.settings import ActionApprovalSettings
from strix.core.action_approvals import ActionApprovalGuard, check_action
from strix.core.agents import AgentCoordinator
from strix.jitera import approval_files
from strix.jitera.approval_files import APPROVAL_DIR_VAR, SCHEMA, approval_file_sink


if TYPE_CHECKING:
    from pathlib import Path

COMMAND = "curl -X DELETE https://shop.example.com/api/orders/1042"


@pytest.fixture(autouse=True)
def _fast_poll(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(approval_files, "POLL_SECONDS", 0.01)


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    return tmp_path / "approvals"


def _scan(folder: Path, *, risky: bool = True, **settings: Any) -> SimpleNamespace:
    """A coordinator with the real guard and folder; only the model's verdict is given."""
    coordinator = AgentCoordinator()
    sink = approval_file_sink(coordinator, env={APPROVAL_DIR_VAR: str(folder)})
    guard = ActionApprovalGuard(
        ActionApprovalSettings(enabled=True, **settings),  # type: ignore[arg-type]
        event_sink=sink,
    )
    verdict = (risky, "deletes_data" if risky else "safe", "Deletes a real order.")
    guard.judge.evaluate = AsyncMock(return_value=verdict)  # type: ignore[method-assign]
    coordinator.action_approvals = guard
    coordinator.names["a1"] = "IDOR agent"
    return SimpleNamespace(context={"coordinator": coordinator, "agent_id": "a1"})


async def _request(folder: Path) -> dict[str, Any]:
    async with asyncio.timeout(5):
        while not (found := list(folder.glob("*.request.json"))):
            await asyncio.sleep(0.01)
    doc: dict[str, Any] = json.loads(found[0].read_text())
    return doc


def _decide(folder: Path, approval_id: str, answer: str, **changes: Any) -> None:
    doc = {"schema": SCHEMA, "id": approval_id, "decision": answer, "decided_by": "owner"}
    path = folder / f"{approval_id}.decision.json"
    path.write_text(json.dumps({**doc, **changes}))


def _result(folder: Path, approval_id: str) -> dict[str, Any]:
    doc: dict[str, Any] = json.loads((folder / f"{approval_id}.result.json").read_text())
    return doc


async def _asked(folder: Path, ctx: Any, args: dict[str, Any] | None = None) -> Any:
    tool = "repeat_request" if args else "exec_command"
    task = asyncio.create_task(check_action(ctx, tool, args or {"cmd": COMMAND}))
    return task, await _request(folder)


async def test_an_approved_action_runs(folder: Path) -> None:
    task, request = await _asked(folder, _scan(folder))
    assert request["summary"] == COMMAND
    assert request["reason"] == "Deletes a real order."
    assert request["agent_name"] == "IDOR agent"
    await asyncio.sleep(0.05)
    assert not task.done(), "the action waits until someone answers"

    _decide(folder, request["id"], "approve")
    assert await asyncio.wait_for(task, 5) is None
    result = _result(folder, request["id"])
    assert (result["decision"], result["decided_by"]) == ("approved", "owner")


async def test_a_declined_action_does_not_run(folder: Path) -> None:
    task, request = await _asked(folder, _scan(folder))
    _decide(folder, request["id"], "decline")
    assert "denied by a person" in await asyncio.wait_for(task, 5)
    assert _result(folder, request["id"])["decision"] == "denied"


async def test_no_answer_blocks_and_closes_the_request(folder: Path) -> None:
    task, request = await _asked(folder, _scan(folder, timeout_seconds=0.05))
    assert "no answer" in await asyncio.wait_for(task, 5)
    assert _result(folder, request["id"])["decision"] == "timed_out"


async def test_a_safe_action_never_asks(folder: Path) -> None:
    ctx = _scan(folder, risky=False)
    assert await check_action(ctx, "exec_command", {"cmd": "id"}) is None
    assert list(folder.iterdir()) == []


async def test_each_waiting_agent_gets_its_own_answer(folder: Path) -> None:
    ctx = _scan(folder)
    tasks = {
        cmd: asyncio.create_task(check_action(ctx, "exec_command", {"cmd": cmd}))
        for cmd in ("one", "two")
    }
    async with asyncio.timeout(5):
        while len(found := list(folder.glob("*.request.json"))) < 2:
            await asyncio.sleep(0.01)
    ids = {doc["summary"]: doc["id"] for doc in (json.loads(p.read_text()) for p in found)}
    _decide(folder, ids["one"], "approve")
    assert await asyncio.wait_for(tasks["one"], 5) is None
    assert not tasks["two"].done()
    _decide(folder, ids["two"], "decline")
    assert "denied" in str(await asyncio.wait_for(tasks["two"], 5))


async def test_approving_an_action_not_shown_whole_refuses_it(folder: Path) -> None:
    args = {"method": "POST", "url": "https://x.example", "body": "a", "body_truncated": True}
    task, request = await _asked(folder, _scan(folder), args)
    assert request["truncated"] is True
    _decide(folder, request["id"], "approve")
    assert "denied" in await asyncio.wait_for(task, 5)


@pytest.mark.parametrize(
    "changes",
    [{"schema": "other"}, {"id": "other"}, {"decision": "yes"}, {"pad": "x" * 5000}],
)
async def test_an_invalid_decision_decides_nothing(folder: Path, changes: dict[str, Any]) -> None:
    task, request = await _asked(folder, _scan(folder, timeout_seconds=0.2))
    _decide(folder, request["id"], "approve", **changes)
    assert "no answer" in await asyncio.wait_for(task, 5)


async def test_a_linked_decision_decides_nothing(folder: Path, tmp_path: Path) -> None:
    task, request = await _asked(folder, _scan(folder, timeout_seconds=0.2))
    target = tmp_path / "elsewhere.json"
    target.write_text(json.dumps({"schema": SCHEMA, "id": request["id"], "decision": "approve"}))
    (folder / f"{request['id']}.decision.json").symlink_to(target)
    assert "no answer" in await asyncio.wait_for(task, 5)


async def test_a_stopped_scan_closes_its_requests(folder: Path) -> None:
    ctx = _scan(folder)
    task, request = await _asked(folder, ctx)
    ctx.context["coordinator"].action_approvals.block_pending()
    assert "stopped" in await asyncio.wait_for(task, 5)
    assert _result(folder, request["id"])["decision"] == "blocked"


async def test_requests_a_killed_scan_left_are_closed(folder: Path) -> None:
    folder.mkdir(mode=0o700)
    (folder / "old.request.json").write_text("{}")
    _scan(folder)
    assert _result(folder, "old")["decision"] == "blocked"


async def test_a_request_that_cannot_be_written_blocks(folder: Path) -> None:
    ctx = _scan(folder, timeout_seconds=0.05)
    folder.rmdir()
    assert "no answer" in str(await check_action(ctx, "exec_command", {"cmd": COMMAND}))


async def test_files_are_private(folder: Path) -> None:
    task, request = await _asked(folder, _scan(folder))
    assert folder.stat().st_mode & 0o777 == 0o700
    assert (folder / f"{request['id']}.request.json").stat().st_mode & 0o777 == 0o600
    task.cancel()


def test_unset_changes_nothing() -> None:
    assert approval_file_sink(AgentCoordinator(), env={}) is None


def test_a_folder_the_agents_can_write_to_is_refused(tmp_path: Path) -> None:
    env = {APPROVAL_DIR_VAR: str(tmp_path / "repo" / "approvals")}
    sources = [{"source_path": str(tmp_path / "repo")}]
    with pytest.raises(ValueError, match="agents can"):
        approval_file_sink(AgentCoordinator(), sources, env=env)


def test_a_folder_other_users_can_write_to_is_refused(folder: Path) -> None:
    folder.mkdir()
    os.chmod(folder, 0o777)  # noqa: PTH101, S103
    with pytest.raises(ValueError, match="other users"):
        approval_file_sink(AgentCoordinator(), env={APPROVAL_DIR_VAR: str(folder)})


async def test_the_headless_cli_asks_through_the_folder(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, folder: Path
) -> None:
    from strix.interface import cli  # noqa: PLC0415

    seen: dict[str, Any] = {}

    async def run_scan(**kwargs: Any) -> None:
        seen.update(kwargs)

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(APPROVAL_DIR_VAR, str(folder))
    monkeypatch.setattr(cli, "run_strix_scan", run_scan)
    monkeypatch.setattr(cli.atexit, "register", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(cli.signal, "signal", lambda *_args: None)
    monkeypatch.setattr(cli.session_manager, "cleanup", AsyncMock())
    monkeypatch.setattr(cli, "_resolve_sandbox_image", lambda: "image")
    args = argparse.Namespace(
        run_name="headless",
        targets_info=[{"original": "https://example.com"}],
        instruction="",
        non_interactive=True,
    )
    await cli.run_cli(args)
    seen["approval_event_sink"]({"type": "resolved", "approval_id": "x1", "decision": "denied"})
    assert _result(folder, "x1")["decision"] == "denied"
