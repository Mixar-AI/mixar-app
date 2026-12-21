# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The Christmas theme switch the native island reads.

``WindowManager.mixar_christmas_theme`` is read by C++ (see
``space_agent_bubble/agent_ui_christmas.hh``): snow falls over the open island
and the compact status pill wears a Santa hat while it is True. The island's
tick puts the hat on or takes it off; this module only stores the switch.

WindowManager + SKIP_SAVE: a per-user preference, never written into a
``.blend``. Its default comes from the season and the user's stored choice
(``core/seasonal_theme.py``).
"""

import bpy
from bpy.props import BoolProperty

from ...core import seasonal_theme


def _on_changed(self, context):
    seasonal_theme.save_enabled(bool(self.mixar_christmas_theme))
    wm = context.window_manager if context else bpy.context.window_manager
    if wm is None:
        return
    # Snow starts or stops on the next paint; the hat follows the island tick.
    for window in wm.windows:
        screen = window.screen
        if screen is None:
            continue
        for area in screen.areas:
            if area.type == 'AGENT_BUBBLE':
                area.tag_redraw()


def register():
    if bpy.app.background:
        return
    bpy.types.WindowManager.mixar_christmas_theme = BoolProperty(
        name="Christmas Theme",
        description="Let it snow in the Agent island and give its status pill a Santa hat",
        default=seasonal_theme.load_enabled(),
        update=_on_changed,
        options={'SKIP_SAVE'},
    )


def unregister():
    if hasattr(bpy.types.WindowManager, 'mixar_christmas_theme'):
        delattr(bpy.types.WindowManager, 'mixar_christmas_theme')
