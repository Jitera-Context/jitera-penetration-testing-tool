"""Remind an agent that tests to record what it has tested.

Gateway security test 50d9080f (2026-12-29) was stopped at its cost limit with
33 agents still at work. Nineteen of them had recorded no case at all: twelve
had made 175 to 334 model calls each, seven more had just started. Their 2,894
calls were about a quarter of the scan's, and what they had tested was lost,
to be tested again by a later run. The other agents recorded a case every 7 to
14 calls. ``record_coverage`` already says "record coverage as you go, not in
a batch at the end"; for a third of the agents that was not enough.

A scan can be stopped at any moment (its owner, a cost or time limit, a target
that stops answering), and only what is recorded survives it. So under the
Jitera profile an agent that has made ``REMIND_EVERY_TURNS`` model calls since
it last recorded a case is told so before its next call, and again every
``REMIND_EVERY_TURNS`` calls until it records one. It is a reminder, never a
stop, and it asks only for cases the agent really finished: an agent with
none carries on.

The root agent of a scan that has started agents is left alone. It hands the
testing out and records nothing itself, so a reminder could only push it to
record cases it did not test. The upstream profile is untouched.
"""

from __future__ import annotations

import logging
import threading
from typing import Any

from strix.jitera import brand


logger = logging.getLogger(__name__)

# Model calls an agent makes with no case recorded before it is reminded. The
# agents of test 50d9080f that recorded as they went took 7 to 14 calls a case.
REMIND_EVERY_TURNS = 30

_RECORD_TOOLS = frozenset({"record_coverage", "update_coverage"})

_NOTICE = (
    "[NOTICE] You have made {turns} model calls since you last recorded a case. This scan "
    "can be stopped at any moment, and what is not recorded then is lost and tested again. "
    "If you have finished testing any case since then (a surface for a risk area, whether "
    "you found an issue or not), record each one now with record_coverage, with its real "
    "outcome and evidence, then carry on with your task. Record only what you actually "
    "tested: if you have finished none yet, carry on and record each case as soon as it "
    "is done."
)

_lock = threading.Lock()
_since_record: dict[str, int] = {}


def reset() -> None:
    """Forget every agent's count (tests; a new scan in the same process)."""
    with _lock:
        _since_record.clear()


def _agent_id(context: Any) -> str | None:
    inner = context.context if isinstance(getattr(context, "context", None), dict) else {}
    agent_id = inner.get("agent_id")
    return agent_id if isinstance(agent_id, str) else None


def _hands_the_testing_out(context: Any, agent_id: str) -> bool:
    """Whether this is the root agent of a scan that has started agents."""
    inner = context.context
    if inner.get("parent_id") is not None:
        return False
    parents = getattr(inner.get("coordinator"), "parent_of", None)
    return isinstance(parents, dict) and agent_id in parents.values()


def after_tool(context: Any, tool_name: str) -> None:
    """An agent that just recorded a case starts counting again."""
    if tool_name not in _RECORD_TOOLS:
        return
    agent_id = _agent_id(context)
    if agent_id is None:
        return
    with _lock:
        _since_record[agent_id] = 0


def before_call(context: Any, items: list[Any]) -> None:
    """Add the reminder to this call when the agent is due one."""
    if brand.current() is not brand.JITERA:
        return
    agent_id = _agent_id(context)
    if agent_id is None or _hands_the_testing_out(context, agent_id):
        return
    with _lock:
        turns = _since_record.get(agent_id, 0) + 1
        _since_record[agent_id] = turns
    if turns % REMIND_EVERY_TURNS != 0:
        return
    logger.info("Record reminder for agent %s: %d calls with no case recorded", agent_id, turns)
    items.append({"role": "user", "content": _NOTICE.format(turns=turns)})
