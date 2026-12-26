# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Headless proof that an export leaves the project's paint pictures alone and
writes the pixels they hold now, against the REAL Blender image code.

Run inside the built app, no backend and no credits::

    <Mixar.app>/Contents/MacOS/Mixar -b --factory-startup --python tests/qa/export_pictures_blender_smoke.py

Blender drops a picture's pixels when its colour space is set, also to the
value it already has, and unsaved pixels do not come back. The export material
did that to the project's own metallic, roughness, AO and normal pictures.

A real paint stack (metallic, roughness, AO and normal; AO as a value channel
too) is baked and brought into each state of ``STATES``, with its data maps
labelled Non-Color and sRGB. In every state it is exported with the glTF, OBJ
and FBX operators (cancelled and finished), with the agent's export as GLB and
OBJ, and a hand-made fill with the web export. After each step every picture
of the project must be as before: pixels, colour space, source, path, pack,
unsaved mark and name, with no picture or material left behind. The GLB and
the agent's OBJ textures must hold the pictures as they are.

The changed ``src/`` modules are loaded over the bundle's copies by file, so
this proves the working tree. Prints one ``__RESULT__`` JSON line.
"""

import importlib
import importlib.util
import json
import os
import shutil
import struct
import sys
import tempfile
import traceback
from types import SimpleNamespace

import bpy
import numpy as np

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
SRC = os.path.join(ROOT, "src", "scripts")
SRC_MODULES = tuple(f"mixar.modules.{m}" for m in (
    "paint.core.asset_export.revert_material", "paint.core.asset_export.bake_and_assign",
    "space_mixie_chat.core.export_materials", "space_mixie_chat.core.export_obj_textures",
))
SIZE = 16
MAPS = ("Metallic", "Roughness", "Ambient Occlusion", "Normal")
STATES = ("baked", "saved_then_painted", "packed_then_painted", "resized_then_painted",
          "saved_then_baked", "float", "saved", "packed")
LABELS = ("Non-Color", "sRGB")


def _load_src(dotted):
    path = os.path.join(SRC, *dotted.split(".")) + ".py"
    spec = importlib.util.spec_from_file_location(dotted, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[dotted] = module
    spec.loader.exec_module(module)


def _load_ui():
    """Register the operators, as the background render worker does."""
    import bootstrap
    bootstrap._UI_BATCH_BUDGET_MS = 10 ** 9
    for _ in range(10000):
        if bootstrap._load_ui_batch_tick() is None:
            return


def _get(image):
    pixels = np.empty(len(image.pixels), dtype=np.float32)
    image.pixels.foreach_get(pixels)
    return pixels.reshape(image.size[1], image.size[0], -1)


def _put(image, pixels):
    image.pixels.foreach_set(np.ascontiguousarray(pixels, dtype=np.float32).ravel())
    image.update()


def _pattern(seed, grey=True):
    """A picture of its own per map: no flat colour, no two alike."""
    pixels = np.ones((SIZE, SIZE, 4), dtype=np.float32)
    ramp = np.arange(SIZE * SIZE, dtype=np.float32).reshape(SIZE, SIZE)
    for c in range(3):
        pixels[..., c] = (ramp * (seed + (0 if grey else 2 * c)) + 40 * seed) % 256 / 255
    return pixels


# -- the project ---------------------------------------------------------------

def _node():
    from mixar.modules.paint.core.node.node_utils import get_active_mpaint_node
    return get_active_mpaint_node(bpy.data.objects["Plane"])


def _baked():
    nodes = _node().node_tree.nodes
    return {ch.name: nodes[ch.baked].image for ch in _node().node_tree.mp.channels
            if nodes.get(ch.baked) and nodes[ch.baked].image}


def _new_stack(ao=True):
    bpy.ops.wm.read_homefile(use_empty=True)
    bpy.data.use_autopack = False
    bpy.ops.mesh.primitive_plane_add(size=2)
    assert bpy.ops.layers.create_material(
        tree_name="Smoke", ao=ao, switch_to_material_view=False) == {"FINISHED"}


def _bake():
    """Bake All Channels, with values that differ from an empty picture's."""
    mp = _node().node_tree.mp
    for root, own in zip(mp.channels, mp.layers[0].channels):
        if root.name in ("Metallic", "Roughness"):
            own.override_type = "OVERRIDE"
            own.override_value = 0.3 if root.name == "Metallic" else 0.8
        elif root.type == "NORMAL":
            own.normal_map_type = "NORMAL_MAP"
            own.override_1 = True
            own.override_1_color = (0.7, 0.4, 0.9)
    assert bpy.ops.wm.m_bake_channels("EXEC_DEFAULT", only_active_channel=False, samples=1, width=SIZE,
                                      height=SIZE, use_custom_resolution=True) == {"FINISHED"}
    assert {"Color", *MAPS} == set(_baked())


def _make(state, label, folder):
    """A baked stack whose data maps are in ``state``, labelled ``label``."""
    template = os.path.join(os.path.dirname(folder), "template.blend")
    if not os.path.isfile(template):
        _new_stack()
        _bake()
        bpy.ops.wm.save_as_mainfile(filepath=template, copy=True)
    bpy.ops.wm.open_mainfile(filepath=template)
    if state == "baked":
        _bake()
    else:
        _put(_baked()["Color"], _pattern(9, grey=False))
    for seed, name in enumerate(MAPS, 1):
        image = _baked()[name]
        pixels = _get(image) if state == "baked" else _pattern(seed, name != "Normal")
        image.colorspace_settings.name = label  # drops the pixels, so before them
        image.use_generated_float = state == "float"
        _put(image, pixels)
        if state in ("baked", "saved_then_baked", "float"):
            continue
        if state.startswith("packed"):
            image.pack()
        else:
            image.filepath_raw = os.path.join(folder, name.replace(" ", "") + ".png")
            image.file_format = "PNG"
            image.save()
        if state.startswith("resized"):
            image.scale(SIZE // 2, SIZE // 2)
            pixels = pixels[::2, ::2]
        if state.endswith("_painted"):
            pixels[:3, 5:, :3] = 0.6
            _put(image, pixels)
    if state == "saved_then_baked":
        for name in MAPS:
            image = _baked()[name]
            image.filepath_raw = os.path.join(folder, name.replace(" ", "") + ".png")
            image.file_format = "PNG"
            image.save()
        _bake()


def _project():
    """Everything an export must leave as it is."""
    images = {i.name: (tuple(i.size), i.colorspace_settings.name, i.source, i.filepath_raw,
                       bool(i.packed_file), i.is_dirty, _get(i).tobytes() if i.size[0] else b"")
              for i in bpy.data.images}
    return {"images": images, "materials": sorted(m.name for m in bpy.data.materials),
            "slots": [m.name for m in bpy.data.objects["Plane"].data.materials]}


def _changed(before, now, material_too=True):
    """What differs, in words; [] when the project is as before."""
    out = []
    fields = ("size", "colour space", "source", "path", "pack", "unsaved mark", "pixels")
    for name, was in before["images"].items():
        have = now["images"].get(name)
        out += [f"{name} gone"] if have is None else [
            f"{name} {field}" for field, a, b in zip(fields, was, have) if a != b]
    if material_too:
        out += [f"{name} left behind" for name in sorted(set(now["images"]) - set(before["images"]))]
        out += [f"{key} differ" for key in ("materials", "slots") if before[key] != now[key]]
    return out


# -- the exported files ----------------------------------------------------------

def _png(data):
    fd, path = tempfile.mkstemp(suffix=".img")
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)
    image = bpy.data.images.load(path, check_existing=False)
    image.colorspace_settings.name = "Non-Color"  # the file's own values, 16-bit too
    try:
        return _get(image)
    finally:
        bpy.data.images.remove(image)
        os.remove(path)


def _glb(path):
    """The normal and the metallic-roughness picture of a GLB, as file bytes."""
    with open(path, "rb") as handle:
        raw = handle.read()
    size = struct.unpack_from("<I", raw, 12)[0]
    doc, binary = json.loads(raw[20:20 + size]), raw[28 + size:]

    def picture(texture):
        source = doc["textures"][texture["index"]]
        index = source.get("source", source.get("extensions", {}).get("EXT_texture_webp", {}).get("source"))
        view = doc["bufferViews"][doc["images"][index]["bufferView"]]
        start = view.get("byteOffset", 0)
        return binary[start:start + view["byteLength"]]
    material = next(m for m in doc["materials"] if "normalTexture" in m)
    return picture(material["normalTexture"]), picture(
        material["pbrMetallicRoughness"]["metallicRoughnessTexture"])


def _wrong_in_glb(path, maps, tolerance=0.003):
    normal, joined = _glb(path)
    out = []
    metal_rough = _png(joined)
    for name, have, want in (
            ("Normal", _png(normal)[..., :3], maps["Normal"][..., :3]),
            ("Roughness", metal_rough[..., 1], maps["Roughness"][..., 0]),
            ("Metallic", metal_rough[..., 2], maps["Metallic"][..., 0])):
        if have.shape != want.shape or np.abs(have - want).max() > tolerance:
            out.append(f"{name} in the GLB")
    return out


def _wrong_in_obj(folder, maps):
    """The agent's OBJ writes every picture beside the file."""
    written = {}
    for name in os.listdir(folder) if os.path.isdir(folder) else ():
        with open(os.path.join(folder, name), "rb") as handle:
            written[name] = _png(handle.read())
    return [f"{name} beside the OBJ" for name in ("Color", *MAPS)
            if not any(p.shape == maps[name].shape and np.abs(p - maps[name]).max() <= 0.003
                       for p in written.values())]


# -- the exports -----------------------------------------------------------------

def _operator(kind):
    """The Asset Export operator's own steps, without the file window."""
    module = importlib.import_module(f"mixar.modules.paint.ui.asset_export.{kind}_export_operator")
    cls = module.classes[0]
    own = {name: cls.__dict__[name] for name in ("invoke", "execute", "cancel", "_revert")}
    return type("Operator", (), {**own, "report": lambda self, *_: None})()


def _context():
    wm = bpy.context.window_manager
    settings = {f"mixar_export_{k}": getattr(wm, f"mixar_export_{k}") for k in ("gltf", "obj", "fbx")}
    return SimpleNamespace(active_object=bpy.data.objects["Plane"], scene=bpy.context.scene,
                           window_manager=SimpleNamespace(fileselect_add=lambda op: None, **settings))


def _check_operator(kind, folder, maps, before, faults):
    context = _context()
    for finish in (False, True):
        operator = _operator(kind)
        assert operator.invoke(context, None) == {"RUNNING_MODAL"}
        faults += [f"{kind}, once Export is clicked: {c}" for c in _changed(before, _project(), False)]
        if finish:
            operator.filepath = os.path.join(folder, "asset." + {"gltf": "glb"}.get(kind, kind))
            assert operator.execute(context) == {"FINISHED"}
        else:
            operator.cancel(context)
        when = "after the export" if finish else "after Cancel"
        faults += [f"{kind}, {when}: {c}" for c in _changed(before, _project())]
    if kind == "gltf":
        faults += [f"{kind}: {w}" for w in _wrong_in_glb(operator.filepath, maps)]


def _check_agent(fmt, folder, maps, before, faults):
    from mixar.modules.space_mixie_chat.core.agent_export import export_to_path
    path = os.path.join(folder, f"agent.{fmt}")
    result = export_to_path(path, {"format": fmt, "target_scope": "scene", "use_case": "other"})
    if not result.get("success"):
        faults.append(f"agent {fmt}: {result.get('error')}")
        return
    wrong = _wrong_in_glb(path, maps) if fmt == "glb" else _wrong_in_obj(
        os.path.join(folder, result["textures_folder"]), maps)
    faults += [f"agent {fmt}: {w}" for w in wrong]
    faults += [f"agent {fmt}, after the export: {c}" for c in _changed(before, _project())]


def _case(state, label, work):
    folder = tempfile.mkdtemp(dir=work)
    faults = []
    kinds = [("operator", k) for k in ("gltf", "obj", "fbx")] + [("agent", f) for f in ("glb", "obj")]
    for lane, kind in kinds:
        _make(state, label, folder)
        before = _project()
        maps = {name: _get(image).copy() for name, image in _baked().items()}
        (_check_operator if lane == "operator" else _check_agent)(kind, folder, maps, before, faults)
    if state in ("saved", "packed"):
        # A picture nobody changed keeps going out as the very bytes it has.
        image = _baked()["Normal"]
        with open(image.filepath_raw, "rb") if state == "saved" else _bytes(image) as handle:
            if _glb(os.path.join(folder, "asset.glb"))[0] != handle.read():
                faults.append("the normal map was encoded again")
    return faults


def _bytes(image):
    import io
    return io.BytesIO(bytes(image.packed_file.data))


def _value_ao(work):
    """AO held by a value channel is a data map too (a new stack makes it RGB)."""
    faults = []
    for label in LABELS:
        _make("saved_then_painted", label, tempfile.mkdtemp(dir=work))
        mp = _node().node_tree.mp
        mp.halt_update = True
        next(ch for ch in mp.channels if ch.name == "Ambient Occlusion").type = "VALUE"
        mp.halt_update = False
        maps = {name: _get(image).copy() for name, image in _baked().items()}
        _check_operator("gltf", work, maps, _project(), faults)
    return faults


def _web(label, work):
    """Publish to Web of a fill made by hand and never baked."""
    from mixar.modules.paint.core.node.get_nodes import get_channel_source, get_channel_source_1
    from mixar.modules.web_publish.core.glb_export import export_glb
    _new_stack(ao=False)
    mp = _node().node_tree.mp
    maps = {}
    for seed, (root, own) in enumerate(zip(mp.channels, mp.layers[0].channels), 1):
        own.enable = True
        if root.type == "NORMAL":
            own.normal_map_type, own.override_1, own.override_1_type = "NORMAL_MAP", True, "IMAGE"
            source = get_channel_source_1(own, mp.layers[0])
        else:
            own.override, own.override_type = True, "IMAGE"
            source = get_channel_source(own, mp.layers[0])
        source.interpolation = "Linear"
        image = source.image = bpy.data.images.new("Fill " + root.name, SIZE, SIZE)
        image.colorspace_settings.name = "sRGB" if root.name == "Color" else label
        maps[root.name] = np.ones((SIZE, SIZE, 4), dtype=np.float32)
        maps[root.name][..., :3] = 0.2 + 0.15 * seed  # WebP is lossy: one flat colour per map
        _put(image, maps[root.name])
    before = _project()
    path = os.path.join(work, "web.glb")
    export_glb(path, [bpy.data.objects["Plane"]], scene=bpy.context.scene)
    return _wrong_in_glb(path, maps, tolerance=0.03) + _changed(before, _project())


def main():
    sys.path.insert(0, SRC)
    for dotted in SRC_MODULES:
        _load_src(dotted)
    _load_ui()
    work = tempfile.mkdtemp(prefix="mixar_export_pictures_")
    cases = [(f"{state}, {label}", _case, (state, label, work)) for state in STATES for label in LABELS]
    cases += [("AO as a value channel", _value_ao, (work,))]
    cases += [(f"web export, {label}", _web, (label, work)) for label in LABELS]
    results = {}
    try:
        for name, run, args in cases:
            try:
                results[name] = run(*args)
            except Exception:
                results[name] = [traceback.format_exc()]
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return {"ok": not any(results.values()), "faults": results}


if __name__ == "__main__":
    try:
        out = main()
    except Exception:
        out = {"ok": False, "error": traceback.format_exc()}
    print("__RESULT__ " + json.dumps(out))
    sys.stdout.flush()
