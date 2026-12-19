# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

"""A bounded JSON summary of the scene file a ``reference`` job opened.

Every list is capped; ``counts`` always holds the totals and ``truncated``
names each list that was cut, so a huge file still answers in one small
reply. Images name a basename only, never a folder. Child process only.
"""

from collections import Counter

import bpy

MAX_SCENES = 20
MAX_COLLECTION_NODES = 120
MAX_TREE_DEPTH = 6
MAX_OBJECTS = 150
MAX_MATERIALS = 60
MAX_NODE_GROUPS = 60
MAX_IMAGES = 80
MAX_WORLDS = 20
MAX_CAMERAS = 40
MAX_NAMES = 300
MAX_PER_ITEM = 12
#: What ``import_folder_file(names=[...])`` may name (context_folder SCENE_IMPORT_TYPES).
IMPORT_TYPES = ("objects", "collections", "materials", "node_groups", "images", "worlds")
COUNTED_TYPES = ("scenes", "collections", "objects", "meshes", "curves", "materials", "node_groups",
                 "images", "worlds", "cameras", "lights", "actions", "armatures", "libraries")
_PRINCIPLED_INPUTS = ("Base Color", "Metallic", "Roughness", "Alpha", "Emission Strength")


def _round(values, digits=3) -> list:
    return [round(float(v), digits) for v in values]


def _capped(items, limit, describe, truncated: dict, section: str) -> list:
    items = list(items)
    if len(items) > limit:
        truncated[section] = len(items)
    return [describe(item) for item in items[:limit]]


def _scene(scene) -> dict:
    render = scene.render
    return {"name": scene.name, "objects": len(scene.objects),
            "camera": scene.camera.name if scene.camera else None,
            "world": scene.world.name if scene.world else None, "engine": render.engine,
            "resolution": [render.resolution_x, render.resolution_y],
            "frames": [scene.frame_start, scene.frame_end], "active": scene == bpy.context.scene}


def _tree(collection, depth: int, budget: list) -> dict:
    budget[0] -= 1
    node = {"name": collection.name, "objects": len(collection.objects)}
    children = list(collection.children)
    if children and depth < MAX_TREE_DEPTH:
        node["children"] = []
        for child in children:
            if budget[0] <= 0:
                node["more_children"] = len(children) - len(node["children"])
                break
            node["children"].append(_tree(child, depth + 1, budget))
    elif children:
        node["more_children"] = len(children)
    return node


def _object(obj) -> dict:
    entry = {"name": obj.name, "type": obj.type, "dimensions": _round(obj.dimensions),
             "location": _round(obj.location)}
    if obj.parent is not None:
        entry["parent"] = obj.parent.name
    if obj.type == "MESH" and obj.data is not None:
        entry["vertices"], entry["faces"] = len(obj.data.vertices), len(obj.data.polygons)
    if obj.modifiers:
        entry["modifiers"] = [f"{m.name} ({m.type})" for m in list(obj.modifiers)[:MAX_PER_ITEM]]
    materials = [slot.material.name for slot in obj.material_slots if slot.material is not None]
    if materials:
        entry["materials"] = materials[:MAX_PER_ITEM]
    if obj.instance_type == "COLLECTION" and obj.instance_collection is not None:
        entry["instances"] = obj.instance_collection.name
    entry["collections"] = [c.name for c in obj.users_collection][:4]
    return entry


def _socket_value(socket):
    if socket.is_linked:
        source = socket.links[0].from_node
        image = getattr(source, "image", None)
        return f"linked from {source.bl_idname}" + (f" ({image.name})" if image is not None else "")
    value = getattr(socket, "default_value", None)
    if value is None:
        return None
    try:
        return _round(value)
    except TypeError:
        return round(float(value), 3)


def _material(material) -> dict:
    entry = {"name": material.name, "users": material.users}
    tree = getattr(material, "node_tree", None)
    if tree is None:
        entry["color"] = _round(material.diffuse_color)
        return entry
    nodes = list(tree.nodes)
    entry["nodes"] = len(nodes)
    entry["node_types"] = dict(Counter(n.bl_idname for n in nodes).most_common(MAX_PER_ITEM))
    images = sorted({n.image.name for n in nodes if getattr(n, "image", None) is not None})
    if images:
        entry["images"] = images[:MAX_PER_ITEM]
    groups = sorted({n.node_tree.name for n in nodes if n.type == "GROUP" and n.node_tree is not None})
    if groups:
        entry["node_groups"] = groups[:MAX_PER_ITEM]
    principled = next((n for n in nodes if n.type == "BSDF_PRINCIPLED"), None)
    if principled is not None:
        entry["principled"] = {name: _socket_value(principled.inputs[name])
                               for name in _PRINCIPLED_INPUTS if name in principled.inputs}
    return entry


def _image(image) -> dict:
    entry = {"name": image.name, "source": image.source, "packed": image.packed_file is not None,
             "users": image.users}
    if image.source in {"FILE", "SEQUENCE", "TILED", "MOVIE"}:
        entry["size"] = list(image.size)  # reads the file once, in the worker
        if image.packed_file is None and image.filepath:
            entry["file"] = bpy.path.basename(image.filepath)  # never the folder
    return entry


def _node_group(group) -> dict:
    return {"name": group.name, "type": group.bl_idname, "nodes": len(group.nodes), "users": group.users}


def _world(world) -> dict:
    tree = getattr(world, "node_tree", None)
    return {"name": world.name, "color": _round(world.color),
            "nodes": len(tree.nodes) if tree is not None else 0}


def _camera(obj) -> dict:
    return {"name": obj.name, "type": obj.data.type, "lens": round(obj.data.lens, 2),
            "location": _round(obj.location),
            "scenes": [s.name for s in bpy.data.scenes if obj.name in s.objects][:4]}


def summarize(filename: str, size: int) -> dict:
    data = bpy.data
    truncated = {}
    budget = [MAX_COLLECTION_NODES]
    scenes = list(data.scenes)
    summary = {
        "success": True,
        "file": filename,
        "size_bytes": int(size),
        "saved_with": ".".join(str(v) for v in data.version),
        "counts": {kind: len(getattr(data, kind)) for kind in COUNTED_TYPES},
        "scenes": _capped(scenes, MAX_SCENES, _scene, truncated, "scenes"),
        "collections": [{"scene": s.name, "tree": _tree(s.collection, 0, budget)}
                        for s in scenes[:MAX_SCENES] if budget[0] > 0],
        "objects": _capped(data.objects, MAX_OBJECTS, _object, truncated, "objects"),
        "materials": _capped(data.materials, MAX_MATERIALS, _material, truncated, "materials"),
        "node_groups": _capped(data.node_groups, MAX_NODE_GROUPS, _node_group, truncated, "node_groups"),
        "images": _capped([i for i in data.images if i.source != "VIEWER"], MAX_IMAGES, _image,
                          truncated, "images"),
        "worlds": _capped(data.worlds, MAX_WORLDS, _world, truncated, "worlds"),
        "cameras": _capped([o for o in data.objects if o.type == "CAMERA" and o.data is not None],
                           MAX_CAMERAS, _camera, truncated, "cameras"),
        # Only datablocks of this file itself can be appended from it.
        "importable": {kind: [block.name for block in getattr(data, kind) if block.library is None][:MAX_NAMES]
                       for kind in IMPORT_TYPES},
    }
    if budget[0] <= 0:
        truncated["collections"] = summary["counts"]["collections"]
    for kind in IMPORT_TYPES:
        local = sum(1 for block in getattr(data, kind) if block.library is None)
        if local > MAX_NAMES:
            truncated["importable." + kind] = local
    if data.libraries:
        summary["linked_libraries"] = [bpy.path.basename(lib.filepath) for lib in data.libraries][:MAX_PER_ITEM]
    if truncated:
        summary["truncated"] = truncated
    return summary
