# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Agent section in Edit > Preferences > System."""

from bpy.types import Panel


class MIXAR_PT_agent_viewport_lock_preferences(Panel):
    """Toggle for the viewport halo and input block during agent runs."""

    bl_label = "Agent Viewport Lock"
    bl_idname = "MIXAR_PT_agent_viewport_lock_preferences"
    bl_space_type = 'PREFERENCES'
    bl_region_type = 'WINDOW'
    bl_context = "system"

    @classmethod
    def poll(cls, context):
        # Registered by the bootstrap module.
        return hasattr(context.window_manager, "mixar_agent_viewport_lock")

    def draw(self, context):
        col = self.layout.column()
        col.prop(context.window_manager, "mixar_agent_viewport_lock")
        sub = col.column()
        sub.active = False
        sub.label(text="Shows a glow and blocks viewport editing while the agent works.")
        sub.label(text="When off, your edits can collide with the agent's.")


classes = (
    MIXAR_PT_agent_viewport_lock_preferences,
)
