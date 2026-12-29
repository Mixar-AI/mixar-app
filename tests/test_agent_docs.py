# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

import re
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]


def test_agents_doc_delegates_to_canonical_claude_doc():
    # AGENTS.md is an internal-only file; it does not ship in the public
    # repo. Skip when absent so the test suite passes in both private
    # (where AGENTS.md exists) and public (where it does not).
    agents = ROOT / "AGENTS.md"
    if not agents.exists():
        pytest.skip("AGENTS.md not present (public build)")

    text = agents.read_text(encoding="utf-8")
    assert "CLAUDE.md" in text
    assert "Codex Sonnet" not in text


def test_agents_doc_is_generated_from_the_two_guides():
    """AGENTS.md is CLAUDE.md followed by the private docs map, byte for byte."""
    agents = ROOT / "AGENTS.md"
    private_map = ROOT / ".claude" / "rules" / "private-docs-map.md"
    if not agents.exists() or not private_map.exists():
        pytest.skip("internal guides not present (public build)")
    expected = (ROOT / "CLAUDE.md").read_bytes() + private_map.read_bytes()
    assert agents.read_bytes() == expected, (
        "regenerate it: cat CLAUDE.md .claude/rules/private-docs-map.md > AGENTS.md"
    )


def test_no_guide_bullet_is_repeated():
    """Branches that each edited one long bullet merged by keeping every side:
    five near-copies of the C++ overlay list, 48 KB loaded into every agent
    session, no copy complete. One bullet title, one bullet."""
    titles = re.findall(
        r"^- \*\*(.+?)\*\*", (ROOT / "CLAUDE.md").read_text(encoding="utf-8"), re.MULTILINE
    )
    repeated = sorted({title for title in titles if titles.count(title) > 1})
    assert not repeated, f"merge these into one bullet each: {repeated}"
