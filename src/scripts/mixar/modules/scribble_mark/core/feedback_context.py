# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Small, capture-time hints for the agent. Never walk the scene on Send."""
from collections import OrderedDict
from itertools import islice

from . import gesture, payload, projection, resolve, view_bake

_recent = OrderedDict()


def remember(scene, result):
    if scene is None or not result.get("success"):
        return
    names = list(dict.fromkeys(
        name for key in ("created_objects", "modified_objects")
        for name in islice(result.get(key) or (), 6) if isinstance(name, str)
    ))[:6]
    if names:
        key = (scene.session_uid, scene.mixie_session_id)
        _recent[key] = names
        _recent.move_to_end(key)
        if len(_recent) > 32:
            _recent.popitem(last=False)


def matrix_values(matrix):
    return [round(float(value), 6) for row in matrix for value in row]


def camera(area, region, rv):
    perspective = rv.is_perspective
    angle, scale = view_bake._projection_from_window_matrix(rv, perspective)
    import math
    lens = round(18 / math.tan(angle / 2), 3) if perspective and angle else None
    return view_bake._view_dict(None, region, lens, scale, perspective, area.spaces.active, rv)


def describe(obj):
    """Use original data for the mesh and local hierarchy, never evaluated indices."""
    if obj is None:
        return None
    parents = []
    parent = obj.parent
    while parent and len(parents) < 5:
        parents.append(parent.name)
        parent = parent.parent
    item = dict(name=obj.name, uid=obj.session_uid, type=obj.type,
                parents=parents, transform=matrix_values(obj.matrix_world),
                dimensions=[round(v, 5) for v in obj.dimensions],
                modifiers=[m.type for m in islice(obj.modifiers, 4)],
                materials=[m.name for m in islice(obj.material_slots, 3)])
    if obj.type == 'MESH':
        mesh = obj.data
        item.update(mesh=mesh.name, mesh_uid=mesh.session_uid, shared=mesh.users > 1,
                    vertices=len(mesh.vertices), faces=len(mesh.polygons))
    return item


def snapshot(context, rv):
    scene = context.scene
    active = context.view_layer.objects.active
    recent = _recent.get((scene.session_uid, scene.mixie_session_id), [])
    return dict(v=1, scene=scene.name, scene_uid=scene.session_uid, frame=scene.frame_current, projection=matrix_values(rv.window_matrix),
                recent=list(recent), active=describe(active) if active and active.select_get() else None)


def target(mark):
    objects = (mark.get('resolved') or {}).get('objects') or []
    return objects[0]['name'] if objects else ''


def _base_face(context, region, rv, anchor, obj):
    """Only an unmodified, non-instanced mesh has a direct cage correspondence."""
    if (not obj or obj.type != 'MESH' or obj.mode != 'OBJECT' or obj.modifiers
            or obj.data.shape_keys or not anchor):
        return None
    origin, direction = projection.ray_from_region(region, rv, anchor)
    if origin is None:
        return None
    ok, _, _, index, hit, matrix = context.scene.ray_cast(
        context.evaluated_depsgraph_get(), origin, direction, distance=projection.RAYCAST_DISTANCE)
    mesh = obj.data
    if (not ok or hit.original != obj or matrix != obj.matrix_world
            or not 0 <= index < len(mesh.polygons)):
        return None
    polygon = mesh.polygons[index]
    if polygon.loop_total > 8:
        return None
    return dict(face=index, local=[[round(v, 5) for v in mesh.vertices[i].co]
                                   for i in polygon.vertices])


def pin(context, region, rv, points, index, view, mode, scale, stale=False):
    """A move starts on its subject. Its end is a separate measured destination."""
    reading = gesture.classify([points], scale=scale)
    if mode == 'move':
        reading = dict(gesture="arrow", anchor=points[0], polygon=[], closed=False)
    resolved = None
    if not stale:
        resolved = resolve.resolve_mark(context, region, rv, reading, index,
                                        write_vertex_group=False, grid=5)
    mark = payload.build_mark(index, view, reading, region.width, region.height,
                              resolved, [points])
    mark['pin'] = index
    note = dict(id=index, kind=mode)
    name = target(mark)
    if name:
        obj = context.scene.objects.get(name)
        note['object'] = describe(obj)
        try:
            face = _base_face(context, region, rv, reading.get('anchor'), obj)
        except (RuntimeError, ReferenceError, IndexError):
            face = None
        if face:
            note['base_face'] = face
    if mode == 'move':
        end = points[-1]
        note['end'] = [round(end[0] / region.width, 5), round(end[1] / region.height, 5)]
        if not stale:
            dest = resolve.resolve_mark(context, region, rv, dict(anchor=end), index,
                                        write_vertex_group=False, grid=1)
            if dest and dest.get('point'):
                note['destination'] = dest['point']
                note['plane'] = dest.get('plane') or 'surface'
    return mark, note


def still_valid(scene, item):
    if not item:
        return True
    obj = scene.objects.get(item['name'])
    return bool(obj and describe(obj) == item)


def packet(scene, draft):
    """A clean view also has a description, even without a pointing mark."""
    marks = [payload._wire_mark(m) for m in draft.marks]
    info = dict(draft.info, notes=[], image=draft.frame, annotated=draft.annotated)
    changed = draft.stale or scene.frame_current != info['frame']
    for mark, note in zip(marks, draft.notes):
        note = dict(note)
        mark.pop('pin', None)
        if draft.live or draft.preview_text == scene.mixie_chat_input:
            words = draft.text[note['id']].strip()
            if words and len(words) <= 512:
                note['text'] = words
        if changed or not still_valid(scene, note.get('object')):
            note['stale'] = True
            mark.pop('resolved', None)
            note.pop('destination', None)
            note.pop('base_face', None)
        info['notes'].append(note)
    if draft.previous:
        info['previous'] = draft.previous
    if draft.adjust and not changed:
        info['adjust'] = [item for item in draft.adjust if still_valid(scene, item)]
    records = getattr(getattr(draft, 'images', None), 'records', None)
    views = {draft.view: draft.camera}
    if records and len(records) > 1:
        views = {key: v.camera for key, v in records.items()}
        info['captures'] = [dict(image=v.frame, annotated=v.annotated, projection=v.info['projection'])
                            for v in records.values()]
    return dict(v=1, surface='view3d', intent='point', intent_source='user',
                views=views, marks=marks, feedback=info)
