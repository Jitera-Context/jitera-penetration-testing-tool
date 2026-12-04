"""Evidence a vulnerability report records that is not an HTTP exchange (Jitera fork).

A finding is often proven by something other than a request and its response:
the command an injection ran and what it printed, what a browser showed (and
the screenshot that shows it), a call the test server received, data the
attack read, or a count or a time it measured. ``evidence_items`` records each
as fields, so Jitera's report shows it under its kind ("Command run / Output",
"What was done / What the screen showed", ...) instead of inside the evidence
prose. Captured HTTP exchanges stay in ``http_exchange_ids``.

Each item is an object with a ``kind`` and that kind's fields (required first),
plus an optional short ``label``:

- ``command``: ``command`` (what was run), ``output`` (an excerpt of what it printed)
- ``browser``: ``action`` (what was done), ``observation`` (what the screen
  showed), ``screenshot`` (the file name of a screenshot saved under
  ``/workspace/.agent-browser-screenshots/``)
- ``callback``: ``host`` (the test server that received the call),
  ``received_at`` (when, ISO 8601), ``detail`` (what the call carried)
- ``data``: ``what`` (what was read), ``sample`` (a masked excerpt of it)
- ``measurement``: ``what`` (what was counted or timed), ``value`` (the
  number), ``unit``

At most ``MAX_ITEMS`` items; each text is cut to its field's limit. Every text
is masked before it is kept: a credential-like value (a password, token, API
key, cookie or session after ``=`` or ``:``, the credential of an Authorization
header whatever its scheme, a bearer or basic credential, a JWT, an AWS access
key id, a private key block) becomes ``[masked N chars]``.
"""

from __future__ import annotations

import math
import re
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit


MAX_ITEMS = 16
SCREENSHOT_DIR = "/workspace/.agent-browser-screenshots/"

# Each kind's fields, required ones first, and how many of them are required.
KIND_FIELDS: dict[str, tuple[tuple[str, ...], int]] = {
    "command": (("command", "output"), 2),
    "browser": (("action", "observation", "screenshot"), 2),
    "callback": (("host", "received_at", "detail"), 2),
    "data": (("what", "sample"), 2),
    "measurement": (("what", "value", "unit"), 2),
}
_LIMITS = {
    "label": 200,
    "command": 2000,
    "output": 4000,
    "action": 1000,
    "observation": 2000,
    "screenshot": 128,
    "host": 253,
    "received_at": 64,
    "detail": 2000,
    "what": 500,
    "sample": 2000,
    "unit": 32,
}
_TRUNCATED = " [truncated]"

_SCREENSHOT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,123}\.(?:png|jpe?g|webp)$", re.IGNORECASE)
_HOST = re.compile(r"^(?:[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*|\[[0-9A-Fa-f:.]+\])(?::\d{1,5})?$")

# Secrets masked whole: a private key block, a JWT, an AWS access key id.
_SECRETS = (
    re.compile(
        r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.S
    ),
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"),
    re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
)
# An Authorization (or Proxy-Authorization) header's value is "scheme? credential":
# the scheme stays and the credential after it is masked, whatever the scheme
# (Bearer, Token, ApiKey, SSWS, ...). A credential of name=value parameters
# (Digest, AWS4-HMAC-SHA256) is masked whole. A value of one word is the
# credential; a scheme word is never taken for it, even once its credential is masked.
_AUTH_PARAM = r"[A-Za-z0-9_-]+=(?:\\?\"(?:[^\"\\\n]|\\[^\"\n])*\\?\"|[^\s,\"']+)"
_AUTHORIZATION = re.compile(
    r"(?i)((?<![A-Za-z0-9])authorization[\"']?\s*[:=]\s*[\"']?)"
    r"(?:([A-Za-z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)*)([ \t]+)(?!\[masked)"
    rf"({_AUTH_PARAM}(?:\s*,\s*{_AUTH_PARAM})*|[^\s\"',;]+)"
    r"|(?!\[masked)([^\s\"',;]{4,})(?![^\s\"',;]|[ \t]+\[masked))"
)
# A bearer or basic credential: the scheme stays.
_SCHEME_CREDENTIAL = re.compile(r"(?i)\b(bearer|basic)(\s+)([A-Za-z0-9._~+/=-]{8,})")
# The value after a credential-like name and = or : (DB_PASSWORD=..., "token": "...",
# MYSQL_PWD=..., DB_PASS=..., "pass": "..."). The name starts a word and has at
# most 64 characters before the credential word: an unbounded prefix made every
# start inside a long run of letters and digits rescan the run (quadratic: 71 s
# for 32,000 characters, holding the GIL).
_CREDENTIAL_VALUE = re.compile(
    r"(?i)((?:(?<![A-Za-z0-9_-])[A-Za-z0-9_-]{0,64}?"
    r"(?:password|passwd|passphrase|secret(?:[_-]?key(?:[_-]?base)?)?|token|api[_-]?key|"
    r"access[_-]?key|private[_-]?key|cookie|session[_-]?id|[_-](?:pass|pwd))"
    r"|(?<![A-Za-z0-9_-])pass)[\"']?\s*[:=]\s*[\"']?)"
    r"(?!(?:bearer|basic)\s)(?!\[masked)([^\s\"',;&]{4,})"
)


def _masked(value: str) -> str:
    return f"[masked {len(value)} chars]"


def _mask_authorization(match: re.Match[str]) -> str:
    name, scheme, space, credential, bare = match.groups()
    if bare is not None:
        return name + _masked(bare)
    # A scheme is a name ("Token", "AWS4-HMAC-SHA256"); a word with digits and no
    # hyphen is a credential with more text after it, so it is masked as well.
    if len(scheme) > 24 or (any(c.isdigit() for c in scheme) and "-" not in scheme):
        scheme = _masked(scheme)
    return name + scheme + space + _masked(credential)


def mask_secrets(text: str) -> str:
    """``text`` with every credential-like value replaced by ``[masked N chars]``."""
    text = _AUTHORIZATION.sub(_mask_authorization, text)
    for pattern in _SECRETS:
        text = pattern.sub(lambda m: _masked(m.group(0)), text)
    text = _SCHEME_CREDENTIAL.sub(lambda m: m.group(1) + m.group(2) + _masked(m.group(3)), text)
    return _CREDENTIAL_VALUE.sub(lambda m: m.group(1) + _masked(m.group(2)), text)


def _text(field: str, value: Any) -> str:
    limit = _LIMITS[field]
    raw = str(value).strip()
    # Only twice the field's limit is masked (a masked value is shorter than the
    # value): the rest would be cut off anyway.
    text = mask_secrets(raw[: 2 * limit])
    if len(raw) > 2 * limit or len(text) > limit:
        text = text[: limit - len(_TRUNCATED)].rstrip() + _TRUNCATED
    return text


def _screenshot(raw: str) -> str | None:
    name = raw.removeprefix(SCREENSHOT_DIR) if raw.startswith(SCREENSHOT_DIR) else raw
    return name if _SCREENSHOT.match(name) else None


def _host(raw: str) -> str | None:
    if "://" in raw:
        parts = urlsplit(raw)
        raw = parts.netloc.rsplit("@", 1)[-1]
    return raw.lower() if _HOST.match(raw) else None


def _time(raw: str) -> str | None:
    try:
        moment = datetime.fromisoformat(raw.replace("Z", "+00:00").replace(" UTC", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _number(raw: Any) -> int | float | None:
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int | float):
        number = raw
    else:
        try:
            number = float(str(raw).strip())
        except ValueError:
            return None
    if not math.isfinite(number):
        return None
    return int(number) if float(number).is_integer() and abs(number) < 2**53 else float(number)


def _field(i: int, name: str, value: Any) -> tuple[Any, str | None]:
    """One field of an item as it is kept, or why it cannot be."""
    text = str(value).strip()
    if name == "screenshot":
        screenshot = _screenshot(text)
        error = (
            f"evidence_items[{i}]: screenshot {text!r} is not the file name of a screenshot "
            f"you saved (under {SCREENSHOT_DIR}, e.g. 'stored-xss.png')"
        )
        return screenshot, None if screenshot else error
    if name == "host":
        host = _host(text)
        return host, None if host else f"evidence_items[{i}]: host {text!r} is not a host name"
    if name == "received_at":
        moment = _time(text)
        error = (
            f"evidence_items[{i}]: received_at {text!r} is not a time "
            "(ISO 8601, e.g. '2026-12-04T10:15:03Z')"
        )
        return moment, None if moment else error
    if name == "value":
        number = _number(value)
        error = f"evidence_items[{i}]: value {text!r} is not a number"
        return number, None if number is not None else error
    return _text(name, value), None


def _item(i: int, raw: Any) -> tuple[dict[str, Any] | None, list[str]]:
    if not isinstance(raw, dict):
        return None, [f"evidence_items[{i}] must be an object with a kind"]
    kind = str(raw.get("kind") or "").strip().lower()
    if kind not in KIND_FIELDS:
        return None, [
            f"evidence_items[{i}]: kind {raw.get('kind')!r} is not one of {list(KIND_FIELDS)}"
            " (an HTTP exchange goes in http_exchange_ids)"
        ]
    fields, required = KIND_FIELDS[kind]
    given = {
        name: raw[name]
        for name in ("label", *fields)
        if raw.get(name) is not None and str(raw[name]).strip()
    }
    missing = [name for name in fields[:required] if name not in given]
    if missing:
        needs = " and ".join(repr(name) for name in fields[:required])
        return None, [
            f"evidence_items[{i}]: a {kind} item needs {needs}"
            f" (missing {', '.join(repr(name) for name in missing)})"
        ]
    item: dict[str, Any] = {"kind": kind}
    errors: list[str] = []
    for name, value in given.items():
        item[name], error = _field(i, name, value)
        if error:
            errors.append(error)
    return (None if errors else item), errors


def normalize_evidence_items(raw: Any) -> tuple[list[dict[str, Any]] | None, list[str]]:
    """The evidence items a report keeps, masked and bounded, and an error for
    each item that cannot be kept. ``None`` when ``raw`` is ``None``."""
    if raw is None:
        return None, []
    if not isinstance(raw, list):
        return None, ["evidence_items must be a list of objects, each with a kind"]
    if len(raw) > MAX_ITEMS:
        return None, [f"evidence_items can hold at most {MAX_ITEMS} items"]
    items: list[dict[str, Any]] = []
    errors: list[str] = []
    for i, entry in enumerate(raw):
        item, item_errors = _item(i, entry)
        errors.extend(item_errors)
        if item is not None and item not in items:
            items.append(item)
    return items, errors
