"""The standards a vulnerability report names (Jitera fork).

A finding is classified by its weakness (``cwe``) and, where the agent is sure
of them, by the OWASP requirements it fails, the tests that found it and the
OWASP Top 10 risks of an API (``owasp_api``, API Security Top 10:2023,
"API1:2023") or an AI feature (``owasp_llm``, Top 10 for LLM Applications
2025, "LLM01:2025") it is:
``asvs``, requirement ids of the OWASP Application Security Verification
Standard 5.0.0 ("v5.0.0-8.2.2"), and ``wstg``, test ids of the OWASP Web
Security Testing Guide 4.2 ("WSTG-ATHZ-04"). Only ids those standards define
are kept: an id the agent cannot place is refused, never guessed, since
Jitera's report prints them as the finding's classification.

The lists are the standards' own: every requirement of ASVS 5.0.0, generated
from its release file (``report_asvs``, fork/scripts/asvs-requirements.py), and
every test of WSTG 4.2 (OWASP/wstg v4.2, checklist/checklist.json).
"""

from __future__ import annotations

import re
from typing import Any

from strix.jitera.report_asvs import ASVS_REQUIREMENTS, ASVS_VERSION


WSTG_VERSION = "4.2"

# The most ids of each standard one report keeps.
MAX_IDS = 10

WSTG_TESTS = frozenset(
    {
        "WSTG-INFO-01",
        "WSTG-INFO-02",
        "WSTG-INFO-03",
        "WSTG-INFO-04",
        "WSTG-INFO-05",
        "WSTG-INFO-06",
        "WSTG-INFO-07",
        "WSTG-INFO-08",
        "WSTG-INFO-09",
        "WSTG-INFO-10",
        "WSTG-CONF-01",
        "WSTG-CONF-02",
        "WSTG-CONF-03",
        "WSTG-CONF-04",
        "WSTG-CONF-05",
        "WSTG-CONF-06",
        "WSTG-CONF-07",
        "WSTG-CONF-08",
        "WSTG-CONF-09",
        "WSTG-CONF-10",
        "WSTG-CONF-11",
        "WSTG-IDNT-01",
        "WSTG-IDNT-02",
        "WSTG-IDNT-03",
        "WSTG-IDNT-04",
        "WSTG-IDNT-05",
        "WSTG-ATHN-01",
        "WSTG-ATHN-02",
        "WSTG-ATHN-03",
        "WSTG-ATHN-04",
        "WSTG-ATHN-05",
        "WSTG-ATHN-06",
        "WSTG-ATHN-07",
        "WSTG-ATHN-08",
        "WSTG-ATHN-09",
        "WSTG-ATHN-10",
        "WSTG-ATHZ-01",
        "WSTG-ATHZ-02",
        "WSTG-ATHZ-03",
        "WSTG-ATHZ-04",
        "WSTG-SESS-01",
        "WSTG-SESS-02",
        "WSTG-SESS-03",
        "WSTG-SESS-04",
        "WSTG-SESS-05",
        "WSTG-SESS-06",
        "WSTG-SESS-07",
        "WSTG-SESS-08",
        "WSTG-SESS-09",
        "WSTG-INPV-01",
        "WSTG-INPV-02",
        "WSTG-INPV-03",
        "WSTG-INPV-04",
        "WSTG-INPV-05",
        "WSTG-INPV-06",
        "WSTG-INPV-07",
        "WSTG-INPV-08",
        "WSTG-INPV-09",
        "WSTG-INPV-10",
        "WSTG-INPV-11",
        "WSTG-INPV-12",
        "WSTG-INPV-13",
        "WSTG-INPV-14",
        "WSTG-INPV-15",
        "WSTG-INPV-16",
        "WSTG-INPV-17",
        "WSTG-INPV-18",
        "WSTG-INPV-19",
        "WSTG-ERRH-01",
        "WSTG-ERRH-02",
        "WSTG-CRYP-01",
        "WSTG-CRYP-02",
        "WSTG-CRYP-03",
        "WSTG-CRYP-04",
        "WSTG-BUSL-01",
        "WSTG-BUSL-02",
        "WSTG-BUSL-03",
        "WSTG-BUSL-04",
        "WSTG-BUSL-05",
        "WSTG-BUSL-06",
        "WSTG-BUSL-07",
        "WSTG-BUSL-08",
        "WSTG-BUSL-09",
        "WSTG-CLNT-01",
        "WSTG-CLNT-02",
        "WSTG-CLNT-03",
        "WSTG-CLNT-04",
        "WSTG-CLNT-05",
        "WSTG-CLNT-06",
        "WSTG-CLNT-07",
        "WSTG-CLNT-08",
        "WSTG-CLNT-09",
        "WSTG-CLNT-10",
        "WSTG-CLNT-11",
        "WSTG-CLNT-12",
        "WSTG-CLNT-13",
        "WSTG-APIT-01",
    }
)

# An ASVS id names its version, the way ASVS 5.0.0 cites a requirement
# ("v5.0.0-8.2.2"), so a requirement numbered by an older edition is never read
# as the 5.0.0 one that shares its number.
_ASVS = re.compile(
    r"^(?:OWASP\s*)?(?:ASVS[\s:-]*)?v?"
    + re.escape(ASVS_VERSION)
    + r"[\s:-]*V?(\d{1,2}\.\d{1,2}\.\d{1,2})$",
    re.IGNORECASE,
)
_WSTG = re.compile(r"^WSTG-(?:V\d+-)?([A-Z]{4})-(\d{2})$", re.IGNORECASE)


def canonical_wstg(item: str) -> str | None:
    """A WSTG 4.2 test id written as the guide writes it ("WSTG-ATHZ-04"), from
    any case or a versioned spelling ("wstg-v42-athz-04"); ``None`` when it is
    not the id of a test the guide defines."""
    match = _WSTG.match(item.strip())
    test = f"WSTG-{match.group(1).upper()}-{match.group(2)}" if match else None
    return test if test in WSTG_TESTS else None


def _items(raw: Any) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, list):
        return []
    return [str(item).strip() for item in raw if str(item).strip()]


def normalize_standards(asvs: Any, wstg: Any) -> tuple[list[str], list[str], list[str]]:
    """The ASVS requirement ids and WSTG test ids a report names, each written
    as its standard writes it ("v5.0.0-8.2.2", "WSTG-ATHZ-04"), once and at
    most ``MAX_IDS`` of each, and an error for each id the standard does not
    define."""
    errors: list[str] = []
    requirements: list[str] = []
    for i, item in enumerate(_items(asvs)):
        match = _ASVS.match(item)
        requirement = f"v{ASVS_VERSION}-{match.group(1)}" if match else None
        if requirement not in ASVS_REQUIREMENTS:
            errors.append(
                f"asvs[{i}]: {item!r} is not an OWASP ASVS {ASVS_VERSION} requirement id"
                f' - cite it as ASVS {ASVS_VERSION} does, e.g. "v{ASVS_VERSION}-8.2.2",'
                " or omit it"
            )
        elif requirement not in requirements:
            requirements.append(requirement)
    tests: list[str] = []
    for i, item in enumerate(_items(wstg)):
        test = canonical_wstg(item)
        if test is None:
            errors.append(
                f"wstg[{i}]: {item!r} is not a test of the OWASP WSTG {WSTG_VERSION}"
                ' - give its id, e.g. "WSTG-ATHZ-04", or omit it'
            )
        elif test not in tests:
            tests.append(test)
    return requirements[:MAX_IDS], tests[:MAX_IDS], errors


OWASP_API_EDITION = "2023"
OWASP_LLM_EDITION = "2025"

# The OWASP API Security Top 10:2023 risks and the OWASP Top 10 for LLM
# Applications 2025 risks, by id as each list writes it.
OWASP_API_RISKS = {
    "API1:2023": "Broken Object Level Authorization",
    "API2:2023": "Broken Authentication",
    "API3:2023": "Broken Object Property Level Authorization",
    "API4:2023": "Unrestricted Resource Consumption",
    "API5:2023": "Broken Function Level Authorization",
    "API6:2023": "Unrestricted Access to Sensitive Business Flows",
    "API7:2023": "Server Side Request Forgery",
    "API8:2023": "Security Misconfiguration",
    "API9:2023": "Improper Inventory Management",
    "API10:2023": "Unsafe Consumption of APIs",
}
OWASP_LLM_RISKS = {
    "LLM01:2025": "Prompt Injection",
    "LLM02:2025": "Sensitive Information Disclosure",
    "LLM03:2025": "Supply Chain",
    "LLM04:2025": "Data and Model Poisoning",
    "LLM05:2025": "Improper Output Handling",
    "LLM06:2025": "Excessive Agency",
    "LLM07:2025": "System Prompt Leakage",
    "LLM08:2025": "Vector and Embedding Weaknesses",
    "LLM09:2025": "Misinformation",
    "LLM10:2025": "Unbounded Consumption",
}

_API = re.compile(r"^(?:OWASP\s*)?API\s*0*(\d{1,2})(?:\s*:\s*(\d{4}))?(?:\b|$)", re.IGNORECASE)
_LLM = re.compile(r"^(?:OWASP\s*)?LLM\s*0*(\d{1,2})(?:\s*:\s*(\d{4}))?(?:\b|$)", re.IGNORECASE)


def _risk(item: str, pattern: re.Pattern[str], edition: str, write: str) -> str | None:
    match = pattern.match(item)
    if not match or (match.group(2) and match.group(2) != edition):
        return None
    return write.format(int(match.group(1)), edition)


def normalize_top10(owasp_api: Any, owasp_llm: Any) -> tuple[list[str], list[str], list[str]]:
    """The OWASP API Security Top 10:2023 and Top 10 for LLM Applications 2025
    risks a report names, each written as its list writes it ("API1:2023",
    "LLM01:2025"), once and at most ``MAX_IDS`` of each, and an error for each
    id its list does not define (another edition's included)."""
    errors: list[str] = []
    api: list[str] = []
    for i, item in enumerate(_items(owasp_api)):
        risk = _risk(item, _API, OWASP_API_EDITION, "API{}:{}")
        if risk not in OWASP_API_RISKS:
            errors.append(
                f"owasp_api[{i}]: {item!r} is not a risk of the OWASP API Security Top 10:"
                f'{OWASP_API_EDITION} - give its id, e.g. "API1:2023", or omit it'
            )
        elif risk not in api:
            api.append(risk)
    llm: list[str] = []
    for i, item in enumerate(_items(owasp_llm)):
        risk = _risk(item, _LLM, OWASP_LLM_EDITION, "LLM{:02d}:{}")
        if risk not in OWASP_LLM_RISKS:
            errors.append(
                f"owasp_llm[{i}]: {item!r} is not a risk of the OWASP Top 10 for LLM Applications"
                f' {OWASP_LLM_EDITION} - give its id, e.g. "LLM01:2025", or omit it'
            )
        elif risk not in llm:
            llm.append(risk)
    return api[:MAX_IDS], llm[:MAX_IDS], errors
