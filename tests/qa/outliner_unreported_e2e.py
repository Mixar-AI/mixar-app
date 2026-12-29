#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
"""Disposable, unsaved QA instance, Object Mode, View Layer Outliner beside a 3D view.

Starts a fresh scene per case. Leave the last scene in place for inspection.
Use MIXAR_OUTLINER_VERIFY=1. Camera-marker and raw add-on writes are covered
by the native replay, which also runs the pinned Delete collector.
"""

import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(os.environ["QA_HARNESS"]) / "scenarios"))
from lib import run_scenario


REPLAY = """
def run(case):
    import os
    assert os.environ.get('MIXAR_QA') == '1' and not bpy.data.filepath
    win = drv.main_window()
    view = next(a for a in win.screen.areas if a.type == 'VIEW_3D')
    if not any(a.type == 'OUTLINER' for a in win.screen.areas):
        # The factory layout can be a single viewport.
        known = {a.as_pointer() for a in win.screen.areas}
        region = next(r for r in view.regions if r.type == 'WINDOW')
        with bpy.context.temp_override(window=win, area=view, region=region):
            assert 'FINISHED' in bpy.ops.screen.area_split(direction='VERTICAL', factor=.7)
        next(a for a in win.screen.areas if a.as_pointer() not in known).type = 'OUTLINER'
        yield .3
        view = next(a for a in win.screen.areas if a.type == 'VIEW_3D')
    out = next(a for a in win.screen.areas if a.type == 'OUTLINER')
    space = out.spaces.active
    assert space.display_mode == 'VIEW_LAYER' and space.use_sync_select
    assert not space.filter_text and not space.use_filter_view_layers
    def override(area):
        region = next(r for r in area.regions if r.type == 'WINDOW')
        return bpy.context.temp_override(window=win, area=area, region=region)
    def selected():
        with override(out):
            return {item.session_uid for item in bpy.context.selected_ids}
    with override(view):
        assert bpy.context.mode == 'OBJECT' and not view.spaces.active.local_view
    scene = bpy.data.scenes.new('Outliner ' + case)
    group = bpy.data.collections.new('Unreported')
    scene.collection.children.link(group)
    a, b, c = [bpy.data.objects.new(case + ' ' + ch, None) for ch in 'ABC']
    for i, ob in enumerate((a, b, c)):
        ob.location.x = i - 1
        (group if ob != c else scene.collection).objects.link(ob)
    win.scene = scene
    yield .4
    assert win.scene == scene
    layer = win.view_layer
    if case == 'local_view':
        with override(view):
            for ob in (a, b, c):
                ob.select_set(True, view_layer=layer)
            assert 'FINISHED' in bpy.ops.view3d.localview(frame_selected=False)
        yield .3
    with override(view):
        c.select_set(False, view_layer=layer)
        b.select_set(False, view_layer=layer)
        a.select_set(True, view_layer=layer)
        layer.objects.active = a
    yield .25
    assert selected() == {a.session_uid}
    with override(view):
        b.select_set(True, view_layer=layer)
        layer.objects.active = b
    yield .25
    assert selected() == {a.session_uid, b.session_uid}
    with override(view):
        if case == 'local_view':
            assert 'FINISHED' in bpy.ops.view3d.localview_remove_from()
        elif case == 'hide_collection':
            assert 'FINISHED' in bpy.ops.object.hide_collection(collection_index=1, extend=True)
        else:
            a.hide_set(True, view_layer=layer)
            b.hide_set(True, view_layer=layer)
    yield .25
    # Hiding a collection keeps its bases selected. The others deselect.
    assert case == 'hide_collection' or not any(
        ob.select_get(view_layer=layer) for ob in (a, b))
    with override(view):
        c.select_set(True, view_layer=layer)
        layer.objects.active = c
    yield .25
    assert win.scene == scene and set(scene.objects) == {a, b, c}
    gone = {ob for ob in (a, b, c) if ob.select_get(view_layer=layer)}
    rest = {a, b, c} - gone
    assert c in gone and selected() == {ob.session_uid for ob in gone}, \
        'Unsafe Outliner Delete selection'
    with override(out):
        assert 'FINISHED' in bpy.ops.outliner.delete(hierarchy=False)
    yield .25
    assert set(scene.objects) == rest
    if case == 'local_view' and view.spaces.active.local_view:
        with override(view):
            bpy.ops.view3d.localview(frame_selected=False)
        yield .25
    return sorted(ob.name for ob in scene.objects)
result = run(CASE)
"""


def run(qa):
    out = Path(os.environ["QA_SCENARIO_OUT"])
    out.mkdir(parents=True, exist_ok=True)
    qa.step("ready", qa.cmd, "wait_login", timeout=60)
    results = {}
    for case in ("local_view", "hide_collection", "hide_set"):
        results[case] = qa.step(case, qa.eval, REPLAY.replace("run(CASE)", f"run({case!r})"))
        qa.snap(str(out / f"{case}.png"))
    return results


if __name__ == "__main__":
    run_scenario("outliner_unreported_e2e", run)
