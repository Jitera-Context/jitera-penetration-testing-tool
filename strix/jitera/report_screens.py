"""The screens a vulnerability report names (Jitera fork).

A screen is a page of the target as a person opens it in a browser, such as
the members page whose role control is only hidden, the page where a stored
script runs, or every page that lacks a header. The report's ``endpoint``
names the API a finding reaches; ``screens`` name the pages it shows on or is
reached from. Each screen is an object in the shape of the report's own
``code_locations``: ``url`` (the page's address, or its path), ``title``
(the page's name as it shows) and ``label`` (what the page has to do with
the finding). A screen needs a ``url`` or a ``title``; "All screens" with no
``url`` names every page.
"""

from __future__ import annotations

import re
from typing import Any


SCREEN_FIELDS = ("url", "title", "label")

# The most screens one report keeps, and the longest text a field keeps.
MAX_SCREENS = 20
_FIELD_LIMITS = {"url": 2048, "title": 200, "label": 200}

_PAGE_ADDRESS = re.compile(r"^(https?://\S+|/\S*)$", re.IGNORECASE)


def normalize_screens(raw: Any) -> list[dict[str, str]] | None:
    """Keep each screen's known fields as trimmed text, drop a screen with
    neither a ``url`` nor a ``title``, and keep at most ``MAX_SCREENS``.
    ``None`` when no screen is left."""
    if not isinstance(raw, list):
        return None
    screens: list[dict[str, str]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        screen: dict[str, str] = {}
        for field in SCREEN_FIELDS:
            value = item.get(field)
            if value is None:
                continue
            text = str(value).strip()[: _FIELD_LIMITS[field]]
            if text:
                screen[field] = text
        if screen.get("url") or screen.get("title"):
            screens.append(screen)
    return screens[:MAX_SCREENS] or None


def validate_screens(screens: list[dict[str, str]]) -> list[str]:
    """Errors for screens whose ``url`` is not a page's address or path."""
    errors: list[str] = []
    for i, screen in enumerate(screens):
        url = screen.get("url")
        if url is not None and not _PAGE_ADDRESS.match(url):
            errors.append(
                f"screens[{i}]: url must be the page's address (https://...) or its path (/...),"
                f" got {url!r}"
            )
    return errors
