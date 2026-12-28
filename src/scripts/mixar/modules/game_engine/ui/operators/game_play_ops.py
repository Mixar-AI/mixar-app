# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Play Game in Browser, from the Export menu and from the toast of a new game.

The agent is the editor; these only build the scene's game when it is out of
date and open the local preview (``core.play_ready``)."""

from __future__ import annotations

import bpy


class MIXAR_OT_game_play(bpy.types.Operator):
    """Build this scene's game if it changed and play it in the web browser"""

    bl_idname = "mixar.game_play"
    bl_label = "Play Game in Browser"
    bl_description = "Build this scene's game if it changed and play it in the web browser"
    bl_options = {"REGISTER"}

    @classmethod
    def poll(cls, context) -> bool:
        return getattr(context, "scene", None) is not None

    def execute(self, context):
        from mixar.modules.game_engine.core import play_ready

        answer = play_ready.play(context.scene, context.window)
        if answer["message"]:
            self.report({"INFO" if answer["played"] else "WARNING"}, answer["message"])
        return {"FINISHED"} if answer["played"] else {"CANCELLED"}


class MIXAR_OT_game_play_ready(bpy.types.Operator):
    """Play the game that was just made in the web browser"""

    # The toast's button. An operator there gets no arguments and the first
    # window's scene, so ``play_ready`` remembers whose game it offered.
    bl_idname = "mixar.game_play_ready"
    bl_label = "Play Game"
    bl_description = "Play the game that was just made in the web browser"
    bl_options = {"INTERNAL"}

    def execute(self, _context):
        from mixar.modules.game_engine.core import play_ready

        return {"FINISHED"} if play_ready.press_toast() else {"CANCELLED"}


classes = (MIXAR_OT_game_play, MIXAR_OT_game_play_ready)
