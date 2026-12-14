"""A resumed run's first model request ends with a user message.

Regression for security test 3611f43e on controller-staging (2026-12-14). The
AI Controller resumed an engine run (``--resume`` plus a new
``--instruction-file``) whose saved root session ended with the previous run's
final assistant reply. The new instruction was only queued in the root's
mailbox, so the first model call replayed the saved session as it was: it ended
with an assistant message and left the instruction out.
``claude-haiku-5-5-cyber`` does not support assistant prefill, so it answered
HTTP 400 on every retry and the run failed.

These tests drive the real ``run_strix_scan`` resume path: a saved
``agents.json`` and ``agents.db``, the real run loop, and a fake model that
records the input of the first model call.
"""

from __future__ import annotations

import asyncio
import json
import types
from typing import TYPE_CHECKING, Any

import pytest
from agents import Agent, ModelSettings
from agents.memory import SQLiteSession
from agents.models.interface import Model, ModelProvider
from openai.types.responses import (
    Response,
    ResponseCompletedEvent,
    ResponseOutputMessage,
    ResponseOutputText,
    ResponseUsage,
)
from openai.types.responses.response_usage import InputTokensDetails, OutputTokensDetails

import strix.tools.notes.tools as notes_tools
import strix.tools.todo.tools as todo_tools
from strix.config.settings import ActionApprovalSettings
from strix.core import runner
from strix.core.agents import AgentCoordinator
from strix.jitera import resume
from strix.runtime import session_manager


if TYPE_CHECKING:
    from collections.abc import AsyncIterator
    from pathlib import Path


ROOT = "root0001"
INSTRUCTION = "Re-test the login endpoint for SQL injection and report what you find."

_CHECKPOINT = {
    "role": "user",
    "content": (
        "<conversation-checkpoint>\nRecon done; 4 findings filed.\n</conversation-checkpoint>"
    ),
}
_CHILD_REPORT = {
    "role": "user",
    "content": "[Message from Auth Agent (child001) | type=completion | priority=normal]\nDone.",
}
_FINISH_CALL = {
    "type": "function_call",
    "call_id": "call-finish",
    "name": "finish_scan",
    "arguments": "{}",
    "id": "fc_finish",
    "status": "completed",
}
_FINISH_OUTPUT = {
    "type": "function_call_output",
    "call_id": "call-finish",
    "output": '{"success": true, "scan_completed": true}',
}
_FINAL_REPLY = {
    "type": "message",
    "role": "assistant",
    "id": "msg_final",
    "status": "completed",
    "content": [
        {"type": "output_text", "text": "The scan is complete.", "annotations": []},
    ],
}

# The failing request's shape: the earlier run's last request plus its final
# text reply.
ENDS_ON_REPLY = [_CHECKPOINT, _CHILD_REPORT, _FINISH_CALL, _FINISH_OUTPUT, _FINAL_REPLY]
ENDS_ON_TOOL_OUTPUT = [_CHECKPOINT, _CHILD_REPORT, _FINISH_CALL, _FINISH_OUTPUT]

# A sub-agent still running when the earlier run stopped: its last text-only turn
# was saved, but the run stopped before the "call a tool" nudge that follows it.
CHILD = "child001"
_CHILD_TASK = {"role": "user", "content": "Test the login form for SQL injection."}
_CHILD_CALL = {
    "type": "function_call",
    "call_id": "call-probe",
    "name": "send_request",
    "arguments": "{}",
    "id": "fc_probe",
    "status": "completed",
}
_CHILD_OUTPUT = {"type": "function_call_output", "call_id": "call-probe", "output": "200 OK"}
_CHILD_REPLY = {
    "type": "message",
    "role": "assistant",
    "id": "msg_child",
    "status": "completed",
    "content": [{"type": "output_text", "text": "The login form looks safe.", "annotations": []}],
}
_CHILD_REASONING = {"type": "reasoning", "id": "rs_child", "summary": []}
CHILD_ENDS_ON_TOOL_OUTPUT = [_CHILD_TASK, _CHILD_CALL, _CHILD_OUTPUT]


def _completed(text: str) -> ResponseCompletedEvent:
    message = ResponseOutputMessage(
        id="msg_resumed",
        type="message",
        role="assistant",
        status="completed",
        content=[ResponseOutputText(type="output_text", text=text, annotations=[])],
    )
    usage = ResponseUsage(
        input_tokens=1,
        output_tokens=1,
        total_tokens=2,
        input_tokens_details=InputTokensDetails(cached_tokens=0, cache_write_tokens=0),
        output_tokens_details=OutputTokensDetails(reasoning_tokens=0),
    )
    response = Response(
        id="resp_resumed",
        created_at=0,
        model="fake",
        object="response",
        output=[message],
        parallel_tool_calls=False,
        tool_choice="auto",
        tools=[],
        usage=usage,
    )
    return ResponseCompletedEvent(type="response.completed", response=response, sequence_number=0)


_ROOT_PROMPT = "root"
_CHILD_PROMPT = "child"


class _RecordingModel(Model):
    """Records each agent's requests; an agent's first call settles it as finished."""

    def __init__(self, coordinator: AgentCoordinator, *, with_child: bool) -> None:
        self.coordinator = coordinator
        self.calls: dict[str, list[list[dict[str, Any]]]] = {"root": [], "child": []}
        # The root waits for the respawned child's call: the scan ending would
        # otherwise cancel the child before it calls the model.
        self.child_called: asyncio.Event | None = asyncio.Event() if with_child else None

    async def get_response(self, *_args: Any, **_kwargs: Any) -> Any:
        raise NotImplementedError

    async def stream_response(
        self, system: str | None, model_input: Any, *_args: Any, **_kwargs: Any
    ) -> AsyncIterator[Any]:
        who = "child" if system == _CHILD_PROMPT else "root"
        self.calls[who].append(json.loads(json.dumps(model_input, default=str)))
        # Stands in for the lifecycle tool call that ends a real run.
        if who == "child":
            await self.coordinator.set_status(CHILD, "completed")
            assert self.child_called is not None
            self.child_called.set()
        else:
            if self.child_called is not None:
                await asyncio.wait_for(self.child_called.wait(), timeout=10)
            await self.coordinator.set_status(ROOT, "completed")
        yield _completed("Done.")


class _Provider(ModelProvider):
    def __init__(self, model: Model) -> None:
        self.model = model

    def get_model(self, _model_name: str | None) -> Model:
        return self.model


@pytest.fixture
def resumed_scan(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    """Return a coroutine that resumes a saved run and yields the model's inputs."""
    monkeypatch.setattr(runner, "run_dir_for", lambda _scan_id: tmp_path)
    monkeypatch.setattr(runner, "runtime_state_dir", lambda _run_dir: tmp_path)
    monkeypatch.setattr(runner, "setup_scan_logging", lambda _run_dir: lambda: None)
    monkeypatch.setattr(runner, "set_scan_id", lambda _scan_id: None)
    settings = types.SimpleNamespace(
        action_approvals=ActionApprovalSettings(),
        llm=types.SimpleNamespace(
            model="openai/gpt-4o",
            api_base=None,
            effort_models=[],
            reasoning_effort="high",
            force_required_tool_choice=False,
            parallel_tool_calls=False,
            timeout=300,
            prompt_cache=True,
            extra_headers=None,
            extra_body=None,
        ),
        runtime=types.SimpleNamespace(max_context_images=3),
        telemetry=types.SimpleNamespace(run_record_timings=False),
    )
    monkeypatch.setattr(runner, "load_settings", lambda: settings)
    monkeypatch.setattr(runner, "configure_sdk_model_defaults", lambda _settings: None)
    monkeypatch.setattr(runner, "uses_chat_completions_tool_schema", lambda *_a: False)
    monkeypatch.setattr(todo_tools, "hydrate_todos_from_disk", lambda _state_dir: None)
    monkeypatch.setattr(notes_tools, "hydrate_notes_from_disk", lambda _state_dir: None)

    async def _create_or_reuse(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        return {"client": object(), "session": object(), "caido_client": None}

    async def _cleanup(*_args: Any, **_kwargs: Any) -> None:
        return None

    monkeypatch.setattr(session_manager, "create_or_reuse", _create_or_reuse)
    monkeypatch.setattr(session_manager, "cleanup", _cleanup)
    monkeypatch.setattr(runner, "build_root_task", lambda _scan_config: "task")
    monkeypatch.setattr(runner, "build_scope_context", lambda _scan_config: {})
    monkeypatch.setattr(runner, "make_model_settings", lambda *_a, **_k: ModelSettings())
    monkeypatch.setattr(
        runner,
        "build_strix_agent",
        lambda **_kwargs: Agent(name="Root Agent", instructions=_ROOT_PROMPT),
    )
    monkeypatch.setattr(
        runner,
        "make_child_factory",
        lambda **_kwargs: lambda **_k: Agent(name="Auth Agent", instructions=_CHILD_PROMPT),
    )

    async def _resume(
        items: list[dict[str, Any]],
        *,
        instruction: str = "",
        mailbox: Any = None,
        child_items: list[dict[str, Any]] | None = None,
        who: str = "root",
    ) -> list[list[dict[str, Any]]]:
        snapshot: dict[str, Any] = {
            "statuses": {ROOT: "completed"},
            "parent_of": {ROOT: None},
            "names": {ROOT: "Root Agent"},
        }
        if child_items is not None:
            snapshot["statuses"][CHILD] = "running"
            snapshot["parent_of"][CHILD] = ROOT
            snapshot["names"][CHILD] = "Auth Agent"
            snapshot["metadata"] = {CHILD: {"task": _CHILD_TASK["content"], "skills": []}}
        if mailbox:
            snapshot["mailboxes"] = {ROOT: mailbox}
            snapshot["pending_counts"] = {ROOT: len(mailbox)}
        (tmp_path / "agents.json").write_text(json.dumps(snapshot), encoding="utf-8")
        saved = SQLiteSession(ROOT, tmp_path / "agents.db")
        await saved.add_items(items)  # type: ignore[arg-type]
        saved.close()
        if child_items is not None:
            saved_child = SQLiteSession(CHILD, tmp_path / "agents.db")
            await saved_child.add_items(child_items)  # type: ignore[arg-type]
            saved_child.close()

        coordinator = AgentCoordinator()
        model = _RecordingModel(coordinator, with_child=child_items is not None)
        monkeypatch.setattr(runner, "StrixProvider", lambda: _Provider(model))
        scan_config: dict[str, Any] = {"targets": [], "scan_mode": "deep"}
        if instruction:
            scan_config["resume_instruction"] = instruction
        await runner.run_strix_scan(
            scan_config=scan_config, scan_id="scan-resume", image="img", coordinator=coordinator
        )
        return model.calls[who]

    return _resume


def _text(item: dict[str, Any]) -> str:
    content = item.get("content")
    if isinstance(content, str):
        return content
    return "".join(part.get("text", "") for part in content or [] if isinstance(part, dict))


@pytest.mark.asyncio
async def test_a_resume_instruction_is_the_last_item_of_the_first_request(
    resumed_scan: Any,
) -> None:
    inputs = await resumed_scan(ENDS_ON_REPLY, instruction=INSTRUCTION)

    first = inputs[0]
    assert first[-1] == {"role": "user", "content": INSTRUCTION}
    # The saved conversation is replayed whole, the earlier final reply included.
    assert first[-2]["role"] == "assistant"
    assert _text(first[-2]) == "The scan is complete."
    assert len(first) == len(ENDS_ON_REPLY) + 1


@pytest.mark.asyncio
async def test_a_resume_without_an_instruction_never_ends_on_the_model_reply(
    resumed_scan: Any,
) -> None:
    inputs = await resumed_scan(ENDS_ON_REPLY)

    first = inputs[0]
    assert first[-1]["role"] == "user"
    assert _text(first[-1]) == resume.CONTINUE_NOTE.format(finish_tool="finish_scan")
    assert _text(first[-2]) == "The scan is complete."
    assert len(first) == len(ENDS_ON_REPLY) + 1


@pytest.mark.asyncio
async def test_a_resume_that_ends_on_a_tool_output_is_replayed_unchanged(
    resumed_scan: Any,
) -> None:
    inputs = await resumed_scan(ENDS_ON_TOOL_OUTPUT)

    first = inputs[0]
    assert first[-1]["type"] == "function_call_output"
    assert len(first) == len(ENDS_ON_TOOL_OUTPUT)


@pytest.mark.asyncio
async def test_messages_queued_before_the_restart_come_before_the_instruction(
    resumed_scan: Any,
) -> None:
    queued = [{"from": "child001", "type": "completion", "content": "Late report."}]
    inputs = await resumed_scan(ENDS_ON_REPLY, instruction=INSTRUCTION, mailbox=queued)

    first = inputs[0]
    assert first[-1] == {"role": "user", "content": INSTRUCTION}
    assert "Late report." in _text(first[-2])
    assert _text(first[-3]) == "The scan is complete."


@pytest.mark.parametrize(
    ("items", "expected"),
    [
        ([], False),
        ([_CHECKPOINT], False),
        (ENDS_ON_TOOL_OUTPUT, False),
        (ENDS_ON_REPLY, True),
        ([_CHECKPOINT, {"role": "assistant", "content": "plain reply"}], True),
        ([_CHECKPOINT, {"type": "reasoning", "id": "rs_1", "summary": []}], True),
    ],
    ids=["empty", "user", "tool-output", "assistant-message", "easy-assistant", "reasoning"],
)
def test_only_a_session_ending_on_the_model_side_needs_a_user_turn(
    items: list[dict[str, Any]], *, expected: bool
) -> None:
    assert resume.needs_user_turn(items) is expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "last_item", [_CHILD_REPLY, _CHILD_REASONING], ids=["assistant-message", "reasoning"]
)
async def test_a_respawned_sub_agent_never_opens_on_its_own_model_turn(
    resumed_scan: Any, last_item: dict[str, Any]
) -> None:
    child_items = [*CHILD_ENDS_ON_TOOL_OUTPUT, last_item]
    inputs = await resumed_scan(ENDS_ON_TOOL_OUTPUT, child_items=child_items, who="child")

    first = inputs[0]
    assert first[-1]["role"] == "user"
    assert _text(first[-1]) == resume.SUBAGENT_CONTINUE_NOTE.format(finish_tool="agent_finish")
    assert first[-2]["type"] == last_item["type"]
    assert len(first) == len(child_items) + 1


@pytest.mark.asyncio
async def test_a_respawned_sub_agent_that_ends_on_a_tool_output_is_replayed_unchanged(
    resumed_scan: Any,
) -> None:
    inputs = await resumed_scan(
        ENDS_ON_TOOL_OUTPUT, child_items=CHILD_ENDS_ON_TOOL_OUTPUT, who="child"
    )

    first = inputs[0]
    assert first[-1]["type"] == "function_call_output"
    assert len(first) == len(CHILD_ENDS_ON_TOOL_OUTPUT)
