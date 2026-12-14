"""A resumed root's first model call ends on a user turn.

On ``--resume``, the root replays its saved SDK session with no new input.
Upstream queues a resume ``--instruction`` in the root's mailbox. Before
upstream 0f044667, nothing drained that mailbox before the first model call, so
the call went out as the saved session stood. When that session ended with the
previous run's final text reply, the request ended with an assistant message,
and a model that refuses prefill (``claude-haiku-5-5-cyber``) answered HTTP 400
on every retry (security test 3611f43e on controller-staging, 2026-12-14).
Upstream now drains the mailbox at the top of ``_run_agent_loop``. That
delivers an instruction, but a resume without one still ends on the reply.

``open_first_turn`` runs once, right before a resumed root that is not parked
makes its first call. It drains the mailbox into the session first, so the
instruction is the last item and the check below sees the final tail. If the
session still ends on something the model said and not on a user message or a
tool output, it adds ``CONTINUE_NOTE``.

A respawned sub-agent replays its saved session the same way. One still
``running`` when the earlier run stopped can have saved a text-only turn, or a
reasoning item, without the "call a tool" nudge that follows it, so it gets the
same rule, with ``SUBAGENT_CONTINUE_NOTE`` naming its own finish tool.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, cast

from strix.core.sessions import session_write_lock


if TYPE_CHECKING:
    from agents.items import TResponseInputItem
    from agents.memory import Session

    from strix.core.agents import AgentCoordinator


logger = logging.getLogger(__name__)

# What a resumed root with nothing new to say is told. With no instruction, a
# resume means "carry on": it is how a run is restarted after a rate-limit stop,
# a crash or a restart. The task and the work so far are already in the session,
# so the note only says where things stand. The root's last reply stays in its
# history as it was.
CONTINUE_NOTE = (
    "[Scan resumed] This scan was restarted from its saved state, with no new "
    "instruction. Continue the engagement from where you left off, and call a tool. "
    "If the whole engagement is already complete, call {finish_tool}."
)

# The same note for a respawned sub-agent: its work is its task, not the scan.
SUBAGENT_CONTINUE_NOTE = (
    "[Scan resumed] This scan was restarted from its saved state, with no new "
    "message for you. Continue your task from where you left off, and call a tool. "
    "If your task is already complete, call {finish_tool}."
)


def _field(item: Any, name: str) -> Any:
    if isinstance(item, dict):
        return item.get(name)
    return getattr(item, name, None)


def needs_user_turn(items: list[Any]) -> bool:
    """True when the session ends on the model's side of the conversation.

    A model is asked to answer a user message or a tool output. Anything else
    at the end, such as an assistant message or a reasoning item, is sent as a
    prefill. An empty session is left alone: it has nothing to continue.
    """
    if not items:
        return False
    last = items[-1]
    if _field(last, "role") == "user":
        return False
    item_type = _field(last, "type")
    return not (isinstance(item_type, str) and item_type.endswith("_output"))


async def open_first_turn(
    coordinator: AgentCoordinator, agent_id: str, session: Session, *, note: str | None = None
) -> None:
    """Make a resumed agent's first model call end on a user turn.

    ``note`` is what a session that ends on a model turn is given; the default
    is ``CONTINUE_NOTE`` naming the root's finish tool.
    """
    drained, _ = await coordinator.consume_pending(agent_id)
    async with session_write_lock(session):
        items = list(await session.get_items())
        noted = needs_user_turn(items)
        if noted:
            if note is None:
                note = CONTINUE_NOTE.format(finish_tool=coordinator.root_finish_tool)
            await session.add_items([cast("TResponseInputItem", {"role": "user", "content": note})])
    logger.info(
        "Resume: %s opens on %d queued message(s)%s",
        agent_id,
        drained,
        "; the saved session ended on a model turn, so a resume note was added" if noted else "",
    )
