"""Compaction is checked before every model call, not only between cycles.

Regression for staging test 472f8f54: a mapping agent's context grew from 65k
to 212k tokens inside one run cycle, because upstream compacts only before a
cycle starts and after a provider's context-overflow error.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast

import pytest
from agents import RunConfig, Runner
from agents.usage import Usage

from strix.config import load_settings
from strix.core import execution
from strix.core.agents import AgentCoordinator
from strix.core.hooks import ReportUsageHooks
from strix.jitera import compaction
from strix.jitera.compaction import CompactionDueError


if TYPE_CHECKING:
    from collections.abc import Iterator


_BUDGET = 1_000


@pytest.fixture(autouse=True)
def _fresh(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    compaction.reset()
    monkeypatch.setattr(compaction, "_budget", lambda _model: _BUDGET)
    yield
    compaction.reset()


def _context(requests: int, agent_id: str = "agent-1") -> SimpleNamespace:
    return SimpleNamespace(
        context={"agent_id": agent_id, "parent_id": "root"},
        usage=SimpleNamespace(requests=requests),
    )


def _reply(tokens_in: int, tokens_out: int = 50) -> SimpleNamespace:
    return SimpleNamespace(usage=SimpleNamespace(input_tokens=tokens_in, output_tokens=tokens_out))


def _tool_output(text: str) -> dict[str, Any]:
    return {"type": "function_call_output", "call_id": "c", "output": text}


def _call(requests: int, items: list[Any], tokens_in: int | None = None) -> None:
    compaction.before_call(_context(requests), "test-model", items)
    if tokens_in is not None:
        compaction.after_call(_context(requests), _reply(tokens_in))


def test_a_call_past_the_budget_is_stopped_for_compaction() -> None:
    compaction.arm("agent-1")
    items: list[Any] = [{"role": "user", "content": "task"}]
    _call(0, items, tokens_in=900)
    items.append({"type": "function_call", "name": "read", "arguments": "{}", "call_id": "c"})
    items.append(_tool_output("x " * 400))

    with pytest.raises(CompactionDueError) as raised:
        compaction.before_call(_context(1), "test-model", items)

    assert raised.value.agent_id == "agent-1"
    assert raised.value.tokens > _BUDGET


def test_a_call_under_the_budget_goes_out() -> None:
    compaction.arm("agent-1")
    items: list[Any] = [{"role": "user", "content": "task"}]
    _call(0, items, tokens_in=400)
    items.append(_tool_output("small result"))

    compaction.before_call(_context(1), "test-model", items)


def test_a_cycles_first_call_is_left_to_the_cycle() -> None:
    compaction.arm("agent-1")
    _call(0, [{"role": "user", "content": "x " * 5_000}], tokens_in=5_000)

    compaction.before_call(_context(0), "test-model", [{"role": "user", "content": "x " * 5_000}])


def test_an_agent_without_a_session_is_never_stopped() -> None:
    items: list[Any] = [{"role": "user", "content": "task"}]
    _call(0, items, tokens_in=5_000)

    compaction.before_call(_context(1), "test-model", items)


def test_without_usage_the_whole_input_is_counted() -> None:
    compaction.arm("agent-1")
    compaction.before_call(_context(1), "test-model", [{"role": "user", "content": "short"}])

    with pytest.raises(CompactionDueError):
        compaction.before_call(
            _context(2), "test-model", [{"role": "user", "content": "word " * 2_000}]
        )


def test_a_failed_compaction_holds_the_check_off_until_the_context_grows() -> None:
    compaction.arm("agent-1")
    items: list[Any] = [{"role": "user", "content": "task"}]
    _call(0, items, tokens_in=1_200)
    with pytest.raises(CompactionDueError) as raised:
        compaction.before_call(_context(1), "test-model", items)
    compaction.settle(raised.value, compacted=False)

    _call(0, items, tokens_in=1_200)
    compaction.before_call(_context(1), "test-model", items)

    _call(1, items, tokens_in=1_200 + 50_000)
    with pytest.raises(CompactionDueError):
        compaction.before_call(_context(2), "test-model", items)


def _due(items: list[Any], requests: int = 1) -> CompactionDueError:
    with pytest.raises(CompactionDueError) as raised:
        compaction.before_call(_context(requests), "test-model", items)
    return raised.value


# A budget well past the kept tail, as a real model's is (the tests above use a
# small one to keep their numbers short).
_LARGE = 100_000


def test_a_compaction_left_over_the_budget_holds_the_check_until_the_context_grows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(compaction, "_budget", lambda _model: _LARGE)
    keep = load_settings().context.keep_tokens
    compaction.arm("agent-1")
    items: list[Any] = [{"role": "user", "content": "task"}]
    _call(0, items, tokens_in=_LARGE + 200)
    compaction.settle(_due(items), compacted=True)

    # The replay: the compacted context is still past the budget (its system prompt
    # and tools alone can be), so it is measured, not compacted before every call.
    _call(0, items, tokens_in=_LARGE + 100)
    compaction.before_call(_context(1), "test-model", items)
    assert compaction._HELD_UNTIL["agent-1"] == _LARGE + 150 + keep
    _call(1, items, tokens_in=_LARGE + keep)
    compaction.before_call(_context(2), "test-model", items)

    _call(2, items, tokens_in=_LARGE + keep + 200)
    with pytest.raises(CompactionDueError):
        compaction.before_call(_context(3), "test-model", items)


def test_a_compaction_under_the_budget_leaves_no_hold(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(compaction, "_budget", lambda _model: _LARGE)
    compaction.arm("agent-1")
    items: list[Any] = [{"role": "user", "content": "task"}]
    _call(0, items, tokens_in=_LARGE + 200)
    compaction.settle(_due(items), compacted=True)

    _call(0, items, tokens_in=300)
    compaction.before_call(_context(1), "test-model", items)
    assert "agent-1" not in compaction._HELD_UNTIL
    _call(1, items, tokens_in=_LARGE + 200)
    with pytest.raises(CompactionDueError):
        compaction.before_call(_context(2), "test-model", items)


def test_a_cycle_compacts_before_a_call_at_most_its_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(compaction, "_budget", lambda _model: _LARGE)
    compaction.arm("agent-1")
    items: list[Any] = [{"role": "user", "content": "task"}]
    for _ in range(compaction.MAX_COMPACTIONS_PER_CYCLE):
        _call(0, items, tokens_in=300)
        compaction.before_call(_context(1), "test-model", items)
        _call(1, items, tokens_in=_LARGE + 200)
        compaction.settle(_due(items, requests=2), compacted=True)

    _call(0, items, tokens_in=300)
    compaction.before_call(_context(1), "test-model", items)
    _call(1, items, tokens_in=10 * _LARGE)
    compaction.before_call(_context(2), "test-model", items)

    # The next cycle may compact again.
    compaction.arm("agent-1")
    _call(0, items, tokens_in=10 * _LARGE)
    with pytest.raises(CompactionDueError):
        compaction.before_call(_context(1), "test-model", items)


async def test_the_usage_hooks_raise_before_a_call_past_the_budget() -> None:
    compaction.arm("agent-1")
    hooks = ReportUsageHooks(model="test-model")
    items: list[Any] = [{"role": "user", "content": "task"}]
    agent = SimpleNamespace(name="tester")
    await hooks.on_llm_start(cast("Any", _context(0)), cast("Any", agent), None, items)
    response = SimpleNamespace(usage=Usage(requests=1, input_tokens=990, output_tokens=40))
    await hooks.on_llm_end(cast("Any", _context(0)), cast("Any", agent), cast("Any", response))

    with pytest.raises(CompactionDueError):
        await hooks.on_llm_start(cast("Any", _context(1)), cast("Any", agent), None, items)


class _Session:
    async def get_items(self) -> list[Any]:
        return []


class _Stream:
    def __init__(self, exc: BaseException | None = None) -> None:
        self._exc = exc
        self.run_loop_exception: BaseException | None = None

    async def stream_events(self) -> Any:
        if self._exc is not None:
            raise self._exc
        for event in ():
            yield event


@pytest.mark.parametrize("compacted", [True, False])
async def test_the_run_cycle_compacts_and_replays_the_call(
    monkeypatch: pytest.MonkeyPatch, compacted: bool
) -> None:
    due = CompactionDueError("agent-1", 1_500, _BUDGET)
    streams = [_Stream(exc=due), _Stream()]
    inputs: list[Any] = []
    forced: list[bool] = []

    def _run_streamed(*_args: Any, **kwargs: Any) -> _Stream:
        inputs.append(kwargs["input"])
        return streams[len(inputs) - 1]

    async def _compact(*_args: Any, force: bool) -> bool:
        forced.append(force)
        return compacted if force else False

    monkeypatch.setattr(Runner, "run_streamed", _run_streamed)
    monkeypatch.setattr(execution, "_compact_session", _compact)
    coordinator = AgentCoordinator()
    await coordinator.register("agent-1", "tester", parent_id=None)

    result = await execution._run_cycle(
        object(),
        coordinator,
        "agent-1",
        input_data="task",
        run_config=cast("RunConfig", object()),
        context={"agent_id": "agent-1"},
        max_turns=5,
        session=cast("Any", _Session()),
        interactive=False,
        event_sink=None,
        hooks=None,
    )

    assert result is streams[1]
    assert inputs == ["task", []]
    assert forced == [False, True, False]
    assert ("agent-1" in compaction._HELD_UNTIL) is not compacted


_BIG: list[Any] = [{"role": "user", "content": "word " * 2_000}]


def _stop_run_at(calls: int) -> None:
    """A compaction stops the agent's run before the run's call number ``calls + 1``."""
    with pytest.raises(CompactionDueError):
        compaction.before_call(_context(calls), "test-model", _BIG)


async def _turn_notices(hooks: ReportUsageHooks, runs_calls: int) -> list[tuple[int, str]]:
    """The notices the hooks add to each call of the replayed run (its own count
    starts again at 0), by the call's turn in the cycle."""
    noticed: list[tuple[int, str]] = []
    for requests in range(runs_calls):
        context = _context(requests)
        context.context["turn_limit"] = 60
        items: list[Any] = []
        await hooks.on_llm_start(
            cast("Any", context), cast("Any", SimpleNamespace(name="tester")), None, items
        )
        noticed += [
            (compaction.turns_before_restart("agent-1") + requests + 1, i["content"]) for i in items
        ]
    return noticed


async def test_the_soft_turn_limit_counts_the_turns_before_a_compaction() -> None:
    compaction.arm("agent-1")
    _stop_run_at(40)

    noticed = await _turn_notices(ReportUsageHooks(model="test-model"), 30)

    assert [turn for turn, _ in noticed] == [50, 60, 65, 70]
    assert "You have used 50 of your 60-turn limit" in noticed[0][1]


async def test_the_turn_budget_counts_the_turns_before_a_compaction() -> None:
    compaction.arm("agent-1")
    _stop_run_at(40)

    noticed = await _turn_notices(ReportUsageHooks(model="test-model", max_turns=100), 30)

    budget = [(turn, text) for turn, text in noticed if text.startswith("[NOTICE] Turn budget")]
    assert budget[0] == (70, budget[0][1])
    assert "Turn budget: 70/100 used" in budget[0][1]


class _StoppedRun(_Stream):
    """A run a compaction stops before the run's call number ``calls + 1``."""

    def __init__(self, calls: int) -> None:
        super().__init__()
        self._calls = calls

    async def stream_events(self) -> Any:
        # Its first call after the cycle's or a compaction's is measured, then it grows.
        compaction.before_call(_context(1), "test-model", [])
        compaction.before_call(_context(self._calls), "test-model", _BIG)
        for event in ():
            yield event


async def test_a_run_replayed_after_a_compaction_gets_the_turns_left(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    streams = [_StoppedRun(7), _StoppedRun(30), _Stream()]
    max_turns: list[int] = []

    def _run_streamed(*_args: Any, **kwargs: Any) -> _Stream:
        max_turns.append(kwargs["max_turns"])
        return streams[len(max_turns) - 1]

    async def _compact(*_args: Any, force: bool) -> bool:
        return force

    monkeypatch.setattr(Runner, "run_streamed", _run_streamed)
    monkeypatch.setattr(execution, "_compact_session", _compact)
    # A kept tail well under the test's budget, as a real model's is.
    context_settings = SimpleNamespace(auto_compact=True, keep_tokens=100)
    monkeypatch.setattr(
        compaction, "load_settings", lambda: SimpleNamespace(context=context_settings)
    )
    coordinator = AgentCoordinator()
    await coordinator.register("agent-1", "tester", parent_id=None)

    result = await execution._run_cycle(
        object(),
        coordinator,
        "agent-1",
        input_data="task",
        run_config=cast("RunConfig", object()),
        context={"agent_id": "agent-1"},
        max_turns=50,
        session=cast("Any", _Session()),
        interactive=False,
        event_sink=None,
        hooks=None,
    )

    assert result is streams[2]
    assert max_turns == [50, 43, 13]
    # A new cycle has its whole budget again.
    compaction.arm("agent-1")
    assert compaction.turns_left("agent-1", 50) == 50
