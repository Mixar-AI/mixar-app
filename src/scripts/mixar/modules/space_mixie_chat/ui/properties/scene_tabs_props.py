# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Scene tabs: the tab list the C++ scene tab rail paints.

WindowManager properties shared with ``editors/space_view3d/view3d_scenes_rail*``:

  - ``mixar_scene_tabs``: one row per user scene (never a worker lane), refreshed
    here from the scenes' chat state and the agent cards mirror. C reads it on
    every draw and never writes it.
  - ``mixar_scene_tabs_attention``: True while any background tab needs the user
    (a parked question, or a run that finished since the tab was last shown);
    that tab carries a dot on the rail.

All properties are SKIP_SAVE: a projection of live state is never scene data.
"""

import time

import bpy
from bpy.props import BoolProperty, CollectionProperty, EnumProperty, IntProperty, StringProperty
from bpy.types import PropertyGroup

from mixar.config.logging_config import get_logger

logger = get_logger(__name__)

_TABS_INTERVAL = 0.5

STATUS_ITEMS = (
    ('IDLE', "Idle", "", 0),
    ('WORKING', "Working", "", 1),
    ('WAITING', "Waiting for you", "", 2),
    ('DONE', "Done", "", 3),
)

#: session id -> True once its run finished while another tab was on screen;
#: cleared when the tab is shown.
_finished_unseen: dict = {}
_last_status: dict = {}
# Expiry of the attention dot for tabs an agent just created, keyed by scene identity.
_created_attention_until: dict[int, float] = {}
#: Signature of the last list written, so a redraw is only asked for on change.
_last_signature: tuple = ()


def _tag_rail_viewports() -> None:
    """Repaint the rail: its region listens for scene/window notifiers, but a
    timer-driven list change sends none."""
    wm = getattr(bpy.context, 'window_manager', None)
    for window in (getattr(wm, 'windows', None) or ()):
        screen = window.screen
        if screen is None:
            continue
        for area in screen.areas:
            if area.type == 'VIEW_3D':
                area.tag_redraw()


class MixarSceneTab(PropertyGroup):
    scene_uid: StringProperty(options={'SKIP_SAVE'})
    scene_name: StringProperty(name="Scene", default="", options={'SKIP_SAVE'})
    session_id: StringProperty(name="Session", default="", options={'SKIP_SAVE'})
    status: EnumProperty(name="Status", items=STATUS_ITEMS, default='IDLE', options={'SKIP_SAVE'})
    workers_done: IntProperty(name="Workers done", default=0, min=0, options={'SKIP_SAVE'})
    workers_total: IntProperty(name="Workers", default=0, min=0, options={'SKIP_SAVE'})
    is_active: BoolProperty(name="Active", default=False, options={'SKIP_SAVE'})
    attention: BoolProperty(name="Needs attention", default=False, options={'SKIP_SAVE'})


# --- the tab list -----------------------------------------------------------

def _status_of(scene) -> str:
    from ...constants import SessionState
    from ...core.session import get_session_manager
    session = get_session_manager()
    state = session.get_state(scene)
    if state in (SessionState.AWAITING_INPUT, SessionState.MODIFYING):
        return 'WAITING'
    if state == SessionState.BUSY or session.run_open(scene):
        return 'WORKING'
    return 'IDLE'


def _workers(session_id: str):
    try:
        from mixar.modules.agent_panel.core.cards import _sessions
        records = _sessions.get(session_id) or []
        done = sum(1 for r in records if r.get("status") in ('DONE', 'FAILED'))
        return done, len(records)
    except Exception:  # noqa: BLE001
        return 0, 0


def _shown_scene():
    window = getattr(bpy.context, "window", None)
    scene = getattr(window, "scene", None) if window is not None else None
    return scene if scene is not None else getattr(bpy.context, "scene", None)


def reveal_created_scenes(origin, scenes):
    """Tabs an agent just created in ``origin``'s chat carry the attention dot
    for a few seconds; the viewport stays on the scene the user was viewing."""
    del origin  # every window's rail lists every tab
    until = time.monotonic() + 4.0
    _created_attention_until.update((s.session_uid, until) for s in scenes)
    refresh_scene_tabs()


def refresh_scene_tabs() -> int:
    """Rebuild ``wm.mixar_scene_tabs`` from the live scenes. Main thread."""
    wm = getattr(bpy.context, 'window_manager', None)
    if wm is None or not hasattr(wm, "mixar_scene_tabs"):
        return 0
    shown = _shown_scene()
    tabs = wm.mixar_scene_tabs
    records = []
    attention_any = False
    if _created_attention_until:
        now = time.monotonic()
        for uid, until in tuple(_created_attention_until.items()):
            if until <= now:
                del _created_attention_until[uid]
    from ..operators.scene_tab_ops import ordered_tabs
    for scene in ordered_tabs():
        sid = getattr(scene, "mixie_session_id", "") or ""
        status = _status_of(scene)
        is_active = scene is shown
        # A run that finished while this tab was in the background needs a look.
        if sid:
            previous = _last_status.get(sid)
            if previous == 'WORKING' and status != 'WORKING' and not is_active:
                _finished_unseen[sid] = True
            _last_status[sid] = status
            if is_active:
                _finished_unseen.pop(sid, None)
        attention = (not is_active) and (status == 'WAITING' or bool(_finished_unseen.get(sid))
                                         or scene.session_uid in _created_attention_until)
        attention_any = attention_any or attention
        done, total = _workers(sid)
        records.append((str(scene.session_uid), scene.name, sid,
                        status if status != 'IDLE' or not _finished_unseen.get(sid) else 'DONE',
                        done, total, is_active, attention))
    if wm.mixar_scene_tabs_attention != attention_any:
        wm.mixar_scene_tabs_attention = attention_any
    global _last_signature
    signature = tuple(records)
    if signature != _last_signature or len(tabs) != len(records):
        fields = ('scene_uid', 'scene_name', 'session_id', 'status',
                  'workers_done', 'workers_total', 'is_active', 'attention')
        tabs.clear()
        for values in records:
            tab = tabs.add()
            for field, value in zip(fields, values):
                setattr(tab, field, value)
        _last_signature = signature
        _tag_rail_viewports()
    return len(tabs)


def _tabs_tick():
    try:
        refresh_scene_tabs()
    except Exception as error:  # noqa: BLE001
        logger.debug("scene tabs refresh skipped: %s", error)
    return _TABS_INTERVAL


# --- registration -----------------------------------------------------------

classes = (MixarSceneTab,)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)
    WM = bpy.types.WindowManager
    WM.mixar_scene_tabs = CollectionProperty(type=MixarSceneTab, options={'SKIP_SAVE'})
    WM.mixar_scene_tabs_attention = BoolProperty(
        name="Scene tabs need attention", default=False, options={'SKIP_SAVE'})
    if not bpy.app.timers.is_registered(_tabs_tick):
        bpy.app.timers.register(_tabs_tick, first_interval=_TABS_INTERVAL, persistent=True)


def unregister():
    _created_attention_until.clear()
    for fn in (_tabs_tick,):
        try:
            if bpy.app.timers.is_registered(fn):
                bpy.app.timers.unregister(fn)
        except Exception:  # noqa: BLE001
            pass
    WM = bpy.types.WindowManager
    for name in ("mixar_scene_tabs", "mixar_scene_tabs_attention"):
        if hasattr(WM, name):
            try:
                delattr(WM, name)
            except Exception:  # noqa: BLE001
                pass
    for cls in reversed(classes):
        try:
            bpy.utils.unregister_class(cls)
        except Exception:  # noqa: BLE001
            pass
