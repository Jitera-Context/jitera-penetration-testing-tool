"""Compaction checked before every model call (Jitera fork).

Upstream compacts an agent's session only between run cycles, before
``Runner.run_streamed`` starts, and on a provider's context-overflow error.
One cycle can run hundreds of model calls (``--max-turns``), so an agent that
reads file after file grows its context unchecked: in staging test 472f8f54 a
mapping agent went from 65k to 212k tokens within one cycle.

Now ``ReportUsageHooks.on_llm_start`` checks the context before every call
after a cycle's first (``_run_cycle`` checked that one), and raises
``CompactionDueError`` when it has grown past the compaction budget; the
session already holds every finished turn, so ``_run_cycle`` compacts it and
replays the same call from the session.

The size is the provider's own count of the agent's last call, its input plus
its output, plus the tool results and messages added since; only when the
provider reported no usage is the whole input counted. The budget is upstream
compaction's (``strix.llm.compaction.maybe_compact``): the model's context
window less the larger of the compaction buffer and its output limit.

A compaction restarts the agent's run, and the SDK counts turns per run, so
the calls the stopped runs made are kept for the cycle
(``turns_before_restart``): the turn warnings count from the cycle's start, and
the replay gets only the turns the cycle has left.

A compaction cannot always bring the context under the budget (the system
prompt and tools alone can be past it on a small window). So after one, the
first measured call sets the size the next check waits for: that size plus
the kept tail. A compaction that failed holds the check off the same way. And
a cycle compacts this way at most ``MAX_COMPACTIONS_PER_CYCLE`` times (each is
a model call): past that, upstream's overflow recovery is left.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from strix.config import load_settings
from strix.llm.compaction import _content_text
from strix.llm.context_budget import context_window, count_tokens, output_limit


logger = logging.getLogger(__name__)

# Per-call compactions a run cycle may make: one about every 25 turns of a
# 500-turn cycle on a 128k-token model, and a bound on a context that cannot be
# brought under its budget.
MAX_COMPACTIONS_PER_CYCLE = 20


class CompactionDueError(Exception):
    """Raised before a model call whose context has grown past the compaction budget."""

    def __init__(self, agent_id: str, tokens: int, budget: int) -> None:
        super().__init__(
            f"context of {agent_id} is ~{tokens} tokens, past its compaction budget of {budget}"
        )
        self.agent_id = agent_id
        self.tokens = tokens
        self.budget = budget


@dataclass
class _Call:
    items: int  # input items the agent's last call carried
    tokens: int | None = None  # the provider's count of that call: input plus output


@dataclass
class _Cycle:
    compactions: int = 0  # per-call compactions this run cycle tried
    turns: int = 0  # model calls the cycle's runs made before a compaction stopped them


# Per agent: its last call, the cycle of an agent that can compact (it runs with
# a session), the size the next check waits for after a compaction, and the
# agents just compacted, whose next measured call sets that size.
_LAST: dict[str, _Call] = {}
_CYCLES: dict[str, _Cycle] = {}
_HELD_UNTIL: dict[str, int] = {}
_COMPACTED: set[str] = set()


def reset() -> None:
    _LAST.clear()
    _CYCLES.clear()
    _HELD_UNTIL.clear()
    _COMPACTED.clear()


def arm(agent_id: str) -> None:
    """Let ``before_call`` stop this agent's calls: a run cycle with a session to
    compact starts."""
    _CYCLES[agent_id] = _Cycle()
    _COMPACTED.discard(agent_id)


def turns_before_restart(agent_id: object) -> int:
    """The model calls this agent's run cycle made in runs a compaction stopped:
    what the SDK's per-run turn count no longer holds."""
    cycle = _CYCLES.get(agent_id) if isinstance(agent_id, str) else None
    return cycle.turns if cycle is not None else 0


def turns_left(agent_id: str, max_turns: int) -> int:
    """The turns a run of this cycle may take: ``max_turns`` less those its
    stopped runs took (at least the one call being replayed)."""
    return max(1, max_turns - turns_before_restart(agent_id))


def _budget(model: str) -> int:
    context = load_settings().context
    reserve = max(context.compact_buffer_tokens, output_limit(model))
    return max(context.keep_tokens, context_window(model) - reserve)


def _item_text(item: Any) -> str:
    if not isinstance(item, dict):
        return str(item)
    if item.get("type") == "function_call_output":
        output = item.get("output")
        return output if isinstance(output, str) else _content_text(output)
    if item.get("type") == "function_call":
        return f"{item.get('name', '')} {item.get('arguments', '')}"
    return _content_text(item.get("content"))


def _added_since_reply(item: Any) -> bool:
    """A tool result or a message from outside the model: what a call's own
    output count does not already hold."""
    if not isinstance(item, dict):
        return False
    return item.get("type") == "function_call_output" or item.get("role") in {"user", "system"}


def _estimate(model: str, items: list[Any], last: _Call | None, budget: int) -> int:
    if last is not None and last.tokens and len(items) >= last.items:
        added = "\n".join(_item_text(i) for i in items[last.items :] if _added_since_reply(i))
        return last.tokens + count_tokens(model, added)
    text = "\n".join(_item_text(item) for item in items)
    size = len(text.encode("utf-8"))
    # A token is at least one byte: a context no longer than the budget in
    # bytes is under it without counting.
    return size if size <= budget else count_tokens(model, text)


def before_call(context: Any, model: str, items: list[Any]) -> None:
    """Raise ``CompactionDueError`` when this call's context is past the budget."""
    inner = context.context if isinstance(getattr(context, "context", None), dict) else {}
    agent_id = inner.get("agent_id")
    requests = getattr(getattr(context, "usage", None), "requests", None)
    if not isinstance(agent_id, str) or not isinstance(requests, int):
        return
    last = _LAST.get(agent_id)
    _LAST[agent_id] = _Call(items=len(items))
    cycle = _CYCLES.get(agent_id)
    if requests == 0 or cycle is None or cycle.compactions >= MAX_COMPACTIONS_PER_CYCLE:
        return
    context = load_settings().context
    if not context.auto_compact:
        return
    budget = _budget(model)
    estimate = _estimate(model, items, last, budget)
    if agent_id in _COMPACTED:
        # The compacted context's first measured size: if it is not under the
        # budget by the kept tail, the next check waits until it has grown by that.
        _COMPACTED.discard(agent_id)
        if estimate + context.keep_tokens > budget:
            _HELD_UNTIL[agent_id] = estimate + context.keep_tokens
        return
    if estimate <= max(budget, _HELD_UNTIL.get(agent_id, 0)):
        return
    _LAST.pop(agent_id, None)
    cycle.turns += requests
    raise CompactionDueError(agent_id, estimate, budget)


def after_call(context: Any, response: Any) -> None:
    """Keep the provider's count of the call that just returned."""
    inner = context.context if isinstance(getattr(context, "context", None), dict) else {}
    agent_id = inner.get("agent_id")
    usage = getattr(response, "usage", None)
    tokens_in = getattr(usage, "input_tokens", None)
    tokens_out = getattr(usage, "output_tokens", None)
    call = _LAST.get(agent_id) if isinstance(agent_id, str) else None
    if call is None or not isinstance(tokens_in, int) or not isinstance(tokens_out, int):
        return
    call.tokens = tokens_in + tokens_out if tokens_in > 0 else None


def settle(error: CompactionDueError, *, compacted: bool) -> None:
    """After ``_run_cycle`` tried to compact: a failure holds the next check off
    until the context has grown by the kept tail again, and a success has the
    next measured call set that size, so a session that cannot be compacted (or
    not under its budget) is not stopped before every call."""
    cycle = _CYCLES.get(error.agent_id)
    if cycle is not None:
        cycle.compactions += 1
        if cycle.compactions == MAX_COMPACTIONS_PER_CYCLE:
            logger.warning(
                "%s compacted %d times before a model call this cycle; no more this cycle",
                error.agent_id,
                cycle.compactions,
            )
    if compacted:
        _HELD_UNTIL.pop(error.agent_id, None)
        _COMPACTED.add(error.agent_id)
        return
    _HELD_UNTIL[error.agent_id] = error.tokens + load_settings().context.keep_tokens
    logger.warning(
        "compaction of %s failed at ~%d tokens; next check past %d",
        error.agent_id,
        error.tokens,
        _HELD_UNTIL[error.agent_id],
    )
