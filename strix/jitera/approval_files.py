"""Human approval of risky actions in a headless scan, through files (Jitera fork).

Upstream's action approvals (``strix/core/action_approvals.py``) hold a risky
tool call until a person answers in the terminal UI or the viewer. A headless
scan (``-n``) has neither, so every request waited out its timeout unanswered.

``STRIX_ACTION_APPROVAL_DIR`` (``JITERA_PENTEST_ACTION_APPROVAL_DIR``) names a
folder where the program that runs the scan, such as the Jitera Gateway,
answers instead. For each action:

- ``<id>.request.json``: written by the scan: what would run, and why it waits;
- ``<id>.decision.json``: written by the controller: ``approve`` or ``decline``;
- ``<id>.result.json``: written by the scan: how the request ended.

The folder is the controller's word, so it must be out of the agents' reach:
one inside a source folder the sandbox mounts is refused. Anything unclear (an
unreadable decision, a failed write) leaves the request unanswered, and the
approval timeout decides. The contract is in ``docs/architecture/action-approvals.md``.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import stat
from pathlib import Path
from typing import TYPE_CHECKING, Any

from strix.config import load_settings


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from strix.core.action_approvals import ApprovalEventSink
    from strix.core.agents import AgentCoordinator


logger = logging.getLogger(__name__)

APPROVAL_DIR_VAR = "STRIX_ACTION_APPROVAL_DIR"
SCHEMA = "jitera-action-approval.v1"
POLL_SECONDS = 1.0
MAX_DECISION_BYTES = 4096

_REQUEST = ".request.json"
_DECISION = ".decision.json"
_RESULT = ".result.json"
_ID = re.compile(r"^[a-z0-9-]{1,128}$")
# What a controller needs to show the action. The raw arguments stay out: the
# summary already carries all of the action a person decides on.
_REQUEST_FIELDS = (
    "agent_id",
    "agent_name",
    "tool",
    "summary",
    "category",
    "reason",
    "truncated",
    "created_at",
    "expires_at",
)


class ApprovalFiles:
    """One headless scan's approval folder. Used from the scan's event loop."""

    def __init__(self, directory: Path, coordinator: AgentCoordinator) -> None:
        self.directory = directory
        self.coordinator = coordinator
        self._watch: asyncio.Task[None] | None = None
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        if directory.stat().st_mode & 0o022:
            raise ValueError(
                f"{APPROVAL_DIR_VAR} ({directory}) can be written by other users, "
                "who could approve actions. Use a folder only its owner can write to."
            )
        self._close_leftovers()

    def _close_leftovers(self) -> None:
        """End the requests a scan that was killed left open: nothing waits on them."""
        for path in self.directory.glob(f"*{_REQUEST}"):
            approval_id = path.name.removesuffix(_REQUEST)
            if _ID.match(approval_id) and not self._path(approval_id, _RESULT).exists():
                self._write(approval_id, _RESULT, {"decision": "blocked", "decided_by": None})

    def _path(self, approval_id: str, suffix: str) -> Path:
        return self.directory / f"{approval_id}{suffix}"

    def _write(self, approval_id: str, suffix: str, fields: dict[str, Any]) -> None:
        """Write a file whole: beside its place first, then renamed into it."""
        path = self._path(approval_id, suffix)
        partial = path.with_name(f".{path.name}.new")
        partial.unlink(missing_ok=True)
        fd = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump({"schema": SCHEMA, "id": approval_id, **fields}, out, ensure_ascii=False)
        partial.replace(path)

    def sink(self, event: dict[str, Any]) -> None:
        """Take one event of the scan's action approvals (``ApprovalEventSink``)."""
        approval_id = event.get("approval_id")
        if not approval_id:
            return
        if event["type"] == "requested":
            self._write(approval_id, _REQUEST, {k: event.get(k) for k in _REQUEST_FIELDS})
            logger.info("Action %s waits for a decision in %s", approval_id, self.directory)
            if self._watch is None or self._watch.done():
                self._watch = asyncio.get_running_loop().create_task(self._watch_decisions())
        elif event["type"] == "resolved":
            fields = {k: event.get(k) for k in ("decision", "decided_by")}
            self._write(approval_id, _RESULT, fields)

    def _pending(self) -> list[str]:
        guard = self.coordinator.action_approvals
        return [item["approval_id"] for item in guard.pending()] if guard else []

    async def _watch_decisions(self) -> None:
        """Apply decisions until no request waits; the next request starts it again."""
        while pending := self._pending():
            for approval_id in pending:
                try:
                    self._apply(approval_id)
                except Exception:
                    logger.exception("Could not apply the decision on action %s", approval_id)
            await asyncio.sleep(POLL_SECONDS)

    def _apply(self, approval_id: str) -> None:
        guard = self.coordinator.action_approvals
        decision = read_decision(self._path(approval_id, _DECISION), approval_id)
        if guard is None or decision is None:
            return
        approved, decided_by = decision
        if not guard.resolve(approval_id, approved, decided_by=decided_by) and approved:
            # An action that could not be shown whole is never approved. Refuse
            # it now rather than hold the agent until the timeout.
            guard.resolve(approval_id, approved=False, decided_by=decided_by)


def _read_small_file(path: Path) -> bytes | None:
    """A regular file of at most ``MAX_DECISION_BYTES``, never through a link, or None."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    with os.fdopen(fd, "rb") as file:
        regular = stat.S_ISREG(os.fstat(file.fileno()).st_mode)
        raw = file.read(MAX_DECISION_BYTES + 1) if regular else b""
    return raw if 0 < len(raw) <= MAX_DECISION_BYTES else None


def read_decision(path: Path, approval_id: str) -> tuple[bool, str] | None:
    """The controller's decision and who made it, or None while there is no valid one."""
    try:
        doc = json.loads(_read_small_file(path) or b"null")
    except ValueError:
        return None
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA or doc.get("id") != approval_id:
        return None
    if doc.get("decision") not in ("approve", "decline"):
        return None
    decided_by = doc.get("decided_by")
    return doc["decision"] == "approve", decided_by if isinstance(decided_by, str) else "controller"


def approval_file_sink(
    coordinator: AgentCoordinator,
    local_sources: Sequence[Mapping[str, Any]] | None = None,
    env: Mapping[str, str] | None = None,
) -> ApprovalEventSink | None:
    """The scan's approval folder as an event sink, or None when none is set.

    Raises before the scan starts when the folder cannot be used: a scan that
    was asked to wait for a person must not run without one.
    """
    value = (os.environ if env is None else env).get(APPROVAL_DIR_VAR, "").strip()
    if not value:
        return None
    directory = Path(value).expanduser().resolve()
    for source in local_sources or ():
        mounted = source.get("source_path")
        if mounted and directory.is_relative_to(Path(mounted).expanduser().resolve()):
            raise ValueError(
                f"{APPROVAL_DIR_VAR} ({directory}) is inside {mounted}, which the agents can "
                "write to. Use a folder outside the scanned source."
            )
    if not load_settings().action_approvals.enabled:
        logger.warning("%s is set but action approvals are off: nothing asks.", APPROVAL_DIR_VAR)
    return ApprovalFiles(directory, coordinator).sink
