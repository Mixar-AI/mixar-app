# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The open scene as plain data, for the manifest, the validation and the
staleness check. Main thread only; everything returned is JSON types.

``read`` is cheap and changes nothing: ``game_status`` calls it. ``measure``
evaluates the scene (modifiers applied, as the export does) and casts a ray,
so only a validation or a build asks for it.
"""

from __future__ import annotations

import hashlib
import json
import os

import numpy as np

from . import mesh_access as access
from .document import read_document, stored_document
from .entities import is_entity, read_entity, subtree
from .manifest import EXPORTED_KINDS, UNEXPORTED_KINDS, classify
from .players import pick_player
from .schema import OWN_BODY

_GROUND_SEARCH = 1000.0  # metres below the player


def visible_meshes(scene) -> list:
    from mixar.modules.web_publish.core.glb_export import visible_meshes as visible

    return visible(scene)


def _kind(obj) -> str:
    # A collection instance is an Empty that shows meshes the export leaves out.
    if obj.type == 'EMPTY' and getattr(obj, "instance_type", 'NONE') == 'COLLECTION':
        return "INSTANCE"
    return str(obj.type)


def _shown(obj) -> bool:
    try:
        return bool(obj.visible_get() and not obj.hide_render)
    except RuntimeError:  # not in the active view layer
        return False


def _record(obj, data: dict, visible: set) -> dict:
    kind, under = _kind(obj), subtree(obj)[1:]
    shown = obj.name in visible or (kind != "MESH" and any(o.name in visible for o in under))
    record = {
        "name": obj.name, "kind": kind, "parent": obj.parent.name if obj.parent else None,
        "matrix": access.rows(obj.matrix_world),
        "visible": shown,
        # It has something to see, and none of it is shown.
        "hidden": not shown and (kind in EXPORTED_KINDS or any(o.type == 'MESH' for o in under)),
        "display_type": str(getattr(obj, "empty_display_type", "") or ""),
        "display_size": float(getattr(obj, "empty_display_size", 0.5) or 0.5),
        "data": data, "descendants": [o.name for o in under],
    }
    if any(kind in data["components"] for kind in OWN_BODY):
        record["blocker"] = access.bake_advice(obj)  # why a setup function cannot apply its scale, and the cure
    return record


def read(scene) -> dict:
    """``{scene_name, document, records, parents, visible, unexported}``."""
    visible = visible_meshes(scene)
    names = {obj.name for obj in visible}
    records = []
    for obj in scene.objects:
        data = read_entity(obj)
        if is_entity(data):
            records.append(_record(obj, data, names))
    return {
        "scene_name": scene.name, "document": read_document(scene), "records": records,
        "parents": {obj.name: obj.parent.name if obj.parent else None for obj in scene.objects},
        "visible": [obj.name for obj in visible],
        "unexported": [[obj.name, _kind(obj)] for obj in scene.objects
                       if _kind(obj) in UNEXPORTED_KINDS and _shown(obj)],
    }


def measure(scene, snapshot: dict) -> dict:
    """``snapshot`` with what only an evaluated scene can tell: each visible
    mesh's size and triangles, its images, how large each vehicle (along its own
    axes) and character (in the world) is, and what the player stands on."""
    graph = access.depsgraph()
    meshes, images = {}, {}
    for obj in visible_meshes(scene):
        mesh = access.evaluated_mesh(obj, graph)
        box = access.quick_bounds(obj, [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]])
        meshes[obj.name] = {
            "triangles": access.triangle_count(mesh) if mesh is not None else 0,
            "lo": box[0].tolist() if box else None, "hi": box[1].tolist() if box else None,
        }
        for image in _images(obj):
            images[image.name] = [int(v) for v in image.size]
    sizes = {}
    for record in snapshot["records"]:
        own = [kind for kind in OWN_BODY if kind in record["data"]["components"]]
        obj = scene.objects.get(record["name"]) if own and record["visible"] else None
        if obj is not None:
            box = _own_box(obj, graph) if own[0] == "vehicle" else access.world_bounds(obj, graph)
            if box is not None:
                sizes[record["name"]] = [float(v) for v in box[1] - box[0]]
    return {**snapshot, "meshes": meshes, "images": images, "sizes": sizes,
            "ground": _ground_below(scene, graph, snapshot)}


def _images(obj):
    from mixar.modules.space_mixie_chat.core.export_preflight import material_images

    for material in getattr(obj.data, "materials", ()) or ():
        if material is not None:
            yield from material_images(material)


def _own_box(obj, graph) -> tuple | None:
    """Bounds along the object's own axes, in metres, with everything under it."""
    frame = access.unscaled(access.rows(obj.matrix_world))
    if frame is None:
        return None
    return access.bounds(access.subtree_points(subtree(obj), np.linalg.inv(frame), graph))


def _ground_below(scene, graph, snapshot: dict) -> dict | None:
    """What is under the player: ``{player, hit, solid, drop}``; None when
    there is no player that would fall."""
    entities = {record["name"]: record["data"] for record in classify(snapshot["records"])[0]}
    name = pick_player(snapshot["document"], entities)
    if name is None or not {"vehicle", "character"} & set(entities[name]["components"]):
        return None
    player = scene.objects.get(name)
    box = access.world_bounds(player, graph)
    if box is None:
        return None
    lo, hi = box
    point = [float((lo[0] + hi[0]) / 2), float((lo[1] + hi[1]) / 2), float(hi[2]) + 0.01]
    # Mesh by mesh: one ray through the whole scene cannot tell the player's soles from the floor they stand on.
    others = exported_objects(scene, _view_layer(scene)) - set(subtree(player))
    found = []
    for obj in others:
        height = access.surface_below(obj, graph, point, _GROUND_SEARCH) if obj.type == 'MESH' else None
        if height is not None:
            found.append((_is_solid(obj), height, obj.name))
    solid, height, hit = max(found, default=(False, None, None))
    return {"player": name, "hit": hit, "solid": solid,
            "drop": None if hit is None else round(float(lo[2]) - height, 3)}


def _is_solid(obj) -> bool:
    while obj is not None:
        data = read_entity(obj)
        if is_entity(data):
            body = data["components"].get("body")
            return bool(body is not None and not body.get("sensor") and body.get("collider") != "none")
        obj = obj.parent
    return False


# -- staleness ------------------------------------------------------------------------
#
# Blender has no revision number a script could read, so the mark is made of the data itself: a
# checksum of every mesh attribute and keyframe, node trees node by node. Pixels are never read:
# an image is its file, that file's time, its packed size and Blender's own ``is_dirty``. A mesh
# open in Edit Mode reads as empty, so it counts as changed; a build leaves Edit Mode. Measured:
# 50 ms with 360,000 vertices read whole, 7 ms with a million (past the limit below), 105 ms with
# 3000 more objects and 60 materials of 40 nodes, 175 ms the first time.

_WHOLE_MESH_VERTICES = 500_000  # read whole, all meshes together; of the rest, places and materials
_WHOLE_WEIGHTS = 20_000  # the same for weights, which come one by one; the rest are sampled
_LIGHT = ("type", "energy", "color", "exposure", "normalize", "use_temperature", "temperature", "spot_size",
          "spot_blend", "shadow_soft_size", "use_custom_distance", "cutoff_distance", "use_shadow", "angle")
_CAMERA = ("type", "lens", "sensor_fit", "sensor_width", "sensor_height", "ortho_scale", "clip_start", "clip_end",
           "shift_x", "shift_y")
_MATERIAL = ("use_nodes", "diffuse_color", "metallic", "roughness", "use_backface_culling", "surface_render_method",
             "blend_method", "alpha_threshold")
_IMAGE = ("source", "filepath_raw", "is_dirty", "alpha_mode", "generated_type", "generated_color", "generated_width",
          "generated_height")
_SHAPES = ("CURVE", "SURFACE", "FONT", "LATTICE", "META", "CURVES", "POINTCLOUD")
_DATA_LOOKS = {"name", "show_expanded", "active", "active_textbox", "tag"}
_SIMPLE = ("BOOLEAN", "INT", "FLOAT", "ENUM", "STRING")
# Node settings that only change how the node editor looks.
_NODE_LOOKS = {"name", "label", "width", "height", "location", "location_absolute", "select", "hide", "parent", "color",
               "use_custom_color", "show_options", "show_preview", "show_texture", "warning_propagation", "mute"}
_MODIFIER_LOOKS = {"name", "show_expanded", "show_in_editmode", "show_on_cage", "is_active", "use_pin_to_last",
                   "execution_time", "persistent_uid", "bake_directory", "show_group_selector", "show_manage_panel"}


def _plain(value):
    """A property as JSON: floats rounded, an ID as its name."""
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return round(value, 5)
    if hasattr(value, "bl_rna"):
        return getattr(value, "name", "")
    try:
        items = sorted(value) if isinstance(value, set) else list(value)
    except TypeError:
        return str(type(value).__name__)
    return [_plain(item) for item in items]


def _values(struct, names) -> list:
    return [_plain(getattr(struct, name, None)) for name in names]


def _view_layer(scene):
    """The layer whose visibility the export goes by, whichever scene is open."""
    import bpy
    current = bpy.context.view_layer
    if bpy.context.scene == scene:
        return current
    layers = list(getattr(scene, "view_layers", ()))  # as Blender picks one when the scene is opened
    return next((layer for layer in layers if layer.name == current.name), layers[0] if layers else None)


def _settle(layer) -> None:
    """Bring world matrices up to date. Not beside a render, whose thread reads the
    scene; ``_put`` tells of an edit they do not show yet."""
    from mixar.modules.common.render_coordinator.core import busy

    if layer is not None and not busy():
        layer.update()


def exported_objects(scene, layer) -> set:
    """What the export takes from ``scene``: the rule of ``visible_meshes`` and
    ``web_scene_objects``, in a given view layer. The eye, the screen and
    render icons, the collections' icons and their exclusion all count."""
    import bpy

    # Not ``obj.users_collection``: that searches every collection each time.
    collections = [*bpy.data.collections, *(other.collection for other in bpy.data.scenes)]
    left_out = {obj for collection in collections if collection.hide_render for obj in collection.objects}
    found = set()
    for obj in scene.objects:
        if _kind(obj) in UNEXPORTED_KINDS or obj.hide_render or (obj.type == 'MESH' and obj in left_out):
            continue
        try:
            if obj.visible_get(view_layer=layer):
                found.add(obj)
        except RuntimeError:  # not in that view layer
            pass
    return found


class _Marks:
    """The parts of one fingerprint; shared data is read once."""

    def __init__(self):
        self.parts, self.done = {}, {}
        self.budget, self.weighed = _WHOLE_MESH_VERTICES, _WHOLE_WEIGHTS
        self.settings = {}  # RNA type -> the names of its simple settings

    def once(self, kind: str, data, make):
        """``make(data)`` under the data's name, the first time it is met."""
        key = f"{kind} {getattr(data, 'name_full', data.name)}"  # two libraries may use one name
        if key not in self.done:
            self.done[key] = True  # before it: a group may hold itself through a muted node
            self.parts[key] = make(data)
        return key

    def simple(self, struct, looks) -> list:
        rna = getattr(struct, "bl_rna", None)
        if rna is None:
            return []
        if rna.identifier not in self.settings:
            self.settings[rna.identifier] = [p.identifier for p in rna.properties if p.type in _SIMPLE
                                             and not p.is_readonly and p.identifier not in looks
                                             and not p.identifier.startswith(("bl_", "open_"))]
        return _values(struct, self.settings[rna.identifier])

    # What an object is made of.

    def mesh(self, mesh) -> list:
        count, keys = len(mesh.vertices), getattr(mesh, "shape_keys", None)
        whole = count <= self.budget
        self.budget -= count if whole else 0
        # The layers the export takes where a material names none.
        chosen = [getattr(getattr(mesh, "uv_layers", None), "active_render_index", None),
                  getattr(getattr(mesh, "color_attributes", None), "render_color_index", None)]
        return [count, len(mesh.polygons), chosen, access.contents(mesh, whole),
                [[key.name, _plain(key.value), key.mute, access.checksum(key.points, "co", 3, np.float32) if whole else None]
                 for key in keys.key_blocks] if keys else None, self.animation(keys)]

    def weights(self, mesh) -> int:
        whole = len(mesh.vertices) <= self.weighed
        self.weighed -= len(mesh.vertices) if whole else 0
        return access.weights(mesh, whole)

    def material(self, material) -> list:
        return [_values(material, _MATERIAL), self.tree(getattr(material, "node_tree", None))]

    def tree(self, tree) -> list | None:
        if tree is None:
            return None
        nodes = []
        for node in tree.nodes:
            inputs = [self.value(getattr(socket, "default_value", None)) for socket in node.inputs
                      if not getattr(socket, "is_linked", False)] if hasattr(node, "inputs") else []
            image, group, ramp = (getattr(node, name, None) for name in ("image", "node_tree", "color_ramp"))
            nodes.append([
                node.name, node.type, bool(getattr(node, "mute", False)), self.simple(node, _NODE_LOOKS), inputs,
                self.once("image", image, self.image) if image is not None else None,
                self.once("nodes", group, self.tree) if group is not None else None,
                [[_plain(stop.position), _plain(stop.color)] for stop in ramp.elements] if ramp else None,
                # An RGB or Value node, and a group's output, keep their value here.
                [_plain(getattr(socket, "default_value", None)) for socket in getattr(node, "outputs", ())]])
        links = [[link.from_node.name, link.from_socket.identifier, link.to_node.name, link.to_socket.identifier]
                 for link in getattr(tree, "links", ())]
        # In no order: preparing painted materials for an export makes the same links again.
        return [sorted(nodes, key=lambda node: node[0]), sorted(links)]

    @staticmethod
    def image(image) -> list:
        packed = getattr(image, "packed_file", None)
        colours = getattr(image, "colorspace_settings", None)
        return [_values(image, _IMAGE), getattr(colours, "name", None),
                packed.size if packed is not None else _file_time(image)]

    def modifiers(self, obj) -> list:
        out = []
        for modifier in obj.modifiers:
            mark = [modifier.type, self.simple(modifier, _MODIFIER_LOOKS)]
            for prop in getattr(getattr(modifier, "bl_rna", None), "properties", ()):
                value = getattr(modifier, prop.identifier, None) if prop.type == 'POINTER' else None
                mark.append(self._used(value))
            # What the inputs of a Geometry Nodes group are set to.
            inputs = getattr(getattr(modifier, "properties", None), "inputs", None)
            for prop in getattr(getattr(inputs, "bl_rna", None), "properties", ()):
                socket = getattr(inputs, prop.identifier) if prop.type == 'POINTER' else None
                mark += [self.value(getattr(socket, "value", None)), getattr(socket, "attribute_name", "")]
            out.append(mark)
        return out

    def value(self, value):
        """A socket's value; what it points to is read as well."""
        return self._used(value) or _plain(value)

    def _used(self, value):
        """What a modifier or a constraint works with: another object, hidden or not."""
        kind = getattr(getattr(value, "bl_rna", None), "identifier", "")
        if kind == "Object":
            return self.once("used", value, self.used)
        if kind == "Collection":
            return [self.once("used", obj, self.used) for obj in value.all_objects]
        if kind.endswith("NodeTree"):
            return self.once("nodes", value, self.tree)
        if kind in ("Material", "Image"):
            return self.once(kind.lower(), value, self.material if kind == "Material" else self.image)
        return None

    def place(self, obj) -> list:
        return [_matrix(obj), [self.once("put", link, _put) for link in (obj, *_above(obj))]]

    def used(self, obj) -> list:
        make = self.mesh if obj.type == 'MESH' else self.shape if obj.type in _SHAPES else None
        return [self.place(obj), self.once(obj.type.lower(), obj.data, make) if make else None,
                self.modifiers(obj), self.rig(obj), self.animation(obj)]

    def shape(self, data) -> list:
        """A curve, a text, a lattice: it bends a mesh, or a mesh is made of it."""
        return [self.simple(data, _DATA_LOOKS), access.point_marks(data), self.animation(data),
                [[self.simple(spline, ()), access.point_marks(spline)] for spline in getattr(data, "splines", ())],
                [self._used(getattr(data, name, None)) for name in ("bevel_object", "taper_object", "follow_curve")]]

    def constraints(self, owner) -> list:
        return [[item.type, self.simple(item, _DATA_LOOKS), self._used(getattr(item, "target", None))]
                for item in getattr(owner, "constraints", ())]

    def rig(self, obj) -> list | None:
        pose = getattr(obj, "pose", None) if obj.type == 'ARMATURE' else None
        if pose is None:
            return None
        return [obj.data.pose_position, [[bone.name, bone.parent.name if bone.parent else None, self.constraints(bone),
                                          _matrix(bone, "matrix_basis"), _matrix(bone.bone, "matrix_local")]
                                         for bone in pose.bones]]

    # How it moves.

    def animation(self, owner) -> list | None:
        data = getattr(owner, "animation_data", None)
        if data is None:
            return None
        strips = [[track.name, _plain(getattr(track, "mute", False)),
                   [[strip.name, *_values(strip, ("mute", "frame_start", "frame_end", "scale", "repeat")),
                     self.action(strip)] for strip in getattr(track, "strips", ())]]
                  for track in getattr(data, "nla_tracks", ())]
        drivers = [[curve.data_path, curve.array_index, getattr(curve.driver, "expression", None)]
                   for curve in getattr(data, "drivers", ())]
        return [self.action(data), strips, drivers]

    def action(self, binding) -> str | None:
        action = getattr(binding, "action", None)
        if action is None:
            return None
        slot = getattr(getattr(binding, "action_slot", None), "identifier", "")
        key = f"action {action.name} {slot}"
        if key not in self.parts:
            self.parts[key] = self._curves(binding)
        return key

    @staticmethod
    def _curves(binding) -> list:
        from mixar.modules.common.utils.animation import bound_fcurves

        digest, count = hashlib.sha256(), 0
        for curve in bound_fcurves(binding):
            keys = curve.keyframe_points
            values = np.empty(len(keys) * 2, dtype=np.float32)
            keys.foreach_get("co", values)
            digest.update(f"{curve.data_path} {curve.array_index} {curve.mute} {curve.extrapolation}".encode())
            digest.update(values.tobytes())
            count += 1
        return [count, digest.hexdigest()[:16]]


def _matrix(owner, name: str = "matrix_world") -> list:
    return [row.to_tuple(5) for row in getattr(owner, name)]  # rounded in C: there are thousands


def _put(obj) -> list:
    """Where it was put: true before an evaluation, which ``matrix_world`` needs."""
    return [_matrix(obj, "matrix_basis"), _matrix(obj, "matrix_parent_inverse") if obj.parent else None]


def _file_time(image):
    """When the image's file was last written; None for one that has none."""
    path = getattr(image, "filepath_raw", "")
    if not path or getattr(image, "source", "") == 'GENERATED':
        return None
    try:
        import bpy
        return os.stat(bpy.path.abspath(path, library=getattr(image, "library", None))).st_mtime_ns
    except (OSError, TypeError, ValueError):
        return None


def _object_mark(marks: _Marks, obj, data: dict, exported: bool) -> list:
    """One object of the game: an exported one, an entity, or an Empty above one."""
    mark = [obj.name, _kind(obj), exported, data if is_entity(data) else None,
            [parent.name for parent in _above(obj)]]
    if not exported and obj.type != 'EMPTY':
        return mark  # it is not in the file, wherever it stands
    mark += [marks.place(obj), marks.animation(obj), marks.constraints(obj)]
    if obj.type == 'EMPTY':
        mark += [obj.empty_display_type, _plain(float(obj.empty_display_size))]
    elif obj.type == 'MESH':
        slots = getattr(obj, "material_slots", None)
        materials = [slot.material for slot in slots] if slots is not None else obj.data.materials
        groups = [group.name for group in getattr(obj, "vertex_groups", ())]
        weighed = groups and (len(obj.modifiers) or obj.parent_type == 'ARMATURE')
        mark += [marks.once("mesh", obj.data, marks.mesh), marks.modifiers(obj), groups,
                 marks.once("weights", obj.data, marks.weights) if weighed else None,
                 [marks.once("material", m, marks.material) if m is not None else None for m in materials]]
    elif obj.type in ('LIGHT', 'CAMERA'):
        mark += [_values(obj.data, _LIGHT if obj.type == 'LIGHT' else _CAMERA), marks.animation(obj.data)]
    else:
        mark.append(marks.rig(obj))
    return mark


def _above(obj) -> list:
    found = []
    while obj.parent is not None and obj.parent not in found:
        obj = obj.parent
        found.append(obj)
    return found


def fingerprint(scene) -> str:
    """A hash that changes when the built game would: with the document, the game data, the
    set of objects the export takes, and for each of them its place, mesh, modifiers, materials,
    images, animation, light, camera or Empty settings. What is not in the game does not count.

    Three edits can pass unseen, so ``guide/playtest.md`` names them: more strokes on an image
    that already had unsaved ones; past half a million vertices, changes to a mesh other than
    moved vertices and other materials; and a few weights painted when the rigs have more than
    20,000 in all. Main thread; ``scene`` is read through its own view layer: it need not be open."""
    layer = _view_layer(scene)
    _settle(layer)
    document = {k: v for k, v in stored_document(scene).items() if k != "publish"}
    marks, objects, data, exported = _Marks(), {}, {}, exported_objects(scene, layer)
    for obj in scene.objects:
        data[obj] = read_entity(obj)
        if obj in exported and obj.type != 'EMPTY' or is_entity(data[obj]):
            objects.update(dict.fromkeys([obj, *(up for up in _above(obj) if up.type == 'EMPTY')]))
    render = getattr(scene, "render", None)
    whole = [document, getattr(getattr(scene, "camera", None), "name", None),
             _values(render, ("fps", "fps_base")), _values(scene, ("frame_start", "frame_end")),
             [_object_mark(marks, obj, data.get(obj) or {}, obj in exported)
              for obj in sorted(objects, key=lambda o: o.name)],
             sorted(marks.parts.items())]
    return hashlib.sha256(json.dumps(whole, sort_keys=True, default=str).encode()).hexdigest()
