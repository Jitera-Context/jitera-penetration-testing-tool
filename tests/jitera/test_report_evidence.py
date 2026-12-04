"""A vulnerability report records evidence that is not an HTTP exchange (Jitera fork)."""

from __future__ import annotations

import json
import string
import time
from typing import TYPE_CHECKING, Any

import pytest

from strix.jitera.report_evidence import MAX_ITEMS, mask_secrets, normalize_evidence_items
from strix.report.state import ReportState, set_global_report_state
from strix.tools.reporting.tool import (
    _collect_update_changes,
    _do_create,
    _do_update,
    create_vulnerability_report,
    update_vulnerability_report,
)


if TYPE_CHECKING:
    from pathlib import Path


_VECTOR = "CVSS:4.0/AV:N/AC:L/AT:N/PR:N/UI:N/VC:H/VI:H/VA:H/SC:N/SI:N/SA:N"
_JWT = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0In0.c2lnbmF0dXJlLXZhbHVl"
_PEM = "-----BEGIN RSA PRIVATE KEY-----\nMIIE\n-----END RSA PRIVATE KEY-----"
_ITEMS: list[dict[str, Any]] = [
    {"kind": "command", "label": "Injected", "command": "id", "output": "uid=33(www-data)"},
    {
        "kind": "browser",
        "action": "Opened /notes/7 as another user",
        "observation": "The injected script ran and showed an alert",
        "screenshot": "/workspace/.agent-browser-screenshots/stored-xss.png",
    },
    {
        "kind": "callback",
        "host": "https://oast.example.net/abc",
        "received_at": "2026-12-04 10:15:03 UTC",
        "detail": "GET /abc from 203.0.113.7",
    },
    {"kind": "data", "what": "The server's .env", "sample": "DB_PASSWORD=hunter2hunter2"},
    {"kind": "measurement", "what": "Wrong passwords accepted in a row", "value": "500"},
]


@pytest.fixture
def report_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ReportState:
    monkeypatch.chdir(tmp_path)
    state = ReportState(run_name="test-run")
    set_global_report_state(state)
    return state


def test_each_kind_keeps_its_fields() -> None:
    items, errors = normalize_evidence_items(_ITEMS)

    assert errors == []
    assert items == [
        {"kind": "command", "label": "Injected", "command": "id", "output": "uid=33(www-data)"},
        {
            "kind": "browser",
            "action": "Opened /notes/7 as another user",
            "observation": "The injected script ran and showed an alert",
            "screenshot": "stored-xss.png",
        },
        {
            "kind": "callback",
            "host": "oast.example.net",
            "received_at": "2026-12-04T10:15:03Z",
            "detail": "GET /abc from 203.0.113.7",
        },
        {"kind": "data", "what": "The server's .env", "sample": "DB_PASSWORD=[masked 14 chars]"},
        {"kind": "measurement", "what": "Wrong passwords accepted in a row", "value": 500},
    ]
    assert normalize_evidence_items(None) == (None, [])
    assert normalize_evidence_items([]) == ([], [])


@pytest.mark.parametrize(
    ("text", "masked"),
    [
        ("DB_PASSWORD=hunter2hunter2", "DB_PASSWORD=[masked 14 chars]"),
        ('{"api_key": "sk-live-1234567890"}', '{"api_key": "[masked 18 chars]"}'),
        ("Authorization: Bearer abcdefghijklmnop", "Authorization: Bearer [masked 16 chars]"),
        ("Cookie: sid=abc123def; theme=dark", "Cookie: [masked 13 chars]; theme=dark"),
        ("key AKIAIOSFODNN7EXAMPLE", "key [masked 20 chars]"),
        (f"t={_JWT}", f"t=[masked {len(_JWT)} chars]"),
        (_PEM, f"[masked {len(_PEM)} chars]"),
        ("uid=0(root) gid=0(root)", "uid=0(root) gid=0(root)"),
        ("password=[masked 8 chars]", "password=[masked 8 chars]"),
    ],
)
def test_credentials_are_masked(text: str, masked: str) -> None:
    assert mask_secrets(text) == masked


_HEX40 = "9944b09199c62bcf9418ad846dd0e4bbdfc6ee4b"


@pytest.mark.parametrize(
    ("text", "masked"),
    [
        (f"Authorization: Token {_HEX40}", "Authorization: Token [masked 40 chars]"),
        (f"Authorization: ApiKey {_HEX40}", "Authorization: ApiKey [masked 40 chars]"),
        (
            "Authorization: SSWS 00QCjAl4MlV-WPXM-ABCDEFGHIJKLMNOPQ",
            "Authorization: SSWS [masked 34 chars]",
        ),
        (
            'Authorization: Digest username="admin", realm="api", '
            'response="6629fae49393a05397450978507c4ef1"',
            "Authorization: Digest [masked 74 chars]",
        ),
        (
            '{"Authorization": "Digest username=\\"admin\\", response=\\"6629fae4\\""}',
            '{"Authorization": "Digest [masked 41 chars]"}',
        ),
        (
            "Authorization: AWS4-HMAC-SHA256 Credential=AKIAIOSFODNN7EXAMPLE/20130524/us-east-1/"
            "s3/aws4_request, SignedHeaders=host;x-amz-date, Signature=fe5f80f77d5fa3beca038a24",
            "Authorization: AWS4-HMAC-SHA256 [masked 133 chars]",
        ),
        (
            f'curl -H "Authorization: Token {_HEX40}" https://app.example.com/api',
            'curl -H "Authorization: Token [masked 40 chars]" https://app.example.com/api',
        ),
        (
            "curl -H 'Proxy-Authorization: Basic dXNlcjpwYXNzd29yZA==' https://app.example.com/",
            "curl -H 'Proxy-Authorization: Basic [masked 20 chars]' https://app.example.com/",
        ),
        (f"authorization: {_HEX40}", "authorization: [masked 40 chars]"),
        # A word with digits is no scheme's name: masked with the word after it.
        (
            "Authorization: abc123def was sent",
            "Authorization: [masked 9 chars] [masked 3 chars] sent",
        ),
        ("No Authorization header was sent", "No Authorization header was sent"),
    ],
)
def test_an_authorization_credential_is_masked_whatever_its_scheme(text: str, masked: str) -> None:
    assert mask_secrets(text) == masked
    # Masked text stays as it is: a scheme word is never taken for the credential.
    assert mask_secrets(masked) == masked


@pytest.mark.parametrize(
    ("text", "masked"),
    [
        ("MYSQL_PWD=Sup3rS3cret!", "MYSQL_PWD=[masked 12 chars]"),
        ("DB_PASS=Sup3rS3cret!", "DB_PASS=[masked 12 chars]"),
        ("export REDIS-PASS='Sup3rS3cret!'", "export REDIS-PASS='[masked 12 chars]'"),
        (
            '{"user": "admin", "pass": "Sup3rS3cret!"}',
            '{"user": "admin", "pass": "[masked 12 chars]"}',
        ),
        ("SECRET_KEY=django-insecure-abc123", "SECRET_KEY=[masked 22 chars]"),
        ("secret_key_base: 4f2a9c0e1b7d", "secret_key_base: [masked 12 chars]"),
        ("PWD=/workspace/app OLDPWD=/workspace", "PWD=/workspace/app OLDPWD=/workspace"),
        ("bypass: true", "bypass: true"),
    ],
)
def test_password_assignments_are_masked(text: str, masked: str) -> None:
    assert mask_secrets(text) == masked


def test_items_are_bounded() -> None:
    long_output = "x" * 10_000
    items, errors = normalize_evidence_items(
        [{"kind": "command", "command": "cat big.log", "output": long_output}]
    )

    assert errors == []
    assert items is not None
    assert len(items[0]["output"]) == 4000
    assert items[0]["output"].endswith(" [truncated]")

    _items, errors = normalize_evidence_items(
        [{"kind": "command", "command": "id", "output": "uid=0"}] * (MAX_ITEMS + 1)
    )
    assert errors == [f"evidence_items can hold at most {MAX_ITEMS} items"]


def _alphanumeric_run(length: int) -> str:
    alphabet = string.ascii_letters + string.digits
    return "".join(alphabet[(i * i + 7 * i) % len(alphabet)] for i in range(length))


def test_masking_a_long_run_of_letters_and_digits_takes_linear_time() -> None:
    # The unbounded name prefix took 71 s on this and held the GIL: every agent froze.
    run = _alphanumeric_run(32_000)
    started = time.perf_counter()

    assert mask_secrets(run) == run
    assert mask_secrets(f"api_key={run}") == "api_key=[masked 32000 chars]"
    assert time.perf_counter() - started < 1.0


def test_only_twice_a_fields_limit_is_masked() -> None:
    pem = "-----BEGIN RSA PRIVATE KEY-----\n" + "A" * 6_000 + "\n-----END RSA PRIVATE KEY-----"
    started = time.perf_counter()
    items, errors = normalize_evidence_items(
        [
            {
                "kind": "command",
                "command": "xxd -p dump.bin",
                "output": _alphanumeric_run(1_000_000),
            },
            {"kind": "command", "command": "cat key.pem", "output": pem + "\n" + "x" * 3_000},
        ]
    )

    assert time.perf_counter() - started < 1.0
    assert errors == []
    assert items is not None
    assert len(items[0]["output"]) == 4000
    # Masking shortened what was read below the limit, but the rest was not read.
    assert items[1]["output"].startswith("[masked 6062 chars]\nxxx")
    assert items[1]["output"].endswith("x [truncated]")


@pytest.mark.parametrize(
    ("item", "error"),
    [
        ({"kind": "http", "request": "GET /"}, "an HTTP exchange goes in http_exchange_ids"),
        ({"kind": "command", "command": "id"}, "a command item needs 'command' and 'output'"),
        (
            {"kind": "browser", "action": "a", "observation": "b", "screenshot": "../../etc/x.png"},
            "is not the file name of a screenshot you saved",
        ),
        (
            {"kind": "browser", "action": "a", "observation": "b", "screenshot": "a.svg"},
            "file name",
        ),
        (
            {"kind": "callback", "host": "not a host", "received_at": "2026-12-04T10:00:00Z"},
            "host",
        ),
        ({"kind": "callback", "host": "oast.example.net", "received_at": "yesterday"}, "ISO 8601"),
        ({"kind": "measurement", "what": "time", "value": "fast"}, "is not a number"),
        ({"kind": "measurement", "what": "time", "value": float("inf")}, "is not a number"),
        ("a sentence", "must be an object"),
    ],
)
def test_an_item_that_cannot_be_kept_is_refused(item: Any, error: str) -> None:
    items, errors = normalize_evidence_items([item])

    assert items == []
    assert len(errors) == 1
    assert errors[0].startswith("evidence_items[0]")
    assert error in errors[0]


def test_a_list_is_required() -> None:
    assert normalize_evidence_items({"kind": "command"}) == (
        None,
        ["evidence_items must be a list of objects, each with a kind"],
    )


async def _file(**overrides: Any) -> dict[str, Any]:
    fields: dict[str, Any] = {
        "title": "Command injection in the image converter",
        "description": "The converter passes the file name to a shell.",
        "impact": "Commands run as the web server's user.",
        "target": "https://app.example.com",
        "technical_analysis": "The handler interpolates the name into a shell command.",
        "poc_description": "1. Upload a file named `;id;.png`",
        "poc_script_code": "curl -F 'f=@x;filename=;id;.png' https://app.example.com/convert",
        "remediation_steps": "Pass arguments without a shell.",
        "evidence": "The response carries the output of `id`.",
        "assumptions": "A signed-in user.",
        "counterevidence": "No escaping or allow-list found on the name.",
        "confidence": "high",
        "severity_change_conditions": "Lower if the worker runs without privileges.",
        "fix_effort": "low",
        "cvss_vector": _VECTOR,
        "endpoint": "/convert",
        "method": "POST",
        "cve": None,
        "cwe": "CWE-78",
        "code_locations": None,
    }
    fields.update(overrides)
    return await _do_create(**fields)


async def test_a_report_keeps_its_evidence_items(report_state: ReportState) -> None:
    result = await _file(evidence_items=_ITEMS)

    assert result["success"] is True
    report_state.save_run_data()
    saved = json.loads((report_state.get_run_dir() / "vulnerabilities.json").read_text())
    assert saved[0]["evidence_items"][0] == {
        "kind": "command",
        "label": "Injected",
        "command": "id",
        "output": "uid=33(www-data)",
    }
    assert saved[0]["evidence_items"][1]["screenshot"] == "stored-xss.png"
    assert saved[0]["evidence_items"][3]["sample"] == "DB_PASSWORD=[masked 14 chars]"


async def test_a_report_without_evidence_items_has_none(report_state: ReportState) -> None:
    assert (await _file())["success"] is True

    assert "evidence_items" not in report_state.vulnerability_reports[0]


async def test_a_report_with_an_unusable_item_is_refused(report_state: ReportState) -> None:
    result = await _file(evidence_items=[{"kind": "command", "command": "id"}])

    assert result["success"] is False
    assert any(error.startswith("evidence_items[0]") for error in result["errors"])
    assert report_state.vulnerability_reports == []


def test_a_revision_replaces_or_removes_the_items() -> None:
    changes, errors = _collect_update_changes(
        {"evidence_items": [{"kind": "data", "what": "user list", "sample": "alice, bob"}]}
    )
    assert errors == []
    assert changes["evidence_items"] == [
        {"kind": "data", "what": "user list", "sample": "alice, bob"}
    ]

    changes, errors = _collect_update_changes({"evidence_items": []})
    assert errors == []
    assert changes["evidence_items"] == []

    changes, errors = _collect_update_changes({"evidence_items": [{"kind": "data"}]})
    assert "evidence_items" not in changes
    assert errors[0].startswith("evidence_items[0]")


async def test_a_revision_stores_the_items(report_state: ReportState) -> None:
    created = await _file()
    result = _do_update(
        report_id=created["report_id"],
        update_reason="The callback arrived after filing.",
        fields={
            "evidence_items": [
                {"kind": "callback", "host": "oast.example.net", "received_at": "2026-12-04T10:00Z"}
            ]
        },
    )

    assert result["success"] is True
    assert report_state.vulnerability_reports[0]["evidence_items"] == [
        {"kind": "callback", "host": "oast.example.net", "received_at": "2026-12-04T10:00:00Z"}
    ]


def test_both_tools_take_evidence_items() -> None:
    for tool in (create_vulnerability_report, update_vulnerability_report):
        assert "evidence_items" in tool.params_json_schema["properties"]
    described = create_vulnerability_report.params_json_schema["properties"]["evidence_items"]
    assert "measurement" in described.get("description", "")
