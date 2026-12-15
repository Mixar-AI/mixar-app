# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Seasonal promotion telemetry (the Build-mas present).

The funnel from "present shown" to "unwrapped" to "built today's prompt".
Two allowlisted enums and nothing else: never an amount, a prompt, a gifter
name or a server message.
"""

from .capture import capture
from .constants import EVENT_BUILDMAS_PRESENT

PRESENT_STAGES = frozenset({
    "shown", "unwrapped", "claim_failed", "dismissed", "build_prompt", "start_building",
})
PRESENT_KINDS = frozenset({"subscriber", "friend"})


def capture_buildmas_present(stage: str, kind: str, *, context=None) -> None:
    """One step of the present: ``stage`` and the offer ``kind``."""
    if stage not in PRESENT_STAGES:
        return
    capture(
        EVENT_BUILDMAS_PRESENT,
        {"stage": stage, "kind": kind if kind in PRESENT_KINDS else "other"},
        context=context,
    )
