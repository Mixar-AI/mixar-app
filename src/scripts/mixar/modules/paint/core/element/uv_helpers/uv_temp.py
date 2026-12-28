# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Temporary UV layer management for texture painting."""

import re

import bpy

from ......config.logging_config import get_logger
from ....utils.blender_commons import get_unique_name, set_image_paint_canvas
from ....utils.common import get_first_mirror_modifier
from ....utils.constants import TEMP_UV
from ...layer.mappings import get_entity_mapping
from ...layer.transformations import get_transformation, is_transformed
from ...node.get_nodes import get_entity_source
from .uv_mirror import set_uv_mirror_offsets
from .uv_transform import build_transformation_matrix, apply_uv_transformation, is_paint_copy

logger = get_logger(__name__)

# The UV belongs to the mesh. Alt+Q can hand it to a different object's Mirror.
_PAINT_UV = "_mixar_paint_uv"
_paint_owner = None


def restore_previous_paint_uv(obj):
    """Alt+Q can publish the mode change after the new mesh is active."""
    global _paint_owner
    if not _paint_owner:
        return
    name, uid, _ = _paint_owner
    if obj and obj.session_uid == uid:
        return
    previous = bpy.data.objects.get(name)
    if not previous or previous.session_uid != uid:
        previous = next((o for o in bpy.data.objects if o.session_uid == uid), None)
    if previous:
        remove_temp_uv(previous)
    _paint_owner = None


def _offsets(mirror):
    offsets = dict(offset_u=mirror.offset_u, offset_v=mirror.offset_v)
    if mirror.use_mirror_u:
        offsets["mirror_offset_u"] = mirror.mirror_offset_u
    if mirror.use_mirror_v:
        offsets["mirror_offset_v"] = mirror.mirror_offset_v
    return offsets


def is_temp_uv_canvas(image):
    return _paint_owner and image and image.session_uid == _paint_owner[2]


def remove_temp_uv(obj, *, copied_from=None):
    """Restore the source even if the material or the active object changed."""
    global _paint_owner
    mesh = obj.data
    uvs = mesh.uv_layers
    saved = mesh.get(_PAINT_UV)
    if not saved:
        return False

    source = uvs.get(saved["source"])
    if source:
        uvs.active = source
    original = copied_from or obj
    owns = _paint_owner and _paint_owner[1] == original.session_uid
    owner = obj if owns or original.name == saved["owner"] else bpy.data.objects.get(saved["owner"])
    temp = uvs.get(TEMP_UV)
    if temp:
        if source and owner and owner.data == mesh and is_paint_copy(owner, source, temp, saved["vector"]):
            uvs.remove(temp)
        else:
            temp.name = get_unique_name("Recovered UV", uvs)
    if owner and owner.data == mesh and saved["mirror"]:
        mirror = next((m for m in owner.modifiers if m.persistent_uid == saved["mirror"]), None)
        if mirror:
            for key, value in (saved.get("offsets") or _offsets(mirror)).items():
                if getattr(mirror, key) == value:
                    setattr(mirror, key, getattr(owner.mp, "ori_" + key))
    del mesh[_PAINT_UV]
    if owns and not copied_from:
        paint = bpy.context.scene.tool_settings.image_paint
        if paint.mode == 'IMAGE' and is_temp_uv_canvas(paint.canvas):
            set_image_paint_canvas(None)
        _paint_owner = None
    return True


def _uv_name(entity):
    return entity.baked_uv_name if entity.use_baked and entity.baked_uv_name else entity.uv_name


def refresh_temp_uv(obj, entity, *, canvas=None):
    """Return True for a transformed copy, False for the source, None on failure."""
    global _paint_owner
    if obj.type != 'MESH':
        return False
    if not entity:
        remove_temp_uv(obj)
        return False

    path = entity.path_from_id()
    match = re.fullmatch(r'mp\.layers\[(\d+)\](?:\.(masks|channels)\[\d+\])?', path)
    if not match:
        return False
    layer = entity.id_data.mp.layers[int(match[1])]
    if canvas is None and obj.mode == 'TEXTURE_PAINT' and match[2] != 'channels':
        source = get_entity_source(entity, get_baked=entity.use_baked)
        canvas = getattr(source, 'image', None)
    if match[2] == 'channels':
        image = (entity.override_1_type if entity.active_edit_1 else entity.override_type) == 'IMAGE'
        entity = layer
    else:
        image = entity.type == 'IMAGE' or entity.use_baked
        if match[2] == 'masks' and not entity.use_baked and entity.texcoord_type == 'Layer':
            entity = layer

    mesh = obj.data
    uvs = mesh.uv_layers
    name = _uv_name(entity)
    if name not in uvs:
        name = _uv_name(layer)

    mapping = image and obj.mode == 'TEXTURE_PAINT' and get_entity_mapping(entity, get_baked=entity.use_baked)
    transformed = False
    legacy_offsets = {}
    if mapping and is_transformed(mapping, entity):
        transformed = mapping.vector_type in {'POINT', 'TEXTURE'}
        owner = (obj.name, obj.session_uid, canvas.session_uid if canvas else None)
        mirror = get_first_mirror_modifier(obj)
        target = dict(owner=obj.name, source=name, target=path, vector=mapping.vector_type,
                      mirror=mirror.persistent_uid if mirror else 0)
        saved = mesh.get(_PAINT_UV)
        if uvs.active and uvs.active.name == TEMP_UV and name != TEMP_UV and name in uvs:
            previous = (obj.mp.texpaint_translation, obj.mp.texpaint_rotation, obj.mp.texpaint_scale)
            matches = all(tuple(a) == tuple(b) for a, b in zip(previous, get_transformation(mapping, entity)))
            # Vector can reuse a Point copy when translation is zero.
            if saved and matches:
                if mapping.vector_type == 'VECTOR' and not any(previous[0]):
                    target["vector"] = 'POINT'
                if all(saved.get(k) == v for k, v in target.items()):
                    _paint_owner = owner
                    return True
            elif transformed and not saved:
                # Older files can save a moved mapping before rebuilding the copy.
                paint = bpy.context.scene.tool_settings.image_paint
                same_canvas = canvas and paint.mode == 'IMAGE' and paint.canvas == canvas
                if matches or (same_canvas and obj.mp.is_property_set("texpaint_scale")):
                    legacy_offsets = _offsets(mirror) if mirror else {}
                    mesh[_PAINT_UV] = target

    remove_temp_uv(obj)
    source = uvs.get(name)
    if not source:
        return None if transformed else False
    if uvs.active != source:
        uvs.active = source
    if not transformed:
        return False

    if TEMP_UV in uvs:  # An unowned map must never be overwritten.
        return None

    temp = None
    try:
        matrices = build_transformation_matrix(mapping, entity)
        temp = uvs.new(name=TEMP_UV)
        if temp is None:  # Blender allows at most eight maps.
            return None
        mesh[_PAINT_UV] = target
        set_uv_mirror_offsets(obj, matrices[0])
        if mirror:
            mesh[_PAINT_UV]["offsets"] = _offsets(mirror)
            for key, value in legacy_offsets.items():
                setattr(mirror, key, value)
        apply_uv_transformation(obj, temp, mapping, *matrices[:5])
        obj.mp.texpaint_translation, obj.mp.texpaint_rotation, obj.mp.texpaint_scale = matrices[5:]
        uvs.active = temp
        _paint_owner = owner
        if canvas:
            set_image_paint_canvas(canvas)
    except (RuntimeError, ValueError, ZeroDivisionError) as exc:
        logger.warning("Could not prepare paint UV: %s", exc)
        if temp:
            uvs.remove(temp)
        remove_temp_uv(obj)
        return None
    return True
