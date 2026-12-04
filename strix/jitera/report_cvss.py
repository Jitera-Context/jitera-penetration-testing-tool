"""The CVSS v4.0 rating of a vulnerability report (Jitera fork).

A finding is rated with a CVSS v4.0 base vector (FIRST, Common Vulnerability
Scoring System v4.0 Specification): its eleven base metrics, written in the
specification's order, e.g.
``CVSS:4.0/AV:N/AC:L/AT:N/PR:N/UI:N/VC:H/VI:H/VA:H/SC:N/SI:N/SA:N``. The score
and its rating are computed from the vector with the ``cvss`` package's CVSS4,
never chosen: FIRST's scale is Low 0.1-3.9, Medium 4.0-6.9, High 7.0-8.9 and
Critical 9.0-10.0, and a 0.0 finding is informational. A report rates the
weakness itself, so threat, environmental and supplemental metrics are refused.
"""

from __future__ import annotations

import re
from typing import Any, NamedTuple

from cvss import CVSS4


CVSS_VERSION = "4.0"

# The base metrics in vector order, with the values each may take.
BASE_METRICS: tuple[tuple[str, str], ...] = (
    ("AV", "NALP"),
    ("AC", "LH"),
    ("AT", "NP"),
    ("PR", "NLH"),
    ("UI", "NPA"),
    ("VC", "HLN"),
    ("VI", "HLN"),
    ("VA", "HLN"),
    ("SC", "HLN"),
    ("SI", "HLN"),
    ("SA", "HLN"),
)

EXAMPLE_VECTOR = "CVSS:4.0/AV:N/AC:L/AT:N/PR:L/UI:N/VC:H/VI:L/VA:N/SC:N/SI:N/SA:N"

_PREFIX = re.compile(r"^CVSS:([^/]*)/?")


class CvssRating(NamedTuple):
    """A finding's rating: its score, severity and the vector they come from."""

    score: float
    severity: str
    vector: str


def _parse(raw: Any, field: str) -> tuple[str | None, list[str]]:
    """The vector written with its base metrics in order, or why it is not one."""
    if not isinstance(raw, str) or not raw.strip():
        return None, [f"{field} must be a CVSS v{CVSS_VERSION} base vector, e.g. {EXAMPLE_VECTOR}"]
    text = re.sub(r"\s+", "", raw).upper()
    prefix = _PREFIX.match(text)
    if prefix:
        if prefix.group(1) != CVSS_VERSION:
            return None, [
                f"{field}: {raw!r} is not a CVSS v{CVSS_VERSION} vector - rate the finding "
                f"with the CVSS v{CVSS_VERSION} base metrics, e.g. {EXAMPLE_VECTOR}"
            ]
        text = text[prefix.end() :]
    values: dict[str, str] = {}
    errors: list[str] = []
    unknown: list[str] = []
    allowed = dict(BASE_METRICS)
    for part in text.split("/"):
        metric, _, value = part.partition(":")
        if metric not in allowed:
            unknown.append(part)
        elif metric in values:
            errors.append(f"{field}: {metric} is given twice")
        elif len(value) != 1 or value not in allowed[metric]:
            errors.append(
                f"{field}: {part!r} - {metric} must be one of {', '.join(allowed[metric])}"
            )
        else:
            values[metric] = value
    if unknown:
        errors.append(
            f"{field}: not CVSS v{CVSS_VERSION} base metrics: "
            f"{', '.join(repr(part) for part in unknown)} - give only the eleven base metrics "
            f"({', '.join(allowed)})"
        )
    missing = [metric for metric in allowed if metric not in values]
    if missing and not errors:
        errors.append(f"{field}: missing {', '.join(missing)} - give all eleven base metrics")
    if errors:
        return None, errors
    body = "/".join(f"{metric}:{values[metric]}" for metric, _ in BASE_METRICS)
    return f"CVSS:{CVSS_VERSION}/{body}", []


def rate(vector: str) -> CvssRating:
    """Score a CVSS v4.0 base vector and name its rating ("info" for 0.0)."""
    try:
        cvss = CVSS4(vector)
        score = float(cvss.base_score)
        rating = str(cvss.severity).lower()
    except Exception as exc:
        msg = f"Failed to calculate CVSS for validated vector: {vector}"
        raise ValueError(msg) from exc
    return CvssRating(score, "info" if rating == "none" else rating, vector)


def read_cvss_vector(raw: Any, field: str = "cvss_vector") -> tuple[CvssRating | None, list[str]]:
    """The rating of the CVSS v4.0 base vector a report gives, or the errors
    that keep it from being one."""
    vector, errors = _parse(raw, field)
    if vector is None:
        return None, errors
    try:
        return rate(vector), []
    except ValueError as exc:
        return None, [str(exc)]
