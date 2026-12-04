"""What a coverage row is keyed by (Jitera fork).

Under the Jitera profile a row names the test it ran by its OWASP WSTG 4.2 id
("WSTG-ATHZ-04"), so the AI Controller can lay coverage out as the guide's
checklist without guessing what "IDOR / object-level authorization" meant.
Any spelling of an id is written as the guide writes it; anything else is
refused with the tests closest to what the agent wrote ("SQL injection" gets
WSTG-INPV-05 Testing for SQL Injection), so the next call can name one.
When the scan has an asset list (``strix.jitera.asset_map``), the surface is
one of its operationIds, what the run reached that the list does not hold, or
the repository file a check of the code alone looked at.

Upstream's profile keeps its free-text surfaces and risk areas.
"""

from __future__ import annotations

import difflib
import itertools
import re
from urllib.parse import urlsplit

from strix.jitera import brand
from strix.jitera.asset_map import load_asset_map, surface_key
from strix.jitera.coverage_wstg import SKILL_WSTG
from strix.jitera.report_standards import canonical_wstg
from strix.jitera.report_wstg import WSTG_TEST_NAMES, WSTG_VERSION


# How many tests a refusal suggests.
CLOSEST_LIMIT = 5

# A risk area may name the test, then say more: "WSTG-ATHZ-04 (IDOR on keys)".
_LEADING_ID = re.compile(r"^\s*(WSTG-(?:V\d+-)?[A-Z]{4}-\d{2})(?![A-Za-z0-9])", re.IGNORECASE)
_ID_LIKE = re.compile(r"\b(?:WSTG|[A-Z]{4}-\d{1,2})\b", re.IGNORECASE)
_STOP_WORDS = frozenset(
    {"a", "an", "and", "for", "in", "of", "on", "the", "to", "via", "with", "test", "testing"}
)
# Words people write that neither a test's name nor a skill's phrasing holds.
_ALIASES: dict[str, tuple[str, ...]] = {
    "cors": ("WSTG-CLNT-07",),
    "hsts": ("WSTG-CONF-07",),
    "tls": ("WSTG-CRYP-01",),
    "ssl": ("WSTG-CRYP-01",),
    "jwt": ("WSTG-SESS-01", "WSTG-ATHN-04"),
    "bfla": ("WSTG-ATHZ-02", "WSTG-ATHZ-03"),
    "rate": ("WSTG-BUSL-05", "WSTG-ATHN-03"),
}


def _words(text: str) -> list[str]:
    return [word for word in re.findall(r"[a-z0-9]+", text.lower()) if word not in _STOP_WORDS]


def _related(word: str, other: str) -> bool:
    if word == other:
        return True
    return min(len(word), len(other)) >= 4 and (word.startswith(other) or other.startswith(word))


def closest_wstg(text: str, limit: int = CLOSEST_LIMIT) -> list[str]:
    """The WSTG 4.2 tests nearest to ``text``, best first: by an id it nearly
    spells, a common abbreviation, a skill phrasing it matches, and the words
    it shares with a test's name (a word few names hold counts for more)."""
    # The report package loads the report state; the coverage tool imports this
    # module, so the phrasings are read only when a refusal needs them.
    from strix.report.coverage import _skill_phrasings  # noqa: PLC0415

    order = {test: i for i, test in enumerate(WSTG_TEST_NAMES)}
    scores: dict[str, float] = dict.fromkeys(WSTG_TEST_NAMES, 0.0)
    if _ID_LIKE.search(text):
        near = difflib.get_close_matches(text.strip().upper(), list(order), limit, 0.6)
        for rank, test in enumerate(near):
            scores[test] += 4 + len(near) - rank
    words = _words(text)
    for word in words:
        for test in _ALIASES.get(word, ()):
            scores[test] += 3
    haystack = " ".join(re.findall(r"[a-z0-9]+", text.lower()))
    for skill, tests in SKILL_WSTG.items():
        if any(all(term in haystack for term in terms) for terms in _skill_phrasings(skill)):
            for test in tests:
                scores[test] += 2
    for word in words:
        holders = [test for test in order if any(_related(word, n) for n in _name_words(test))]
        for test in holders:
            scores[test] += 1 / len(holders)
    ranked = sorted(
        (test for test in scores if scores[test] > 0), key=lambda t: (-scores[t], order[t])
    )
    return ranked[:limit]


def _name_words(test: str) -> list[str]:
    """A test's name words, and each pair run together ("Lock Out" is also "lockout")."""
    words = _words(WSTG_TEST_NAMES[test])
    return words + [a + b for a, b in itertools.pairwise(words)]


def _named(tests: list[str]) -> str:
    return ", ".join(f"{test} ({WSTG_TEST_NAMES[test]})" for test in tests)


def risk_area_key(risk_area: str) -> tuple[str, str | None]:
    """The WSTG 4.2 test id a coverage row's ``risk_area`` names, or the error
    that refuses it."""
    match = _LEADING_ID.match(risk_area)
    test = canonical_wstg(match.group(1)) if match else None
    if test is not None and match is not None:
        if re.search(r"WSTG-", risk_area[match.end() :], re.IGNORECASE):
            return risk_area, (
                f"risk_area {risk_area.strip()!r} names more than one WSTG test. Record one row "
                "per test: the surface with each test's id."
            )
        return test, None
    closest = closest_wstg(risk_area)
    hint = (
        f"The closest: {_named(closest)}."
        if closest
        else 'For example "WSTG-ATHZ-04" (insecure direct object references), "WSTG-INPV-05" '
        '(SQL injection) or "WSTG-INPV-19" (server-side request forgery).'
    )
    return risk_area, (
        f"risk_area {risk_area.strip()!r} is not an OWASP WSTG {WSTG_VERSION} test id. Name the "
        f"WSTG test you ran on this surface by its id. {hint}"
    )


def _target_hosts() -> tuple[str, ...]:
    """The hosts of the scan's own targets: its URLs, its IP addresses and its API
    specifications' base URLs."""
    # Imported here like the phrasings below: the report package loads the report
    # state, and the coverage tool imports this module.
    from strix.core.inputs import build_scope_context  # noqa: PLC0415
    from strix.report.state import get_global_report_state  # noqa: PLC0415

    config = getattr(get_global_report_state(), "scan_config", None)
    if not isinstance(config, dict):
        return ()
    hosts: list[str] = []
    for target in build_scope_context(config)["authorized_targets"]:
        value = str(target["value"]).strip()
        if target["type"] in {"web_application", "ip_address"} and value:
            host = urlsplit(value if "://" in value else f"//{value}").hostname
            if host:
                hosts.append(host)
    return tuple(hosts)


def coverage_keys(surface: str, risk_area: str) -> tuple[str, str, list[str]]:
    """The ``surface`` and ``risk_area`` a coverage row is keyed by, and the
    errors that refuse them. Under upstream's profile both pass unchanged."""
    if brand.current() is not brand.JITERA:
        return surface, risk_area, []
    errors: list[str] = []
    assets = load_asset_map() if surface.strip() else None
    if assets is not None:
        surface, surface_error = surface_key(assets, surface, _target_hosts())
        if surface_error:
            errors.append(surface_error)
    if risk_area.strip():
        risk_area, risk_error = risk_area_key(risk_area)
        if risk_error:
            errors.append(risk_error)
    return surface, risk_area, errors
