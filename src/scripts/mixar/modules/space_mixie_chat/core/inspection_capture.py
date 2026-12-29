# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
"""Main-thread boundary for inspection data. Only owned buffers leave this module."""

from concurrent.futures import ThreadPoolExecutor
from functools import cache
from types import BuiltinFunctionType

import bpy
import numpy as np

from .inspection_bounds import Geometry, transform, GEOMETRY, HIDDEN, HELPER, MESH

_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="inspection")
_GEOMETRY = {'MESH', 'CURVE', 'SURFACE', 'FONT', 'META', 'VOLUME', 'POINTCLOUD',
             'CURVES', 'GREASEPENCIL', 'GPENCIL'}


def shutdown():
    # A cancelled job can still own a running plan or projection. Both use
    # detached buffers and neither requires a main-loop callback to finish.
    _pool.shutdown(wait=True, cancel_futures=True)


def _native():
    fn = getattr(bpy.app.timers, '_mixar_inspection', None)
    return fn if isinstance(fn, BuiltinFunctionType) else None


def _bulk(objects, key, shape):
    data = np.empty((len(objects), *shape), dtype='f')
    if data.size:
        objects.foreach_get(key, data.ravel())
    return data


def _instance_corners(context, owners):
    if not owners:
        return b''
    result = bytearray()
    for item in context.evaluated_depsgraph_get().object_instances:
        if not item.is_instance or item.parent is None or not item.show_self:
            continue
        owner = item.parent.original
        if owner not in owners or item.object.type in {'EMPTY', 'CAMERA', 'LIGHT'}:
            continue
        points = transform(np.asarray(item.matrix_world, dtype='f').T,
                           np.asarray(item.object.bound_box, dtype='f'))
        result.extend(np.uint32(owner.session_uid).tobytes())
        result.extend(points.tobytes())
    return bytes(result)


def capture(context, source):
    # BKE_scene_graph_evaluated_ensure returns immediately for a clean graph.
    # Flush before reading even the first matrix, including non-instanced scenes.
    context.evaluated_depsgraph_get()
    native = _native()
    if native:
        return native('capture', source.session_uid)
    # Stock Blender exposes bulk bounds and matrices but no bulk base visibility.
    objects = bpy.data.objects
    order, owners = [], set()
    for obj in source.objects:
        visible = obj.visible_get()
        order.append((obj.session_uid, visible))
        if visible and obj.instance_type == 'COLLECTION':
            owners.add(obj)
    instances = _instance_corners(context, owners)
    rows, names, geometry = [], [], []
    for obj in objects:
        flags = ((MESH if obj.type == 'MESH' else 0) |
                 (GEOMETRY if obj.type in _GEOMETRY else 0) |
                 (HELPER if obj.type in {'LIGHT', 'CAMERA'} else 0) |
                 (HIDDEN if obj.hide_render else 0))
        rows.append((obj.session_uid, obj.parent.session_uid if obj.parent else 0, flags))
        names.append(obj.name)
        geometry.append(bool(flags & GEOMETRY))
    points = transform(_bulk(objects, 'matrix_world', (4, 4)), _bulk(objects, 'bound_box', (8, 3)))
    return (np.asarray(rows, '=u4').tobytes(),
            ('\0'.join(names) + '\0').encode('utf8', 'surrogateescape'),
            points[geometry].tobytes(), np.asarray(order, '=u4').tobytes(), instances)


def faces(source, hidden, layer):
    """Apply the capture mask before testing for shared mesh data."""
    native = _native()
    if native:
        return native('faces', source.session_uid, (hidden, layer))
    from mixar.modules.common.agent_execution.scene_cost import breaks_instancing

    omitted = set(np.frombuffer(hidden, '=u4').tolist())
    shared, total = set(), 0
    for obj in getattr(source, 'objects', ()):
        if obj.type != 'MESH' or obj.session_uid in omitted or getattr(obj, 'hide_render', False):
            continue
        if not breaks_instancing(obj):
            key = getattr(obj.data, 'name_full', obj.data.name)
            if key in shared:
                continue
            shared.add(key)
        total += len(obj.data.polygons)
    return total


def samples(source, candidates):
    native = _native()
    if native:
        return native('samples', source.session_uid, candidates)
    ids = set(np.frombuffer(candidates, '=u4').tolist())
    result = bytearray()
    for obj in bpy.data.objects:
        if obj.session_uid in ids:
            vertices = obj.data.vertices
            matrix = obj.matrix_world
            for i in range(0, len(vertices), max(1, len(vertices)//80)):
                result.extend(np.uint32(obj.session_uid).tobytes())
                result.extend(np.asarray(matrix @ vertices[i].co, dtype='f').tobytes())
    return bytes(result)


def _index(data, params):
    geometry = Geometry(data)
    candidates = geometry.candidates() if params.get('hide_shells') else None
    if candidates:
        return geometry, candidates, None
    return geometry, None, geometry.plan(params)


def prepare(context, source, params):
    geometry, candidates, plan = _index(capture(context, source), params)
    if candidates:
        plan = geometry.plan(params, samples(source, candidates))
    return geometry, plan


def stages(context, source, params):
    """Yield futures to the main-loop driver. Never retain a live iterator."""
    geometry, candidates, plan = yield _pool.submit(_index, capture(context, source), params)
    if candidates:
        plan = yield _pool.submit(geometry.plan, params, samples(source, candidates))
    return geometry, plan


def labels(geometry, scene, asynchronous):
    native = _native()
    snapshot = native('camera', scene.session_uid) if native else None
    if snapshot:
        from mathutils import Matrix
        world, frame, ortho = snapshot
        matrix = Matrix(np.frombuffer(world, '=f4').reshape(4, 4).T.tolist())
        frame = np.frombuffer(frame, '=f4').reshape(4, 3)[:3]
    else:
        camera = scene.camera
        matrix = camera.matrix_world
        frame = np.array(camera.data.view_frame(scene=scene)[:3], 'f')
        ortho = camera.data.type == 'ORTHO'
    gate = np.array(matrix.normalized().inverted(), 'f').T, frame, bool(ortho)
    args = gate, scene.render.resolution_x, scene.render.resolution_y
    if asynchronous:
        return _pool.submit(geometry.project, *args)
    return geometry.project(*args)


def restrict(source, scene, hidden, created):
    native = _native()
    if native and scene != source:
        native('mask', scene.session_uid, hidden)
        return
    if not hidden:
        return
    ids = set(np.frombuffer(hidden, '=u4').tolist())
    if scene == source:
        if not bpy.app.background:
            raise RuntimeError('Expected an isolated inspection')
        # Only the disposable worker document owns these objects. One RNA
        # update also restricts their appearances in collection instances.
        mask = np.fromiter((obj.hide_render or obj.session_uid in ids for obj in scene.objects), bool)
        scene.objects.foreach_set('hide_render', mask)
        return
    # Stock Blender has no render mask. Mirror only affected branches on
    # the copy and preserve the layer overrides on the replacement links.
    @cache
    def filtered(collection):
        children = [(child, filtered(child)) for child in collection.children]
        omitted = [obj for obj in collection.objects if obj.session_uid in ids]
        if not omitted and all(a == b for a, b in children):
            return collection
        copy = collection if collection == scene.collection else collection.copy()
        if copy != collection:
            created.append((bpy.data.collections, copy))
        for obj in omitted:
            copy.objects.unlink(obj)
        for old, new in children:
            if old != new:
                copy.children.unlink(old)
                copy.children.link(new)
                replacements[new] = old
        return copy

    def walk(layer, path=()):
        for child in layer.children:
            key = path + (replacements.get(child.collection, child.collection),)
            yield key, child
            yield from walk(child, key)

    replacements = {}
    filtered(scene.collection)
    for original, layer in zip(source.view_layers, scene.view_layers):
        originals = dict(walk(original.layer_collection))
        for key, child in list(walk(layer.layer_collection)):
            for attr in ('exclude', 'holdout', 'indirect_only'):
                value = getattr(originals[key], attr)
                if getattr(child, attr) != value:
                    setattr(child, attr, value)


def link(source, scene, obj):
    native = _native()
    if native and scene != source:
        native('link', scene.session_uid, obj)
    else:
        scene.collection.objects.link(obj)
