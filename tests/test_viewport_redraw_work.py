# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
"""Work counts for viewport updates. No timing thresholds or live Blender."""

import ast
from pathlib import Path
import threading
from types import SimpleNamespace as NS
from unittest.mock import MagicMock

from mixar.modules.common.notifications import store, toast_timer
from mixar.modules.common.utils import ui_lists

ROOT = Path(__file__).parents[1]
MIXAR = ROOT / "src/scripts/mixar"
BLENDER = ROOT / "src/source/blender"


def function(path, name, **scope):
    tree = ast.parse((MIXAR / path).read_text())
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name)
    exec(compile(ast.Module([node], type_ignores=[]), path, "exec"), scope)
    return scope[name]


def test_static_toast_does_not_draw_even_after_many_expiry_checks(monkeypatch):
    wm = {}
    item = NS(id="message", created_at=1, is_sticky=True)
    fake = NS(expire_old=lambda: 1, get_visible=lambda: [item])
    monkeypatch.setattr(store, "get_notification_store", lambda: fake)
    monkeypatch.setattr(toast_timer, "_last_visible", ())
    monkeypatch.setattr(toast_timer, "bpy", NS(context=NS(window_manager=wm)))
    toast_timer._toast_tick()
    assert wm.pop("mixar_view3d_overlay_dirty") == 1
    for _ in range(100):
        toast_timer._toast_tick()
    assert wm == {}
    item.created_at += 1
    toast_timer._toast_tick()
    assert wm.pop("mixar_view3d_overlay_dirty") == 1
    item.is_sticky = False
    item.remaining_ms = 50
    for _ in range(3):
        toast_timer._toast_tick()
        assert wm.pop("mixar_view3d_overlay_dirty") == 1


def test_worker_never_registers_a_blender_timer(monkeypatch):
    api = MagicMock()
    monkeypatch.setattr(toast_timer, "bpy", api)
    monkeypatch.setattr(toast_timer, "_wake", threading.Event())
    producer = threading.Thread(target=toast_timer.ensure_toast_timer_running)
    producer.start()
    producer.join()
    assert toast_timer._wake.is_set()
    assert not api.mock_calls


def test_idle_stream_tick_has_no_redraws():
    host = NS(type="VIEW_3D", tag_redraw=MagicMock())
    island = NS(type="AGENT_BUBBLE", tag_redraw=MagicMock())
    wm = NS(windows=[NS(screen=NS(areas=[host, island]))])
    scene = NS(mixie_chat_state="IDLE")
    loader = NS(_ui_loading_complete=False)
    tick = function("bootstrap/agent_bubble_module.py", "_streaming_redraw_tick",
                    sys=NS(modules={"bootstrap": loader}),
                    bpy=NS(context=NS(scene=scene, window_manager=wm)), _last_stream_state=None,
                    _STREAMING_TICK_BUSY=.1, _STREAMING_TICK_IDLE=.25,
                    _STREAMING_STATES={"BUSY"}, drain_toast_wakeup=lambda: None)
    for _ in range(100):
        tick()
    island.tag_redraw.assert_called_once()
    scene.mixie_chat_state = "BUSY"
    tick()
    tick()
    scene.mixie_chat_state = "IDLE"
    tick()
    tick()
    assert island.tag_redraw.call_count == 4
    loader._ui_loading_complete = True
    for _ in range(100):
        tick()
    assert island.tag_redraw.call_count == 5
    host.tag_redraw.assert_not_called()


class Counted(list):
    visits = 0

    def __iter__(self):
        for item in super().__iter__():
            self.visits += 1
            yield item


def test_index_reused_and_invalidated_on_edits_tabs_and_load(monkeypatch):
    from collections import Counter

    class Mesh(dict):
        type = "MESH"
        name = "body_high"
        data = NS(polygons=[1, 2], uv_layers=[])

    rows = Counted(Mesh(mixar_chain_id="body") for _ in range(29339))
    images = Counted(NS(name=str(i), m_bake_info=NS(is_baked=(i == 42),
                     is_baked_channel=False, bake_type="AO")) for i in range(823))
    context = NS(window_manager={}, scene=NS(session_uid=1), selected_objects=rows,
                 area=NS(as_pointer=lambda: 4), view_layer=NS(as_pointer=lambda: 1), mode="OBJECT")
    api = NS(context=context, data=NS(objects=rows, images=images),
             app=NS(background=False, translations=NS(locale='en_US')))
    monkeypatch.setattr(ui_lists, "bpy", api)
    monkeypatch.setattr(ui_lists, "_cache", {})
    counts = function("modules/moodboard/ui/scene_gen_exp_drawers.py", "_chain_counts",
                      bpy=api, cached_rows=ui_lists.cached_rows, Counter=Counter)
    baked = function("modules/paint/ui/panels/baking_panel.py", "_get_baked_mesh_map_images",
                     bpy=api)
    for _ in range(100):
        assert counts()[0]["body"] == len(rows)
        assert baked() == [("42", "AO")]
        assert ui_lists.mesh_selection(context).faces == 2 * len(rows)
    assert rows.visits == 2 * len(rows)
    assert images.visits == len(images)
    context.scene.session_uid = 2
    context.selected_objects = []
    assert ui_lists.mesh_selection(context).count == 0
    rows[0].name = "body_low"
    images[42].m_bake_info.is_baked_channel = True
    context.window_manager[ui_lists._VALID] = 0
    assert counts()[1]["body"] == 1
    assert baked() == []
    context.window_manager = {}
    rows.clear()
    assert not counts()[0]
    native = (BLENDER / "windowmanager/intern/wm_event_system.cc").read_text()
    assert ui_lists._VALID in native and "IDP_int_set(valid, 0)" in native


def test_overlay_never_tags_the_engine_region():
    view = BLENDER / "editors/space_view3d"
    for file in ("view3d_toast_click.cc", "view3d_director_cinema_camera_scroll.cc"):
        cc = (view / file).read_text()
        assert "WM_paint_cursor_tag_redraw(" in cc
        assert "ED_region_tag_redraw(" not in cc
    assert "REGION_DRAW_BACKDROP" in (view / "view3d_director_overlay.cc").read_text()
    assert "'WINDOW', 'BACKDROP'" in (MIXAR / "modules/common/notifications/toast_renderer.py").read_text()
    wm = (BLENDER / "windowmanager/intern/wm_event_system.cc").read_text()
    assert 'IDP_int_set(overlay, 0)' in wm and 'WM_paint_cursor_tag_redraw(&win, nullptr)' in wm


def test_pill_only_reads_recent_turn_and_clean_graph_skip_is_local():
    state = (BLENDER / "editors/space_agent_bubble/agent_ui_state.cc").read_text()
    assert "if (pill && r_state->has_transcript)" in state
    assert "i = count - 1; i >= 0; --i" in state
    assert "break;" in state.split("sizeof(r_state->last_prompt));")[1].split("}")[0]
    assert "read_session_title" not in state
    events = (BLENDER / "windowmanager/intern/wm_event_system.cc").read_text()
    guard = events.split("if (previous_graph == depsgraph")[1].split("continue;")[0]
    assert "Mixar_window_has_agent_bubble(&win)" in guard
    assert "DEG_is_fully_evaluated(depsgraph)" in guard
    assert "!DEG_id_type_any_updated(depsgraph)" in guard


def test_sketch_coalesces_without_losing_concurrent_toasts():
    class WM(dict):
        writes = 0

        def __setitem__(self, key, value):
            self.writes += 1
            super().__setitem__(key, value)

    wm = WM()
    redraw = function("modules/scribble_mark/core/overlay.py", "tag_redraw",
                      bpy=NS(context=NS(window_manager=wm)), _target_screen_uid=37)
    for _ in range(100):
        redraw()
    assert wm.writes == 1 and wm["mixar_view3d_overlay_dirty"] == 37
    wm["mixar_view3d_overlay_dirty"] = 1
    redraw()
    assert wm["mixar_view3d_overlay_dirty"] == 1


def test_idle_picker_completion_and_failed_switch(monkeypatch):
    from mixar.modules.byok.core import picker_mirror, byok_client, model_suggestions

    host = NS(type="VIEW_3D", tag_redraw=MagicMock())
    island = NS(type="AGENT_BUBBLE", tag_redraw=MagicMock())
    pill = NS(type="AGENT_BUBBLE", tag_redraw=MagicMock())
    wm = NS(windows=[NS(screen=None), NS(screen=NS(areas=[host, island])),
                     NS(screen=NS(areas=[pill]))], mixar_agent_rows="")
    picker = picker_mirror.picker
    monkeypatch.setattr(model_suggestions, "get_platform_models", lambda: [])
    monkeypatch.setattr(picker, "picker_state", lambda *args, **kwargs: kwargs["busy"])
    monkeypatch.setattr(picker, "build_tabs", lambda state: [])
    monkeypatch.setattr(picker, "build_rows", lambda state, rows: [])
    monkeypatch.setattr(picker, "chip", lambda busy: dict(
        name="Model", source="HOSTED", label="Model", state="BUSY" if busy else "OK"))
    for busy in [False, True, False]:
        monkeypatch.setattr(byok_client, "mutation_in_flight", lambda: busy)
        for _ in range(10):
            picker_mirror.apply_to_wm(wm)
        assert wm.mixar_agent_source_state == ("BUSY" if busy else "OK")
    assert island.tag_redraw.call_count == pill.tag_redraw.call_count == 3
    host.tag_redraw.assert_not_called()


def test_deferred_previews_tag_on_arrival(monkeypatch):
    import sys

    island = NS(type="AGENT_BUBBLE", tag_redraw=MagicMock())
    wm = NS(windows=[NS(screen=NS(areas=[island]))])
    monkeypatch.setitem(sys.modules, "bpy.utils", NS(previews=MagicMock()))
    icons = function("modules/agent_bubble/core/pill_icons.py", "register",
                     bpy=NS(context=NS(window_manager=wm)), _pcoll=None,
                     _PILL_PALETTE={"green": (0, 1, 0)}, _make_circle_pixels=lambda rgb: [])
    icons()
    icons()
    island.tag_redraw.assert_called_once()
    redraw = MagicMock()
    previews = function("modules/common/job_queue/ui/queue_status_icons.py",
                        "_deferred_register_tick", _build_previews=lambda: None,
                        _pcoll=object(), _redraw_queue_areas=redraw)
    assert previews() is None
    redraw.assert_called_once()
