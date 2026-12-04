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
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from strix.config import load_settings
from strix.llm.compaction import _content_text
from strix.llm.context_budget import context_window, count_tokens, output_limit


logger = logging.getLogger(__name__)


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


# Per agent: its last call, the agents whose cycle can compact (they run with a
# session), and, after a compaction that failed, the size to wait for.
_LAST: dict[str, _Call] = {}
_ARMED: set[str] = set()
_HELD_UNTIL: dict[str, int] = {}


def reset() -> None:
    _LAST.clear()
    _ARMED.clear()
    _HELD_UNTIL.clear()


def arm(agent_id: str) -> None:
    """Let ``before_call`` stop this agent's calls: its cycle has a session to compact."""
    _ARMED.add(agent_id)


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
    if requests == 0 or agent_id not in _ARMED or not load_settings().context.auto_compact:
        return
    budget = _budget(model)
    estimate = _estimate(model, items, last, budget)
    if estimate <= max(budget, _HELD_UNTIL.get(agent_id, 0)):
        return
    _LAST.pop(agent_id, None)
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
    until the context has grown by the kept tail again, so a session that
    cannot be compacted is not stopped before every call."""
    if compacted:
        _HELD_UNTIL.pop(error.agent_id, None)
        return
    _HELD_UNTIL[error.agent_id] = error.tokens + load_settings().context.keep_tokens
    logger.warning(
        "compaction of %s failed at ~%d tokens; next check past %d",
        error.agent_id,
        error.tokens,
        _HELD_UNTIL[error.agent_id],
    )
