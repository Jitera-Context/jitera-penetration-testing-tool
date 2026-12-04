"""The OWASP WSTG 4.2 tests that assess each vulnerability skill's class (Jitera fork).

Jitera keys a coverage row by the WSTG 4.2 test it ran ("WSTG-INPV-05"), not
by words such as "SQL injection". The report's gap check
(``strix.report.coverage.skill_coverage_gaps``) finds a skill's class in the
ledger by its phrasings, which never match an id, so it also asks this table:
a row keyed by one of a skill's tests records the skill's class as assessed.

Every vulnerability skill, upstream's and Jitera's, maps to at least one test,
or a row keyed by id would leave its class reported as never examined. WSTG
4.2 has no test of its own for a few classes (prompt injection, agent tools,
insecure deserialization, prototype pollution, mass assignment, known-vulnerable
components): those map to the tests nearest them, as noted beside each.
"""

from __future__ import annotations

from typing import Any

from strix.jitera.report_standards import canonical_wstg


_AUTHENTICATION = tuple(f"WSTG-ATHN-{n:02d}" for n in range(1, 11))
# Session tests, Cross Site Request Forgery (SESS-05, the csrf skill's) aside.
_SESSION = tuple(f"WSTG-SESS-{n:02d}" for n in (1, 2, 3, 4, 6, 7, 8, 9))

SKILL_WSTG: dict[str, tuple[str, ...]] = {
    # Nearest tests: injected instructions, and an agent tool that skips the
    # caller's authorization (WSTG 4.2 has no AI feature tests).
    "agentic_system_security": ("WSTG-INPV-11", "WSTG-ATHZ-02", "WSTG-BUSL-07"),
    "argument_injection": ("WSTG-INPV-12",),
    "authentication_jwt": (*_AUTHENTICATION, *_SESSION),
    "broken_function_level_authorization": ("WSTG-ATHZ-02", "WSTG-ATHZ-03"),
    "browser_security": (
        "WSTG-CLNT-06",
        "WSTG-CLNT-07",
        "WSTG-CLNT-09",
        "WSTG-CLNT-11",
        "WSTG-CLNT-12",
        "WSTG-CLNT-13",
    ),
    "business_logic": tuple(f"WSTG-BUSL-{n:02d}" for n in range(1, 8)),
    "csrf": ("WSTG-SESS-05",),
    "header_injection": ("WSTG-INPV-15", "WSTG-INPV-17"),
    "http_request_smuggling": ("WSTG-INPV-15",),
    "idor": ("WSTG-ATHZ-04",),
    "information_disclosure": (
        "WSTG-INFO-03",
        "WSTG-INFO-05",
        "WSTG-CONF-03",
        "WSTG-CONF-04",
        "WSTG-ERRH-01",
        "WSTG-ERRH-02",
    ),
    # Nearest test: code injection, where deserialization leads.
    "insecure_deserialization": ("WSTG-INPV-11",),
    "insecure_file_uploads": ("WSTG-BUSL-08", "WSTG-BUSL-09"),
    # Nearest test: code injection, the instructions being the code.
    "llm_prompt_injection": ("WSTG-INPV-11",),
    # Nearest tests: forged request fields, and the role field that raises privilege.
    "mass_assignment": ("WSTG-BUSL-02", "WSTG-ATHZ-03"),
    # WSTG 4.2 tests NoSQL injection under SQL injection.
    "nosql_injection": ("WSTG-INPV-05",),
    "open_redirect": ("WSTG-CLNT-04",),
    "path_traversal_lfi_rfi": ("WSTG-ATHZ-01", "WSTG-INPV-11"),
    # Nearest tests: script execution in the page, and code injection on the server.
    "prototype_pollution": ("WSTG-CLNT-02", "WSTG-INPV-11"),
    "query_language_injection": ("WSTG-INPV-05", "WSTG-INPV-06", "WSTG-INPV-09"),
    "race_conditions": ("WSTG-BUSL-04", "WSTG-BUSL-05"),
    "rce": ("WSTG-INPV-11", "WSTG-INPV-12"),
    "semantic_confusion": ("WSTG-INPV-04",),
    "sql_injection": ("WSTG-INPV-05",),
    "ssrf": ("WSTG-INPV-19",),
    "ssti": ("WSTG-INPV-18",),
    "subdomain_takeover": ("WSTG-CONF-10",),
    "weak_password_detection": ("WSTG-ATHN-02", "WSTG-ATHN-03", "WSTG-ATHN-07"),
    "xss": ("WSTG-INPV-01", "WSTG-INPV-02", "WSTG-CLNT-01"),
    "xxe": ("WSTG-INPV-07",),
    # Jitera's skills (strix/jitera/skills/vulnerabilities).
    "deserialization_surface": ("WSTG-INPV-11",),
    "payload_confirmation": (
        "WSTG-INPV-01",
        "WSTG-INPV-02",
        "WSTG-INPV-05",
        "WSTG-INPV-07",
        "WSTG-INPV-11",
        "WSTG-INPV-12",
        "WSTG-INPV-18",
        "WSTG-CLNT-01",
    ),
    "static_exposure_recon": ("WSTG-INFO-05", "WSTG-CONF-05"),
    # Nearest tests: frameworks known to be vulnerable, and fingerprinting their versions.
    "vulnerable_components_blackbox": ("WSTG-CONF-01", "WSTG-INFO-08", "WSTG-INFO-09"),
}


def skill_wstg_tests(skill: str) -> tuple[str, ...]:
    """The WSTG 4.2 tests that assess ``skill``'s class; empty for a skill not in the table."""
    return SKILL_WSTG.get(skill, ())


def entry_tests_skill(entry: dict[str, Any], skill: str) -> bool:
    """Whether a coverage row is keyed by one of the tests of ``skill``'s class."""
    test = canonical_wstg(str(entry.get("risk_area") or ""))
    return test is not None and test in skill_wstg_tests(skill)
