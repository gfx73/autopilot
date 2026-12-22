"""Autopilot framework: generic local/cloud agentic-development tooling.

Stdlib only. The framework ships generic agent/prompt/workflow/script templates
and a small sync/check/update CLI; project-specific rules live in each project's
overlay (`autopilot.config.json`, `AGENTS.md`, docs) and in the vendored copy of
this framework under `autopilot/`.
"""

from __future__ import annotations

import re

__version__ = "0.1.0"


def slugify(text: str) -> str:
    """Return a lowercase, hyphen-separated slug for *text*.

    Accented and other non-ASCII word characters are kept as-is; runs of
    whitespace and punctuation collapse into single hyphens and leading or
    trailing hyphens are stripped.
    """
    cleaned = re.sub(r"[^\w\s-]", "", text.lower(), flags=re.UNICODE)
    cleaned = re.sub(r"[\s_-]+", "-", cleaned).strip("-")
    return cleaned


def word_count(text: str) -> int:
    """Return the number of whitespace-separated words in *text*."""
    return len(text.split())
