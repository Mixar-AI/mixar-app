# SPDX-FileCopyrightText: 2025 Mixar Authors
# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""
Platform Detection Utilities

Common helper functions for detecting the operating system and
providing platform-specific values, such as keyboard shortcut modifiers.
"""

import sys


def is_macos() -> bool:
    """Check if the current platform is macOS.

    Returns:
        bool: True if running on macOS, False otherwise.
    """
    return sys.platform == "darwin"


def is_windows() -> bool:
    """Check if the current platform is Windows.

    Returns:
        bool: True if running on Windows, False otherwise.
    """
    return sys.platform.startswith("win")


def is_linux() -> bool:
    """Check if the current platform is Linux.

    Returns:
        bool: True if running on Linux, False otherwise.
    """
    return sys.platform.startswith("linux")


def get_command_modifier() -> str:
    """Get the platform-specific command modifier key name.

    Returns:
        str: "Cmd" on macOS, "Ctrl" on Windows/Linux.
    """
    return "Cmd" if is_macos() else "Ctrl"


def get_keymap_modifier() -> dict:
    """Get the keymap modifier dict for platform-specific command shortcuts.

    On macOS, uses 'oskey' (Cmd key).
    On Windows/Linux, uses 'ctrl' (Ctrl key).

    Returns:
        dict: A dict with either {'oskey': True} or {'ctrl': True}.
    """
    if is_macos():
        return {'oskey': True, 'ctrl': False}
    else:
        return {'ctrl': True, 'oskey': False}


def format_shortcut(key: str, use_command: bool = True, shift: bool = False, alt: bool = False) -> str:
    """Format a keyboard shortcut string for display in UI.

    Args:
        key: The key (e.g., "P", "C", "V").
        use_command: Whether to include the command modifier (Cmd/Ctrl).
        shift: Whether to include Shift modifier.
        alt: Whether to include Alt/Option modifier.

    Returns:
        str: Formatted shortcut string (e.g., "Ctrl+Shift+P" or "Cmd+P").
    """
    parts = []
    if use_command:
        parts.append(get_command_modifier())
    if shift:
        parts.append("Shift")
    if alt:
        parts.append("Alt" if not is_macos() else "Option")
    parts.append(key)
    return "+".join(parts)


def tag_islands(wm) -> None:
    """Main thread. Area.tag_redraw covers every region, including the pill."""
    for window in getattr(wm, 'windows', ()):
        screen = window.screen
        if screen is None:
            continue
        for area in screen.areas:
            if area.type == 'AGENT_BUBBLE':
                area.tag_redraw()


def trigger_ui_redraw() -> None:
    """Trigger a redraw of all Blender windows and areas.

    Safe to schedule from background threads via bpy.app.timers.register().
    Returns None so the timer does not repeat.
    """
    try:
        import bpy
        for window in bpy.context.window_manager.windows:
            if window.screen is not None:
                for area in window.screen.areas:
                    area.tag_redraw()
    except Exception:
        pass
    return None


def refresh_popup_dialogs() -> int:
    """Rebuild every open operator dialog so its ``draw()`` re-reads state.

    Pop-up regions live outside every area, so ``area.tag_redraw()`` never
    reaches them: a dialog whose draw reads async state stays stale until the
    pointer moves over it. Native ``Window.mixar_refresh_popups`` tags only
    operator dialogs (never menus or popovers). Main thread only. Returns the
    number of dialogs tagged; 0 on a binary without the native call.
    """
    count = 0
    try:
        import bpy
        for window in bpy.context.window_manager.windows:
            refresh = getattr(window, "mixar_refresh_popups", None)
            if refresh is not None:
                count += refresh()
    except Exception:
        pass
    return count
