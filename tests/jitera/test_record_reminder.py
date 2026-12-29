"""An agent that tests is reminded to record what it has tested.

Regression for gateway security test 50d9080f: stopped at its cost limit, 19 of
the 33 agents still at work had recorded no case, twelve of them after 175 to
334 model calls each, so what they had tested was lost.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest

from strix.core.hooks import ReportUsageHooks
from strix.jitera import brand, record_reminder
from strix.jitera.record_reminder import REMIND_EVERY_TURNS


if TYPE_CHECKING:
    from collections.abc import Iterator


@pytest.fixture(autouse=True)
def _fresh() -> Iterator[None]:
    record_reminder.reset()
    yield
    record_reminder.reset()


@pytest.fixture
def jitera() -> Iterator[None]:
    brand.activate(brand.JITERA)
    yield
    # tests/jitera/conftest.py restores UPSTREAM after every test


def _context(agent_id: str = "hunter-1", parent_id: str | None = "root", **extra: Any) -> Any:
    return SimpleNamespace(
        context={"agent_id": agent_id, "parent_id": parent_id, **extra},
        usage=SimpleNamespace(requests=0),
    )


def _calls(context: Any, count: int) -> list[str]:
    """The reminders ``count`` model calls in a row are given."""
    notices: list[str] = []
    for _ in range(count):
        items: list[Any] = []
        record_reminder.before_call(context, items)
        notices.extend(item["content"] for item in items)
    return notices


@pytest.mark.usefixtures("jitera")
def test_an_agent_that_records_nothing_is_reminded_and_reminded_again() -> None:
    context = _context()

    assert _calls(context, REMIND_EVERY_TURNS - 1) == []
    [first] = _calls(context, 1)
    assert first.startswith(f"[NOTICE] You have made {REMIND_EVERY_TURNS} model calls since")
    assert "record_coverage" in first
    assert "Record only what you actually tested" in first

    [second] = _calls(context, REMIND_EVERY_TURNS)
    assert second.startswith(f"[NOTICE] You have made {2 * REMIND_EVERY_TURNS} model calls since")


@pytest.mark.usefixtures("jitera")
@pytest.mark.parametrize("tool", ["record_coverage", "update_coverage"])
def test_recording_a_case_starts_the_count_again(tool: str) -> None:
    context = _context()
    _calls(context, REMIND_EVERY_TURNS - 1)

    record_reminder.after_tool(context, tool)

    assert _calls(context, REMIND_EVERY_TURNS - 1) == []
    assert len(_calls(context, 1)) == 1


@pytest.mark.usefixtures("jitera")
def test_another_tool_does_not_count_as_recording() -> None:
    context = _context()
    _calls(context, REMIND_EVERY_TURNS - 1)

    record_reminder.after_tool(context, "terminal_execute")

    assert len(_calls(context, 1)) == 1


@pytest.mark.usefixtures("jitera")
def test_each_agent_has_its_own_count() -> None:
    _calls(_context("hunter-1"), REMIND_EVERY_TURNS - 1)

    assert _calls(_context("hunter-2"), 1) == []
    assert len(_calls(_context("hunter-1"), 1)) == 1


@pytest.mark.usefixtures("jitera")
def test_a_root_that_hands_the_testing_out_is_left_alone() -> None:
    coordinator = SimpleNamespace(parent_of={"root": None, "hunter-1": "root"})
    root = _context("root", None, coordinator=coordinator)

    assert _calls(root, 3 * REMIND_EVERY_TURNS) == []


@pytest.mark.usefixtures("jitera")
def test_a_root_that_tests_alone_is_reminded() -> None:
    coordinator = SimpleNamespace(parent_of={"root": None})
    root = _context("root", None, coordinator=coordinator)

    assert len(_calls(root, REMIND_EVERY_TURNS)) == 1


def test_upstream_profile_is_untouched() -> None:
    assert _calls(_context(), 3 * REMIND_EVERY_TURNS) == []


@pytest.mark.usefixtures("jitera")
async def test_the_hooks_remind_and_see_a_case_recorded() -> None:
    hooks = ReportUsageHooks(model="test-model")
    context = _context()
    agent: Any = object()

    async def _call() -> list[Any]:
        items: list[Any] = []
        await hooks.on_llm_start(context, agent, None, items)
        return items

    for _ in range(REMIND_EVERY_TURNS - 1):
        assert await _call() == []
    await hooks.on_tool_end(context, agent, SimpleNamespace(name="record_coverage"), "ok")
    for _ in range(REMIND_EVERY_TURNS - 1):
        assert await _call() == []
    [notice] = await _call()
    assert notice["role"] == "user"
    assert notice["content"].startswith("[NOTICE] You have made")
