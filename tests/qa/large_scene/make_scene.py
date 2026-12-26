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
    parser.add_argument("--production", action="store_true",
                        help="Independent layered meshes, hidden collections and parent chains")
    for key in ("objects", "polygons", "materials", "packed-mb"):
        parser.add_argument("--" + key, type=int)
    args = parser.parse_args(argv)
    defaults = (120, 6000, 16, 1) if args.small else (30000, 6000000, 800, 64)
    if args.production and not args.small:
        defaults = (29339, 1200000, 823, 16)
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


def production_block(i):
    """Five direct members, a large first collection and 243 balanced siblings."""
    if i < 5:
        return None
    return 0 if i < 708 else 1 + (i - 708) % 243


def production_parent(i):
    # Keep the active mesh a leaf and scatter descendants across collections.
    if i < 12:
        return None
    if i < 56:
        return 1 + (i - 12) // 4
    if i < 232:
        return 12 + (i - 56) // 4
    if i < 936:
        return 56 + (i - 232) // 4
    if i < 3752:
        return 232 + (i - 936) // 4
    return 936 + (i - 3752) % 2816


def verify_production(bpy):
    scene = bpy.context.scene
    objects = list(scene.objects)
    layers = bpy.context.view_layer.layer_collection.children
    assert len(scene.view_layers) == 1 and len(objects) == 29339
    assert len(layers) == 244 and not any(c.children or c.exclude for c in layers)
    assert sum(c.hide_viewport for c in layers) == 223
    assert max(len(c.collection.objects) for c in layers) == 703
    assert len(scene.collection.objects) == 5
    owners = {ob: c for c in [scene.collection, *scene.collection.children] for ob in c.objects}
    assert len(owners) == sum(len(c.objects) for c in [scene.collection, *scene.collection.children]) == 29339
    assert sum(bool(ob.parent) for ob in objects) == 29327
    assert sum(bool(ob.parent and owners[ob] != owners[ob.parent]) for ob in objects) > 20000
    def depth(ob):
        return 1 + depth(ob.parent) if ob.parent else 0

    assert max(map(depth, objects)) == 5
    assert sum(ob.type == 'EMPTY' for ob in objects) == 60
    assert sum(ob.type == 'LIGHT' for ob in objects) == 7
    assert sum(ob.type == 'MESH' and len(ob.material_slots) == 1 for ob in objects) == 29272
    assert sum(bool(ob.animation_data) for ob in objects) == 30
    assert not any(ob.animation_data and ob.animation_data.drivers for ob in objects)
    assert [[m.type for m in ob.modifiers] for ob in objects if ob.modifiers] == [['SUBSURF', 'SHRINKWRAP']]
    assert sum(bool(len(ob.keys())) for ob in objects) == 7
    assert max(len(ob.name) for ob in objects) == 66
    assert not bpy.data.libraries and not any(ob.override_library for ob in objects)
    assert sum(bool(m.node_tree) for m in bpy.data.materials) == 823
    assert any(a.type == 'OUTLINER' for a in bpy.data.screens["Layout"].areas)


def generate(args):
    import bpy
    from mathutils import Vector

    if not __debug__:
        raise RuntimeError("assertions must be enabled")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    mats = materials(bpy, args)
    scene = bpy.context.scene
    # Build outside the view layer. Link each completed block only once.
    production = args.production and args.objects == 29339
    root = scene.collection if production else bpy.data.collections.new("Benchmark")
    if production:
        blocks = [bpy.data.collections.new(f"Block{i:03d}") for i in range(244)]
    width = math.ceil(math.sqrt(args.objects))
    templates = {}
    parents = []
    base, extra = divmod(args.polygons, 29272 if production else args.objects)
    if not production:
        blocks = [root]
    block_size = 122 if args.production else 256
    for i in range(args.objects):
        if production:
            index = production_block(i)
            block = root if index is None else blocks[index]
        elif i % block_size == 0:
            block = bpy.data.collections.new(f"Block{i:06d}")
            blocks[(len(blocks) - 1) // 3 if args.production else 0].children.link(block)
            blocks.append(block)
        count = base + (i < extra)
        name = f"Bench{i:06d}"
        if production and i >= 29272:
            mesh = None if i < 29332 else bpy.data.lights.new(name, 'POINT')
        else:
            if production and i == 31:
                name = name.ljust(66, "x")
            if count not in templates:
                mesh = bpy.data.meshes.new(name)
                verts, faces = grid(count)
                mesh.from_pydata(verts, [], faces)
                if args.production:
                    mesh.uv_layers.new(name="UVMap")
                    mesh.color_attributes.new(name="Tint", type='BYTE_COLOR', domain='CORNER')
                    for attr, kind, domain in (
                            ("crease_edge", 'FLOAT', 'EDGE'),
                            ("density", 'FLOAT', 'POINT')):
                        mesh.attributes.new(attr, kind, domain)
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
        if production:
            parent_index = production_parent(i)
            if parent_index is not None and not args.no_parents:
                obj.parent, origin = parents[parent_index]
                obj.location -= origin
            parents.append((obj, position))
            if 12 <= i < 42:
                obj.keyframe_insert(data_path="location", index=2, frame=1)
            if i in range(42, 49):
                obj["batch"] = i
            if i == 50:
                obj.modifiers.new("Smooth", 'SUBSURF')
                obj.modifiers.new("Conform", 'SHRINKWRAP').target = parents[49][0]
            continue
        if not args.no_parents and i % 16:
            parent, origin = parents[-1 if args.production else 0 if i % 4 == 0 else i % 16 // 4]
            obj.parent = parent
            obj.location -= origin
        if i % 16 == 0:
            parents = []
        if args.production or i % 4 == 0:
            parents.append((obj, position))
        if i < 6:
            obj.modifiers.new("Thickness", 'SOLIDIFY').thickness = .02
    if production:
        for block in blocks:
            scene.collection.children.link(block)
        for layer in list(bpy.context.view_layer.layer_collection.children)[21:]:
            layer.hide_viewport = True
    else:
        scene.collection.children.link(root)
    if args.two_scenes:
        other = bpy.data.scenes.new("Second")
        if production:
            for block in blocks:
                other.collection.children.link(block)
        else:
            other.collection.children.link(root)
    bpy.context.view_layer.update()
    bpy.context.view_layer.objects.active = bpy.data.objects["Bench000000"]
    bpy.context.view_layer.objects.active.select_set(True)
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type == 'VIEW_3D':
                area.spaces.active.region_3d.view_distance = width * 2.2
    assert len(scene.objects) == args.objects
    assert sum(len(o.data.polygons) for o in scene.objects if o.type == "MESH") == args.polygons
    if production and not args.no_parents and args.materials == 823:
        verify_production(bpy)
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
