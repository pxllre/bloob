"""The docs' logging page (and so the Ask bloob assistant and /ask) lists every log event."""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "docs" / "pages" / "configuration" / "logging.md"


@pytest.mark.skipif(not PAGE.exists(), reason="the docs site lives in the bloob-status repo")
def test_logging_page_lists_every_event():
    if str(ROOT / "adore") not in sys.path:
        sys.path.insert(0, str(ROOT / "adore"))
    from services import logs

    text = PAGE.read_text()
    assert f"{logs.TOTAL_EVENTS} events in {len(logs.CATEGORIES)} categories" in text
    for category in logs.CATEGORIES:
        line = f"- **{category.title}**: {', '.join(label for _, label in category.events)}"
        assert line in text, f"docs/pages/configuration/logging.md is missing or out of date for {category.title}"
