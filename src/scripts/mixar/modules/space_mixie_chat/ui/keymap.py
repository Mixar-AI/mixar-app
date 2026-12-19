# SPDX-FileCopyrightText: 2025 Mixar Authors
# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""
Mixie Chat Keymap Registration

Registers keyboard shortcuts for the Mixie Chat space.
"""

import bpy

from mixar.config.logging_config import get_logger

logger = get_logger(__name__)

# Global list to track registered keymaps for cleanup
addon_keymaps = []

# Active text fields own hold detection. Only the release fallback is global:
# Option/Alt outside a field keeps native editor bindings.
_VOICE_PTT_KEYMAPS = (
    ('User Interface', 'EMPTY', 'WINDOW'),
    ('Agent Chat', 'AGENT_BUBBLE', 'WINDOW'),
    ('Window', 'EMPTY', 'WINDOW'),
)


def _register_voice_push_to_talk(kc):
    """Release owned holds regardless of modifiers; never claim global Alt presses."""
    from ..constants import VOICE_INPUT_SUPPORTED
    if not VOICE_INPUT_SUPPORTED:
        return
    for name, space_type, region_type in _VOICE_PTT_KEYMAPS:
        km = kc.keymaps.new(name=name, space_type=space_type, region_type=region_type)
        for idname, value in (
            ('mixie_chat.voice_push_to_talk_release', 'RELEASE'),
        ):
            kmi = km.keymap_items.new(
                idname,
                type='LEFT_ALT',
                value=value,
                head=True,
                repeat=False,
                any=True,
            )
            addon_keymaps.append((km, kmi))
    logger.debug("Registered hold-Option/Alt push-to-talk")


def register():
    """Commit the full set, or remove every item before bootstrap retries.

    UI discovery can reach this module before abort_session's RNA properties
    exist. A partial list must never masquerade as successful registration.
    """
    try:
        _register_keymaps()
    except Exception:
        unregister()
        raise


def _register_keymaps():
    """Register keymap for Mixie Chat space."""
    if addon_keymaps:
        return  # Already registered — prevents double-registration on timer retry

    wm = getattr(bpy.context, 'window_manager', None)
    if not wm:
        logger.warning("window_manager not available yet, deferring keymap registration")
        if not bpy.app.timers.is_registered(register):
            bpy.app.timers.register(register, first_interval=0.1)
        return

    kc = wm.keyconfigs.addon

    if kc:
        # Register global shortcut for quick prompt (works in all spaces)
        # Platform-specific: Cmd+Shift+M on macOS, Ctrl+Shift+M on Windows
        import sys
        is_macos = sys.platform == 'darwin'

        km_window = kc.keymaps.new(name='Window', space_type='EMPTY')
        if is_macos:
            # macOS: Cmd+Shift+M
            kmi = km_window.keymap_items.new(
                'mixie_chat.quick_prompt',
                type='M',
                value='PRESS',
                shift=True,
                oskey=True
            )
            logger.debug("Registered global Cmd+Shift+M shortcut for quick prompt (macOS)")
        else:
            # Windows/Linux: Ctrl+Shift+M
            kmi = km_window.keymap_items.new(
                'mixie_chat.quick_prompt',
                type='M',
                value='PRESS',
                shift=True,
                ctrl=True
            )
            logger.debug("Registered global Ctrl+Shift+M shortcut for quick prompt (Windows/Linux)")

        addon_keymaps.append((km_window, kmi))

        # Escape while Sketch is armed finishes it, as Done does. The pill and
        # island are their own OS windows (the pill has only a header region),
        # so the viewport freeze's window modal never sees a key pressed there.
        # A Window-keymap item reaches every window; its poll is "Sketch
        # armed", so Escape passes through to everything else otherwise.
        kmi_sketch_done = km_window.keymap_items.new(
            'mixar.scribble_done',
            type='ESC',
            value='PRESS',
        )
        addon_keymaps.append((km_window, kmi_sketch_done))

        # Register Mixie Chat space-specific shortcuts
        km_mixie = kc.keymaps.new(name='Agent Chat', space_type='AGENT_BUBBLE', region_type='WINDOW')

        # Paste image from clipboard: Cmd+Shift+V (macOS) or Ctrl+Shift+V (Windows/Linux)
        if is_macos:
            kmi_paste = km_mixie.keymap_items.new(
                'mixie_chat.paste_image',
                type='V',
                value='PRESS',
                shift=True,
                oskey=True
            )
            logger.debug("Registered Cmd+Shift+V shortcut for paste image (macOS)")
        else:
            kmi_paste = km_mixie.keymap_items.new(
                'mixie_chat.paste_image',
                type='V',
                value='PRESS',
                shift=True,
                ctrl=True
            )
            logger.debug("Registered Ctrl+Shift+V shortcut for paste image (Windows/Linux)")

        addon_keymaps.append((km_mixie, kmi_paste))

        # Plain Cmd+V (macOS) / Ctrl+V (Windows/Linux): paste clipboard
        # contents — an image becomes an attachment, anything else becomes
        # composer text.
        #
        # Two reasons this binding has to live in the addon keyconfig and has
        # to point at mixie_chat.paste rather than mixie_chat.paste_image:
        #
        # 1. The C-registered copies of this chord (mixie_chat_ops.cc and
        #    space_agent_bubble.cc) sit in the default keyconfig, which the
        #    GUI keyconfig preset reload wipes — the same finding as
        #    select_text/copy above. Addon-keyconfig items survive it.
        # 2. Text paste used to work ONLY through the inline hook in
        #    interface_handlers.cc, which requires the composer to be in
        #    text-edit mode at the moment the key arrives. Any focus change
        #    drops it out of edit mode (WINDEACTIVATE exits text editing, and
        #    nothing re-activates the button), and the keymap chord behind it
        #    was bound to paste_image, which returns CANCELLED when the
        #    clipboard holds no image. So Ctrl/Cmd+V outside edit mode pasted
        #    nothing at all — silently. That is what external dictation tools
        #    (Wispr Flow and friends) hit every time: they put the transcript
        #    on the clipboard and inject the paste chord, by which point the
        #    composer no longer holds edit focus.
        #
        # The extra ctrl+oskey variant is for the same class of tool: they
        # inject the paste chord while their own push-to-talk modifier is
        # still physically held, and Blender matches keymap modifiers
        # exactly, so Cmd+Ctrl+V would otherwise match nothing.
        #
        # No double-paste when the composer DOES hold edit focus:
        # ui_do_but_textedit() handles the chord and returns
        # WM_UI_HANDLER_BREAK, so region keymap handlers never see it.
        paste_modifiers = (
            [{'oskey': True}, {'oskey': True, 'ctrl': True}]
            if is_macos
            else [{'ctrl': True}, {'ctrl': True, 'oskey': True}]
        )
        for modifiers in paste_modifiers:
            kmi_paste_any = km_mixie.keymap_items.new(
                'mixie_chat.paste',
                type='V',
                value='PRESS',
                **modifiers,
            )
            addon_keymaps.append((km_mixie, kmi_paste_any))
        logger.debug("Registered Cmd/Ctrl+V shortcut for clipboard paste")

        # Escape to abort current operation (works when agent is BUSY)
        kmi_abort = km_mixie.keymap_items.new(
            'mixie_chat.abort_session',
            type='ESC',
            value='PRESS',
        )
        addon_keymaps.append((km_mixie, kmi_abort))
        kmi_abort.properties.origin = 'escape_key'
        logger.debug("Registered Escape shortcut for abort")

        # Text selection (click-drag) + copy (Cmd/Ctrl+C) in the message area.
        # The C-side "Agent Chat" keymap registers both (mixie_chat_ops.cc),
        # but the GUI keyconfig preset reload wipes items from all C-registered
        # keymaps in the default config, so those bindings go dead in GUI
        # sessions — the same finding as the agent_scene_strip keymap. The
        # addon-keyconfig items here survive the reload and are merged into the
        # same "Agent Chat" keymap that mixie_chat_main_region_init installs on
        # the floating bubble's transcript. This also prevents message drags
        # from falling through to the global window-drag gesture.
        kmi_select = km_mixie.keymap_items.new(
            'mixie_chat.select_text',
            type='LEFTMOUSE',
            value='PRESS',
        )
        addon_keymaps.append((km_mixie, kmi_select))

        if is_macos:
            kmi_copy = km_mixie.keymap_items.new(
                'mixie_chat.copy',
                type='C',
                value='PRESS',
                oskey=True,
            )
        else:
            kmi_copy = km_mixie.keymap_items.new(
                'mixie_chat.copy',
                type='C',
                value='PRESS',
                ctrl=True,
            )
        addon_keymaps.append((km_mixie, kmi_copy))
        logger.debug("Registered select-text and copy shortcuts for chat")

        _register_voice_push_to_talk(kc)


def unregister():
    """Unregister keymap for Mixie Chat space."""
    if bpy.app.timers.is_registered(register):
        bpy.app.timers.unregister(register)
    for km, kmi in reversed(addon_keymaps):
        km.keymap_items.remove(kmi)
    addon_keymaps.clear()
    logger.debug("Unregistered keymap")


# Export for bootstrap auto-registration
# Note: This file uses register/unregister functions, not classes list
