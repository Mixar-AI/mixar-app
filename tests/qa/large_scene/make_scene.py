# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""blender -b --factory-startup --python-exit-code 1 -P make_scene.py -- --out test.blend"""
import argparse
import math
from pathlib import Path
import random
import struct
import sys
import tempfile


def options(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--small", action="store_true")
    parser.add_argument("--two-scenes", action="store_true")
    parser.add_argument("--no-parents", action="store_true")
    for key in ("objects", "polygons", "materials", "packed-mb"):
        parser.add_argument("--" + key, type=int)
    args = parser.parse_args(argv)
    defaults = (120, 6000, 16, 1) if args.small else (30000, 6000000, 800, 64)
    for key, value in zip(("objects", "polygons", "materials", "packed_mb"), defaults):
        if getattr(args, key) is None:
            setattr(args, key, value)
    if min(args.objects, args.polygons, args.materials) < 1 or args.packed_mb < 0:
        parser.error("positive counts and nonnegative packed MiB required")
    if args.out.suffix.lower() != ".blend" or args.out.exists():
        parser.error("choose a new .blend path")
    return args


def grid(count):
    width = math.isqrt(count) or 1
    stride = width + 1
    rows = max(1, (count + width - 1) // width)
    verts = [(x / width, y / rows, .04 * ((x + y) % 3))
             for y in range(rows + 1) for x in range(stride)]
    faces = []
    for i in range(count):
        a = i + i // width
        faces.append((a, a + 1, a + stride + 1, a + stride))
    return verts, faces


def noise_chunks(mib, rng):
    """Valid uncompressed 32-bit TGA files. At most 16 MiB of pixels per image."""
    while mib:
        size = min(16, mib)
        yield (struct.pack("<BBBHHBHHHHBB", 0, 0, 2, 0, 0, 0, 0, 0, 1024, 256 * size, 32, 8)
               + rng.randbytes(size << 20))
        mib -= size


def materials(bpy, args):
    rng = random.Random(53)
    mats = []
    for i in range(args.materials):
        mat = bpy.data.materials.new(f"BenchMat{i:05d}")
        mat.use_fake_user = True
        shader = next(n for n in mat.node_tree.nodes if n.type == 'BSDF_PRINCIPLED')
        mat.diffuse_color = (*[rng.random() for _ in range(3)], 1)
        shader.inputs["Base Color"].default_value = mat.diffuse_color
        shader.inputs["Roughness"].default_value = rng.uniform(.1, .85)
        mats.append(mat)
    with tempfile.TemporaryDirectory() as root:
        for i, data in enumerate(noise_chunks(args.packed_mb, rng)):
            path = Path(root) / f"BenchNoise{i:04d}.tga"
            path.write_bytes(data)
            image = bpy.data.images.load(str(path), check_existing=False)
            image.pack()
            assert image.packed_file and image.packed_file.size == len(data)
            image.filepath_raw = "//" + path.name
            mats[i % len(mats)].node_tree.nodes.new("ShaderNodeTexImage").image = image
            image.buffers_free()
    return mats


def generate(args):
    import bpy
    from mathutils import Vector

    if not __debug__:
        raise RuntimeError("assertions must be enabled")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    mats = materials(bpy, args)
    scene = bpy.context.scene
    # Build outside the view layer. Link each completed block only once.
    root = bpy.data.collections.new("Benchmark")
    width = math.ceil(math.sqrt(args.objects))
    templates = {}
    parents = []
    base, extra = divmod(args.polygons, args.objects)
    for i in range(args.objects):
        if i % 256 == 0:
            block = bpy.data.collections.new(f"Block{i:06d}")
            root.children.link(block)
        count = base + (i < extra)
        name = f"Bench{i:06d}"
        if count not in templates:
            mesh = bpy.data.meshes.new(name)
            verts, faces = grid(count)
            mesh.from_pydata(verts, [], faces)
            mesh.update()
            templates[count] = mesh
        else:
            mesh = templates[count].copy()
            mesh.name = name
        if mesh.materials:
            mesh.materials[0] = mats[i % len(mats)]
        else:
            mesh.materials.append(mats[i % len(mats)])
        obj = bpy.data.objects.new(name, mesh)
        block.objects.link(obj)
        x, y = i % width - width // 2, i // width - width // 2
        position = Vector((x * 1.3, y * 1.3, .1 * (i % 5)))
        obj.location = position
        if not args.no_parents and i % 16:
            parent, origin = parents[0 if i % 4 == 0 else i % 16 // 4]
            obj.parent = parent
            obj.location -= origin
        if i % 16 == 0:
            parents = []
        if i % 4 == 0:
            parents.append((obj, position))
        if i < 6:
            obj.modifiers.new("Thickness", 'SOLIDIFY').thickness = .02
    scene.collection.children.link(root)
    if args.two_scenes:
        other = bpy.data.scenes.new("Second")
        other.collection.children.link(root)
    bpy.context.view_layer.update()
    bpy.context.view_layer.objects.active = bpy.data.objects["Bench000000"]
    bpy.context.view_layer.objects.active.select_set(True)
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type == 'VIEW_3D':
                area.spaces.active.region_3d.view_distance = width * 2.2
    assert len(scene.objects) == args.objects
    assert sum(len(o.data.polygons) for o in scene.objects) == args.polygons
    opts = {}
    if "file_extension" in bpy.ops.wm.save_as_mainfile.get_rna_type().properties:
        opts["file_extension"] = "BLEND"
    path = args.out.resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    status = bpy.ops.wm.save_as_mainfile(filepath=str(path), compress=False, **opts)
    assert 'FINISHED' in status and path.stat().st_size
    print("Fixture", vars(args), path.stat().st_size, flush=True)


if __name__ == "__main__":
    generate(options(sys.argv[sys.argv.index("--") + 1:]))
