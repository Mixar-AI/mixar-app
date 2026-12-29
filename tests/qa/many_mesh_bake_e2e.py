# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Bake from more meshes than the system has room for Embree devices (mixar-backend#2238).

    python3 tests/qa/many_mesh_bake_e2e.py --binary /path/to/mixar --out /tmp/many-mesh-bake

A selected-to-active bake builds one ray tree per source mesh and keeps them all until it ends. With one
Embree device per tree the process ran out of thread-local storage keys (about 1,019 devices on Linux and
502 on macOS); the next device was null and registering its memory callback crashed. The production stack:
RE_bake_pixels_populate_from_objects > Mesh::bvh_tris > Tree::from_single_mesh >
rtcSetDeviceMemoryMonitorFunction.

Each source is one tile above a flat target, with its own colour and tilt, so every baked pixel says which
mesh its ray hit. Cases, each in its own background process (no GUI, sign-in, network or generation):

- `few`, `hundreds` (400): controls that also pass without the fix; compare their `pixels` between two builds.
- `many`: 1,120 source meshes. Without the fix, 480 were enough to crash on macOS.
- `no-device-bake`, `no-device-masked` (Linux with a C compiler): the first device request is refused, so
  every tree is Blender's own fallback. The second samples a mesh by face group, which uses masked trees.
"""
import argparse
import hashlib
import json
import math
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

BAKES = {"few": (4, 2), "hundreds": (40, 10), "many": (40, 28), "no-device-bake": (4, 2)}
CASES = (*BAKES, "no-device-masked")
PIXELS = 3            # per tile and axis: their centres are well inside the tile
SLOPES = (-0.4, 0.0, 0.4)
# Cycles asks for a device of its own later, which must work: only the first request is refused.
REFUSE_FIRST_DEVICE = r"""
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdio.h>
void *rtcNewDevice(const char *config)
{
  static int calls;
  if (__sync_fetch_and_add(&calls, 1) == 0) {
    fprintf(stderr, "QA: device request refused\n");
    return NULL;
  }
  return ((void *(*)(const char *))dlsym(RTLD_NEXT, "rtcNewDevice"))(config);
}
"""


# ---------------------------------------------------------------------------- inside Mixar

def tile(bpy, material, x, y, columns, rows):
    """One source mesh: a tilted tile. Every other one is triangles, which take another path to Embree."""
    x0, x1, y0, y1 = x / columns, (x + 1) / columns, y / rows, (y + 1) / rows
    slope = SLOPES[(x + y) % 3]
    corners = [(px, py, 0.05 + slope * (py - (y0 + y1) / 2)) for px, py in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]
    mesh = bpy.data.meshes.new("Tile")
    mesh.from_pydata(corners, [], [(0, 1, 2), (0, 2, 3)] if x % 2 else [(0, 1, 2, 3)])
    mesh.materials.append(material)
    obj = bpy.data.objects.new("Tile", mesh)
    obj.color = (x / columns, y / rows, 0.25, 1.0)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def emission_from_object_color(bpy):
    material = bpy.data.materials.new("Tile")
    material.use_nodes = True
    nodes, links = material.node_tree.nodes, material.node_tree.links
    nodes.clear()
    info, emission = nodes.new("ShaderNodeObjectInfo"), nodes.new("ShaderNodeEmission")
    links.new(info.outputs["Color"], emission.inputs["Color"])
    links.new(emission.outputs[0], nodes.new("ShaderNodeOutputMaterial").inputs["Surface"])
    return material


def bake_child(columns, rows):
    import bpy
    import numpy as np

    scene = bpy.context.scene
    for obj in list(scene.objects):
        bpy.data.objects.remove(obj)
    scene.render.engine = "CYCLES"
    scene.cycles.device, scene.cycles.samples = "CPU", 1
    source = emission_from_object_color(bpy)
    tiles = [tile(bpy, source, x, y, columns, rows) for y in range(rows) for x in range(columns)]

    mesh = bpy.data.meshes.new("Target")
    mesh.from_pydata([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], [], [(0, 1, 2, 3)])
    mesh.uv_layers.new(name="UVMap").data.foreach_set("uv", (0, 0, 1, 0, 1, 1, 0, 1))
    target = bpy.data.objects.new("Target", mesh)
    scene.collection.objects.link(target)
    width, height = columns * PIXELS, rows * PIXELS
    image = bpy.data.images.new("Bake", width, height, alpha=True, float_buffer=True, is_data=True)
    material = bpy.data.materials.new("Target")
    material.use_nodes = True
    node = material.node_tree.nodes.new("ShaderNodeTexImage")
    node.image = image
    material.node_tree.nodes.active = node
    mesh.materials.append(material)
    for obj in tiles:
        obj.select_set(True)
    target.select_set(True)
    bpy.context.view_layer.objects.active = target
    print("QA: sources", len({obj.data for obj in tiles}), flush=True)

    # What each pixel must hold, from the tile above it.
    px, py = np.meshgrid(np.arange(width) // PIXELS, np.arange(height) // PIXELS)
    slope = np.asarray(SLOPES)[(px + py) % 3]
    length = np.sqrt(1 + slope * slope)
    expected = {
        "EMIT": np.stack([px / columns, py / rows, np.full(px.shape, 0.25)], axis=-1),
        "NORMAL": np.stack([np.zeros(px.shape), -slope / length, 1 / length], axis=-1) * 0.5 + 0.5,
    }
    result = {"sources": len(tiles)}
    for kind, want in expected.items():
        seconds = []
        for _ in range(3):
            image.pixels.foreach_set(np.full(width * height * 4, -1.0, dtype=np.float32))
            start = time.perf_counter()
            assert bpy.ops.object.bake(type=kind, use_selected_to_active=True, cage_extrusion=0.2, margin=0,
                                       normal_space="OBJECT", use_clear=False) == {"FINISHED"}
            seconds.append(round(time.perf_counter() - start, 3))
        got = np.empty(width * height * 4, dtype=np.float32)
        image.pixels.foreach_get(got)
        got = got.reshape(height, width, 4)[..., :3]
        wrong = int((np.abs(got - want) > 0.004).any(axis=-1).sum())
        result[kind] = {"pixels_checked": width * height, "wrong": wrong, "seconds": seconds,
                        "pixels": hashlib.sha256(np.round(got, 3).tobytes()).hexdigest()[:16]}
    return result


def masked_child():
    """Sample a mesh by face group: one masked tree per group, asked for the face right below."""
    import bpy

    side, groups = 12, 3
    grid = bpy.data.meshes.new("Grid")
    grid.from_pydata([(x, y, 0) for y in range(side + 1) for x in range(side + 1)], [],
                     [(i, i + 1, i + side + 2, i + side + 1) for y in range(side) for x in range(side)
                      for i in (y * (side + 1) + x,)])
    faces = range(side * side)
    grid.attributes.new("group", "INT", "FACE").data.foreach_set("value", [f % groups for f in faces])
    grid.attributes.new("face", "FLOAT", "FACE").data.foreach_set("value", [float(f) for f in faces])
    source = bpy.data.objects.new("Grid", grid)
    # Two points above each face's centre: one asks for the face's own group, one for the next group.
    probes = bpy.data.meshes.new("Probes")
    probes.from_pydata([(f % side + 0.5, f // side + 0.4, 0.3) for f in faces for _ in range(2)], [], [])
    asked = [(f + other) % groups for f in faces for other in range(2)]
    probes.attributes.new("asked", "INT", "POINT").data.foreach_set("value", asked)
    probe = bpy.data.objects.new("Probes", probes)
    for obj in (source, probe):
        bpy.context.scene.collection.objects.link(obj)

    tree = bpy.data.node_groups.new("Sample", "GeometryNodeTree")
    tree.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    tree.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    new, link = tree.nodes.new, tree.links.new
    info = new("GeometryNodeObjectInfo")
    info.inputs["Object"].default_value = source

    def attribute(name, data_type):
        node = new("GeometryNodeInputNamedAttribute")
        node.data_type = data_type
        node.inputs["Name"].default_value = name
        return node.outputs["Attribute"]

    sample = new("GeometryNodeSampleNearestSurface")
    sample.data_type = "FLOAT"
    link(info.outputs["Geometry"], sample.inputs["Mesh"])
    link(attribute("face", "FLOAT"), sample.inputs["Value"])
    link(attribute("group", "INT"), sample.inputs["Group ID"])
    link(attribute("asked", "INT"), sample.inputs["Sample Group ID"])
    store = new("GeometryNodeStoreNamedAttribute")
    store.data_type, store.domain = "FLOAT", "POINT"
    store.inputs["Name"].default_value = "found"
    link(new("NodeGroupInput").outputs["Geometry"], store.inputs["Geometry"])
    link(sample.outputs["Value"], store.inputs["Value"])
    link(store.outputs["Geometry"], new("NodeGroupOutput").inputs["Geometry"])
    probe.modifiers.new("Sample", "NODES").node_group = tree

    evaluated = probe.evaluated_get(bpy.context.evaluated_depsgraph_get()).data
    found = [round(item.value) for item in evaluated.attributes["found"].data]

    def distance(f, x, y):
        cx, cy = f % side, f // side
        return math.dist((min(max(x, cx), cx + 1), min(max(y, cy), cy + 1)), (x, y))

    wrong = 0
    for i, face in enumerate(found):
        x, y = i // 2 % side + 0.5, i // 2 // side + 0.4
        nearest = min(distance(f, x, y) for f in faces if f % groups == asked[i])
        wrong += face % groups != asked[i] or distance(face, x, y) > nearest + 1e-5
    return {"samples": len(found), "wrong": wrong}


def child(case):
    result = masked_child() if case == "no-device-masked" else bake_child(*BAKES[case])
    print("QA: result " + json.dumps(result), flush=True)


# ---------------------------------------------------------------------------- outside

def run(binary, out, case, shim):
    log = out / (case + ".log")
    refused = case.startswith("no-device")
    home = out / case  # also gets mixar.crash.txt
    home.mkdir(exist_ok=True)
    env = {**os.environ, "MIXAR_USER_RESOURCES": str(home), "TMPDIR": str(home)}
    if refused:
        env["LD_PRELOAD"] = str(shim)
    command = [binary, "--background", "--factory-startup", "--python-exit-code", "3",
               "--python", str(Path(__file__).resolve()), "--", "--child", case]
    with log.open("w") as output:
        try:
            code = subprocess.run(command, env=env, stdout=output, stderr=subprocess.STDOUT, timeout=300).returncode
        except subprocess.TimeoutExpired:
            code = "timeout"
    text = log.read_text(errors="replace")
    result = {"case": case, "exit": code}
    if isinstance(code, int) and code < 0:
        result["signal"] = signal.Signals(-code).name
    line = next((line for line in text.splitlines() if line.startswith("QA: result ")), None)
    if line:
        result.update(json.loads(line[len("QA: result "):]))
    if refused:
        result["device_refused"] = "QA: device request refused" in text
    checks = [part["wrong"] for part in (result.get("EMIT"), result.get("NORMAL"), result) if part and "wrong" in part]
    result["ok"] = code == 0 and bool(checks) and not any(checks) and result.get("device_refused", True)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--binary", required=True)
    parser.add_argument("--out", default="/tmp/mixar-many-mesh-bake")
    parser.add_argument("--cases", nargs="+", choices=CASES, default=CASES)
    args = parser.parse_args()
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    compiler = shutil.which("cc") if sys.platform == "linux" else None
    shim = out / "refuse_first_device.so"
    if compiler:
        subprocess.run([compiler, "-shared", "-fPIC", "-x", "c", "-", "-o", shim, "-ldl"],
                       input=REFUSE_FIRST_DEVICE, text=True, check=True)
    results = []
    for case in args.cases:
        if case.startswith("no-device") and not compiler:
            print(json.dumps({"case": case, "skipped": "needs Linux and a C compiler"}), flush=True)
            continue
        results.append(run(args.binary, out, case, shim))
        print(json.dumps(results[-1]), flush=True)
    (out / "verdict.json").write_text(json.dumps(results, indent=2) + "\n")
    return 0 if results and all(result["ok"] for result in results) else 1


if __name__ == "__main__":
    if "--child" in sys.argv:
        child(sys.argv[sys.argv.index("--child") + 1])
    else:
        sys.exit(main())
