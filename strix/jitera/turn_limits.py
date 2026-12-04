"""Soft turn limits for mapping and recon sub-agents (Jitera fork).

Upstream's ``run_strix_scan`` takes ``subagent_turn_limits``: a skill name to
a soft turn limit for every sub-agent spawned with that skill (the largest of
its skills' limits applies). The agent is warned 10 turns before the limit and
reminded every 5 turns past it, but never stopped. Upstream's CLI passes none.

``STRIX_SUBAGENT_TURN_LIMITS`` (``JITERA_PENTEST_SUBAGENT_TURN_LIMITS``) sets
them as ``skill=turns`` pairs separated by commas; an empty value sets none.
Jitera's default (``ENV_DEFAULTS`` in ``strix/jitera/bootstrap.py``) limits the
skills mapping and recon agents are spawned with: in staging test 472f8f54 one
code-mapping agent made 330 of the scan's 422 model calls and no attack agent
ever started.
"""

from __future__ import annotations

import logging
import os
import re
from typing import TYPE_CHECKING


if TYPE_CHECKING:
    from collections.abc import Mapping


logger = logging.getLogger(__name__)

TURN_LIMITS_VAR = "STRIX_SUBAGENT_TURN_LIMITS"

# Recon tools and playbooks get 60 turns; the source-review playbook a
# code-mapping agent carries gets 100.
DEFAULT_TURN_LIMITS = (
    "asset_discovery=60,infrastructure_lifecycle=60,subfinder=60,naabu=60,nmap=60,"
    "katana=60,source_aware_sast=100"
)

_PAIR = re.compile(r"^(?P<skill>[A-Za-z0-9_./-]+)\s*=\s*(?P<turns>\d{1,6})$")


def parse_turn_limits(value: str) -> dict[str, int]:
    """``skill=turns`` pairs as a mapping; a malformed pair or a zero limit is
    skipped with a warning."""
    limits: dict[str, int] = {}
    for raw in value.split(","):
        pair = raw.strip()
        if not pair:
            continue
        match = _PAIR.match(pair)
        if match is None or int(match.group("turns")) == 0:
            logger.warning("%s: ignoring %r (want skill=turns)", TURN_LIMITS_VAR, pair)
            continue
        limits[match.group("skill")] = int(match.group("turns"))
    return limits


def subagent_turn_limits(env: Mapping[str, str] | None = None) -> dict[str, int]:
    """The sub-agent turn limits this run's environment sets."""
    return parse_turn_limits((os.environ if env is None else env).get(TURN_LIMITS_VAR, ""))
