# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tell the user what a settings import did: one toast, and the panel."""

from __future__ import annotations

import bpy

from mixar.config.logging_config import get_logger
from mixar.modules.common.i18n import n_, rpt_

from ..constants import SETTINGS_IMPORT_TOAST_ID, SETTINGS_IMPORT_TOAST_TTL_MS

logger = get_logger(__name__)

_TITLE = n_("Blender settings import")
_HOLD_POLL_S = 0.5


def _addon_lines(data: dict) -> list[str]:
    lines = [rpt_("Add-ons: {imported} imported, {already} already in Mixar, {enabled} enabled")
             .format(imported=data["imported"], already=data["already_present"],
                     enabled=data["enabled"])]
    if data["problems"]:
        first = data["problems"][0]
        lines.append(rpt_("Add-ons that did not work: {count}").format(count=len(data["problems"])))
        lines.append(f"{first['name']}: {rpt_(first['reason'])}")
    return lines


def _keymap_lines(data: dict) -> list[str]:
    if not data["custom"]:
        return [rpt_("Keymaps: nothing was customized in Blender {version}")
                .format(version=data["version"])]
    lines = [rpt_("Keymaps: {count} changes imported from Blender {version}")
             .format(count=data["applied"] + data["options"], version=data["version"])]
    if data["skipped"]:
        lines.append(rpt_("Shortcuts with no match in Mixar: {count}").format(count=data["skipped"]))
    return lines


def _theme_lines(data: dict) -> list[str]:
    if data["partial"]:
        text = rpt_("Theme: colors that still exist imported from Blender {version}")
    else:
        text = rpt_("Theme: imported from Blender {version}")
    return [text.format(version=data["version"])]


_SECTIONS = (
    ("addons", n_("Add-ons"), _addon_lines),
    ("keymaps", n_("Keymaps"), _keymap_lines),
    ("theme", n_("Theme"), _theme_lines),
)


def summary_lines(result: dict) -> tuple[list[str], bool]:
    """(lines, whether anything went wrong) for a finished import."""
    lines, trouble = [], False
    for name, label, describe in _SECTIONS:
        data = result.get(name)
        if data is None:
            continue
        if "error" in data:
            lines.append(f"{rpt_(label)}: {rpt_(data['error'])}")
            trouble = True
        else:
            lines.extend(describe(data))
            trouble = trouble or bool(data.get("problems"))
    return lines, trouble


def mark_running() -> None:
    state = getattr(bpy.context.window_manager, "mixie_plugin_import", None)
    if state is not None:
        state.running = True
        state.last_summary = ""
    redraw_preferences()


def publish(job) -> None:
    """Show the outcome. A clean import fades; one with a problem stays."""
    lines, trouble = summary_lines(job.result)
    state = getattr(bpy.context.window_manager, "mixie_plugin_import", None)
    if state is not None:
        state.running = False
        state.last_summary = "\n".join(lines)
        status = job.result.get("addons", {}).get("status", {})
        for item in state.plugins:
            item.status = status.get(item.name, item.status)
    redraw_preferences()

    def show():
        if _first_launch_busy():
            return _HOLD_POLL_S
        _push_toast(lines, trouble)
        return None

    if show() is not None:
        bpy.app.timers.register(show, first_interval=_HOLD_POLL_S, persistent=True)


def _first_launch_busy() -> bool:
    """Whether the splash or the tour's video is about to cover the result.

    A first-launch import ends around then, and a clean result fades. Once the
    tour runs, notifications hold a toast by themselves until it is over.
    """
    if getattr(bpy.context.window_manager, "mixar_splash_open", False) is True:
        return True
    from mixar.modules.common.utils.tour import tour_pending

    return tour_pending()


def _push_toast(lines: list[str], trouble: bool) -> None:
    try:
        from mixar.modules.common.notifications import get_notification_store

        get_notification_store().push(
            "warning" if trouble else "success", _TITLE, body="\n".join(lines),
            ttl_ms=0 if trouble else SETTINGS_IMPORT_TOAST_TTL_MS, id=SETTINGS_IMPORT_TOAST_ID,
        )
    except Exception as exc:  # noqa: BLE001 - the panel still shows the result
        logger.debug("settings import notification failed: %s", exc)


def redraw_preferences() -> None:
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == "PREFERENCES":
                area.tag_redraw()
