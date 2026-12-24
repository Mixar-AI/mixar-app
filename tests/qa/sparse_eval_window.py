# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Windowed supplement for sparse_eval_e2e.py --windowed. Use only in a disposable child."""

import json
import sys
import traceback


def checkpoints(bpy):
    from bpy_extras.view3d_utils import location_3d_to_region_2d

    ctx = bpy.context
    win = ctx.window_manager.windows[0]
    scene = win.scene
    layer = win.view_layer
    cube = scene.objects["Cube"]
    target = cube.copy()
    target.data = cube.data.copy()
    target.location.x = 3
    scene.collection.objects.link(target)
    mat = bpy.data.materials.new("Generated")
    tree = mat.node_tree
    shader = next(n for n in tree.nodes if n.type == "BSDF_PRINCIPLED")
    coords = tree.nodes.new("ShaderNodeTexCoord")
    tree.links.new(coords.outputs["Generated"], shader.inputs["Base Color"])
    target.data.materials.clear()
    target.data.materials.append(mat)
    deform = target.modifiers.new("Displace", "DISPLACE")
    deform.direction = "Z"
    deform.mid_level = 0
    deform.strength = 0.25
    yield

    def region_for(kind):
        area = next(a for a in win.screen.areas if a.type == kind)
        return area, next(r for r in area.regions if r.type == "WINDOW")

    def record(label):
        layer.update()
        dg = ctx.evaluated_depsgraph_get()
        evaluated = dg.view_layer_eval.objects
        active = evaluated.active
        vertices = target.evaluated_get(dg).data.vertices
        coords = [[round(v.co.z, 5), round(v.undeformed_co.z, 5)] for v in vertices]
        sample = [label, sorted(o.name for o in evaluated.selected),
                  active.name if active else None, coords]
        print("WINDOW_SAMPLE", json.dumps(sample), flush=True)
        return coords

    area, region = region_for("VIEW_3D")
    view = area.spaces.active

    def point(ob):
        p = location_3d_to_region_2d(region, view.region_3d, ob.matrix_world.translation)
        assert p and 0 < p.x < region.width and 0 < p.y < region.height
        return int(p.x), int(p.y)

    for i, shading in enumerate(("SOLID", "MATERIAL", "RENDERED", "SOLID")):
        view.shading.type = shading
        area.tag_redraw()
        # Yield to wm_event_do_depsgraph so it can write the new data mask.
        yield
        with ctx.temp_override(window=win, area=area, region=region):
            picked = target if i % 2 == 0 else cube
            assert 'FINISHED' in bpy.ops.view3d.select(center=True, location=point(picked))
            record("pick_" + shading)
            assert layer.objects.active == picked
            deform.strength += 0.125
            values = record("deform_" + shading)
            if shading in {"MATERIAL", "RENDERED"}:
                assert any(a != b for a, b in values), ("missing ORCO", shading, values)
        yield

    with ctx.temp_override(window=win, area=area, region=region):
        x, y = point(target)
        box = dict(xmin=x-20, ymin=y-20, xmax=x+20, ymax=y+20)
        assert 'FINISHED' in bpy.ops.view3d.select_box(mode='SET', **box)
        record("box")
        assert 'FINISHED' in bpy.ops.view3d.select_circle(x=x, y=y, radius=20, mode="SUB")
        record("circle")
        path = [dict(name="", loc=(x+dx, y+dy), time=0.0)
                for dx, dy in ((-20, -20), (-20, 20), (20, 20), (20, -20), (-20, -20))]
        assert 'FINISHED' in bpy.ops.view3d.select_lasso(path=path, mode='ADD')
        record("lasso")
    yield
    if not any(a.type == "OUTLINER" for a in win.screen.areas):
        # The factory layout can be a single viewport.
        known = {a.as_pointer() for a in win.screen.areas}
        with ctx.temp_override(window=win, area=area, region=region):
            assert 'FINISHED' in bpy.ops.screen.area_split(direction="VERTICAL", factor=0.7)
        added = next(a for a in win.screen.areas if a.as_pointer() not in known)
        added.type = "OUTLINER"
        yield
        area = next(a for a in win.screen.areas if a.type == "VIEW_3D")
        region = next(r for r in area.regions if r.type == "WINDOW")
        view = area.spaces.active
    area_out, region_out = region_for("OUTLINER")
    with ctx.temp_override(window=win, area=area_out, region=region_out):
        bpy.ops.outliner.select_all(action="DESELECT")
        record("outliner_clear")
        bpy.ops.outliner.select_box(xmin=0, xmax=region_out.width, ymin=0,
                                    ymax=region_out.height, mode="SET")
        record("outliner_box")
        bpy.ops.outliner.select_walk("INVOKE_REGION_WIN", direction="DOWN")
        record("outliner_walk")
    target.location = cube.location
    yield
    with ctx.temp_override(window=win, area=area, region=region):
        # Populate the dynamic menu with both overlapping centers before choosing an item.
        bpy.ops.view3d.select(location=point(cube), center=True, enumerate=True)
        assert 'FINISHED' in bpy.ops.view3d.select_menu(name=cube.name)
        record("menu")


def start():
    import bpy
    assert not bpy.app.background and "--window-child" in sys.argv
    ctx = bpy.context
    ctx.preferences.view.show_splash = False
    ctx.preferences.view.use_save_prompt = False
    steps = checkpoints(bpy)

    def tick():
        try:
            next(steps)
            return 0.25
        except StopIteration:
            print("WINDOW_DONE", flush=True)
        except Exception:
            traceback.print_exc()
        bpy.ops.wm.quit_blender()
        return None

    bpy.app.timers.register(tick, first_interval=1.0)
