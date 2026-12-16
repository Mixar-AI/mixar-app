# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""WindowManager mirror of the open present, for the QA harness.

WindowManager, never Scene: one account's session state that must not travel
inside a saved file. ``mixar_buildmas_targets`` is a JSON list of
``{"name", "rect"}`` in window pixels (``box``, ``close``, ``build``,
``start``, ``retry``, ``later``), exactly what the screen hit-tests.
"""

from __future__ import annotations

import bpy
from bpy.props import IntProperty, StringProperty

from ...constants import PHASE_CLOSED

_PROP_NAMES = (
    "mixar_buildmas_phase",
    "mixar_buildmas_clicks",
    "mixar_buildmas_amount",
    "mixar_buildmas_targets",
    "mixar_buildmas_renderer",
)


def register() -> None:
    wm = bpy.types.WindowManager
    wm.mixar_buildmas_phase = StringProperty(default=PHASE_CLOSED, options={'SKIP_SAVE'})
    wm.mixar_buildmas_clicks = IntProperty(default=0, options={'SKIP_SAVE'})
    #: The granted amount's label once claimed (server text), else "".
    wm.mixar_buildmas_amount = StringProperty(default="", options={'SKIP_SAVE'})
    wm.mixar_buildmas_targets = StringProperty(default="[]", options={'SKIP_SAVE'})
    #: What draws the present: "frames" (the render), "drawn" (fallback box),
    #: "loading" (first frame still decoding) or "" when closed.
    wm.mixar_buildmas_renderer = StringProperty(default="", options={'SKIP_SAVE'})


def unregister() -> None:
    for name in _PROP_NAMES:
        try:
            delattr(bpy.types.WindowManager, name)
        except Exception:  # noqa: BLE001 — never registered / already gone
            pass
