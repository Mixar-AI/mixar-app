# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Exercise reader-created allocations before the next live encode. Disposable sessions only."""

import json
import os
import wave


def paint_curve(api, scratch):
    """PaintCurve has no RNA factory. Isolate asset activation from the document under test."""
    bpy = api.bpy
    w = api.window()
    with bpy.context.temp_override(window=w, screen=w.screen):
        api.operator(bpy.ops.object.mode_set, mode='SCULPT')
        brush = w.scene.tool_settings.sculpt.brush
        if brush is None:
            raise RuntimeError("No active sculpt brush for paintcurve.new")
        old = brush.stroke_method
        try:
            brush.stroke_method = 'CURVE'
            api.operator(bpy.ops.paintcurve.new)
            curve = brush.paint_curve.copy()
            curve.name = "InventoryStroke"
            bpy.data.libraries.write(str(scratch), {curve}, fake_user=True)
        finally:
            brush.stroke_method = old
            api.operator(bpy.ops.object.mode_set, mode='OBJECT')


def populate(api, folder):
    data = api.bpy.data
    scene = api.window().scene

    def link(name, block):
        obj = data.objects.new(name, block)
        scene.collection.objects.link(obj)
        return obj

    # Keep non-object local IDs reachable too. The holder's links stay constant.
    holder = link("Inventory", None)
    for kind in ("armatures", "hair_curves", "lattices", "metaballs", "pointclouds",
                 "speakers", "volumes", "grease_pencils"):
        link(kind, getattr(data, kind).new(kind))
    for subtype in ("CURVE", "SURFACE", "FONT"):
        link(subtype, data.curves.new(subtype, subtype))
    link("Probe", data.lightprobes.new("Probe", "SPHERE"))
    for kind in ("annotations", "actions", "linestyles", "masks", "palettes", "particles", "texts"):
        holder[kind] = getattr(data, kind).new(kind)
    data.brushes.new("Brush")
    holder["nodes"] = data.node_groups.new("Nodes", "GeometryNodeTree")
    holder["texture"] = data.textures.new("Texture", "IMAGE")
    if data.paint_curves:
        holder["stroke"] = data.paint_curves[0]
    api.operator(api.bpy.ops.cachefile.open, filepath=str(folder / "empty.abc"))
    holder["cache"] = data.cache_files[0]
    with wave.open(str(folder / "tone.wav"), "wb") as sound:
        sound.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        sound.writeframes(bytes(1600))
    holder["tone"] = data.sounds.load(str(folder / "tone.wav"))
    image = data.images.new("Image", 16, 16)
    image.file_format = 'PNG'
    image.filepath_raw = str(folder / "frame.png")
    image.save()
    holder["image"] = image
    holder["clip"] = data.movieclips.load(str(folder / "frame.png"))

    prop = api.bpy.types.Modifier.bl_rna.properties["type"]
    expected = sorted({item.identifier for item in prop.enum_items if item.identifier})
    for kind in expected:
        if kind.startswith("GREASE_PENCIL_") or kind == "LINEART":
            block = data.grease_pencils.new(kind)
        elif kind in {"MESH_TO_VOLUME", "VOLUME_DISPLACE"}:
            block = data.volumes.new(kind)
        else:
            block = data.meshes["Triangle"].copy()
        obj = link("Test_" + kind, block)
        mod = obj.modifiers.new(kind, kind)
        assert mod and mod.type == kind, kind
        mod.show_viewport = mod.show_render = False
    return expected


def inventory(data):
    return {p.identifier: len(getattr(data, p.identifier))
            for p in data.bl_rna.properties if p.type == 'COLLECTION' and
            p.identifier not in {'rna_properties', 'libraries'}}


def run(api, path, out):
    bpy = api.bpy
    report = {}
    try:
        assert bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=False) == {'FINISHED'}
        api.push("initialize inventory scratch")
        stroke = path.parent / "stroke.blend"
        try:
            paint_curve(api, stroke)
        except Exception as exc:
            report["paint_curve_error"] = repr(exc)
        bpy.ops.wm.read_factory_settings(use_empty=True)
        assert bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=False) == {'FINISHED'}
        if stroke.exists():
            with bpy.data.libraries.load(str(stroke), link=False) as (src, dest):
                dest.paint_curves = src.paint_curves
            # Appending can leave an unused Library. Never remove a linked dependency.
            for lib in list(bpy.data.libraries):
                if not lib.users_id:
                    bpy.data.libraries.remove(lib)
        data = bpy.data
        expected = report["modifiers"] = populate(api, path.parent)
        report["before"] = inventory(data)
        assert not data.libraries, list(data.libraries)
        api.push("inventory baseline")
        data.objects["Subject"].location.x += 1
        api.push("inventory move")
        # Force every modifier owner through the reader, including disabled stacks.
        for obj in data.objects:
            if obj.modifiers:
                obj.delta_scale.y = 2
        api.window().scene.unit_settings.scale_length = 10
        api.window().view_layer.update()
        for direction in ("undo", "redo"):
            old = os.environ.get("MIXAR_UNDO_REREAD_ALL")
            try:
                os.environ["MIXAR_UNDO_REREAD_ALL"] = "1" if direction == "undo" else "0"
                api.operator(getattr(bpy.ops.ed, direction))
            finally:
                if old is None:
                    os.environ.pop("MIXAR_UNDO_REREAD_ALL", None)
                else:
                    os.environ["MIXAR_UNDO_REREAD_ALL"] = old
            api.window().view_layer.update()
            row = api.history()
            report[direction] = {k: row[k] for k in
                                 ("last_reread", "translation_in_place", "declined")}
            report[direction].update(live_batch=row.get("live_batch"), read_types=row.get("read_types"))
            print("UNDO_INVENTORY", direction, report[direction], flush=True)
            assert data.objects["Subject"].location.x == int(direction == "redo")
            assert api.window().scene.unit_settings.scale_length == 1
            assert all(o.delta_scale.y == 1 for o in data.objects if o.modifiers)
            actual = {m.type for o in data.objects for m in o.modifiers}
            assert set(expected) <= actual, sorted(set(expected) - actual)
            if direction == "undo":
                assert row["declined"] == "inventory reader", report[direction]
                assert not row["translation_in_place"] and row["last_reread"] >= len(expected)
            else:
                # Every address is new after the forced reader. This walk may verify
                # the modifier owners again, never the rest of the document.
                assert row["last_reread"] <= len(expected) + 10, report[direction]
        report["after"] = inventory(data)
        for phase in ("before", "after"):
            missing = [k for k, n in report[phase].items() if not n]
            assert not missing, (missing, report.get("paint_curve_error"))
    finally:
        (out / "inventory.json").write_text(json.dumps(report, indent=2))
