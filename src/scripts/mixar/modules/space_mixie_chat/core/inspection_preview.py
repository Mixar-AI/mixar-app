# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
"""Temporary inspection rig owned by the native preview job until teardown.

The source supplies read-only geometry. The private scene owns all overrides.
"""
import math

import bpy
from mathutils import Vector

from . import inspection_capture


def _world_background(world):
    """The world's Background node, found by TYPE and made when missing.

    A new world's nodes are named in the interface language when "Translate New
    Data" is on (the default): under a Chinese UI the node is `背景`, so a lookup
    by the English name finds nothing and every material inspection capture
    failed for those users.
    """
    tree = world.node_tree
    background = next((n for n in tree.nodes if n.type == 'BACKGROUND'), None)
    if background is None:
        background = tree.nodes.new('ShaderNodeBackground')
    output = next((n for n in tree.nodes if n.type == 'OUTPUT_WORLD'), None)
    if output is None:
        output = tree.nodes.new('ShaderNodeOutputWorld')
    if not any(link.from_node == background and link.to_node == output for link in tree.links):
        tree.links.new(background.outputs[0], output.inputs[0])
    return background


def shading_mode(params):
    # Legacy splat requests use the built-in material renderer.
    if params.get('engine') in {'splat', 'kiri', 'gaussian', '3dgs'}:
        return 'material'
    return str(params.get('shading', 'material'))


def validate(params):
    view = str(params.get('view', 'camera'))
    shading = shading_mode(params)
    if shading not in {'solid', 'material'}:
        raise ValueError('inspection_mode_unsupported')
    marker = None
    if view.startswith('mark:'):
        marker = bpy.data.objects.get(view[5:].strip())
        if marker is None or marker.type != 'CAMERA':
            raise ValueError('inspection_mark_unavailable')
    elif view not in {'camera', 'hero', 'top', 'front'}:
        raise ValueError('inspection_view_unsupported')
    return view, shading, marker


class Inspection:
    def __init__(self, source, scene, params, set_value):
        self.source = source
        self.scene = scene
        self.params = params
        self.set = set_value
        self.created = []
        self.metadata = {}
        self.plan = None
        self.labels = None
        self.geometry = None
        self.asynchronous = False

    def _camera(self, original=None):
        data = original.data.copy() if original else bpy.data.cameras.new('_rv_cam')
        self.created.append((bpy.data.cameras, data))
        obj = bpy.data.objects.new('_rv_cam', data)
        self.created.append((bpy.data.objects, obj))
        inspection_capture.link(self.source, self.scene, obj)
        if original:
            obj.matrix_world = original.matrix_world.copy()
        self.set(self.scene, 'camera', obj)
        return obj

    def prepare(self, context):
        p, scene, source = self.params, self.scene, self.source
        view, shading, marker = validate(p)
        self.asynchronous = self.plan is not None
        geometry, plan = self.plan or inspection_capture.prepare(context, source, p)
        self.plan = None
        hidden, shells, report, box = plan
        self.hidden = hidden
        self.layer = context.view_layer.name if context else ''
        inspection_capture.restrict(source, scene, hidden, self.created)
        focus = report is not None
        mark = marker is not None
        # Resolution updates tag the active camera. Detach the borrowed
        # camera on the masked copy before either dimension is written.
        camera = scene.camera
        if scene is not source and camera is not None:
            self.set(scene, 'camera', None)
        from .preview_settings import _apply_resolution
        _apply_resolution(scene.render, self.set, int(p.get('width', 1024)), int(p.get('height', 768)))
        self.set(scene.render, 'resolution_percentage', 100)
        auto_frame = view != 'camera' or camera is None or bool(focus or p.get('focus_point'))
        if mark:
            camera = self._camera(marker)
        elif view != 'camera' or camera is None:
            camera = self._camera()
            camera.rotation_euler = ((0, 0, 0) if view == 'top' else
                                     (math.pi / 2, 0, 0) if view == 'front' else (1.30, 0, .785))
        elif focus or p.get('focus_point'):
            # Frame a private copy, preserving all user camera animation/constraints.
            camera = self._camera(camera)
        elif scene is not source:
            self.set(scene, 'camera', camera)
        if auto_frame:
            # The rig's camera lives only in the private scene, which no viewport
            # depsgraph evaluates: keep its world matrix in step with its transform
            # by hand until the render graph evaluates it.
            camera.matrix_world = camera.matrix_basis.copy()
        center = radius = None
        if not mark:
            point = p.get('focus_point')
            if point:
                center = Vector(tuple(float(v) for v in point))
                radius = max(.0005, float(p.get('focus_radius', 12)))
            elif box is not None:
                box = tuple(Vector(point) for point in box)
                center = (box[0] + box[1]) / 2
                radius = max(.0005, (box[1] - box[0]).length / 2) * (1.2 if focus else 1)
        if center is not None and auto_frame:
            direction = (camera.matrix_world.to_3x3() @ Vector((0, 0, -1))).normalized()
            # Use Blender's actual gate: sensor fit, portrait/landscape and pixel
            # aspect all affect the narrower FOV. camera.data.angle alone clips
            # wide inspection frames vertically.
            frame = camera.data.view_frame(scene=scene)
            tangent = min(max(abs(v.x/v.z) for v in frame), max(abs(v.y/v.z) for v in frame))
            fov = 2 * math.atan(tangent)
            distance = radius / max(math.sin(fov / 2), .001) * 1.15
            camera.location = center - direction * distance
            if camera.data.type == 'ORTHO':
                half_gate = min(max(abs(v.x) for v in frame), max(abs(v.y) for v in frame))
                camera.data.ortho_scale *= radius * 1.15 / max(half_gate, 1e-9)
            camera.data.clip_start = max(.00001, (distance - radius) * .5)
            camera.data.clip_end = distance + radius * 3 + 100
        if auto_frame:
            camera.matrix_world = camera.matrix_basis.copy()
        # EEVEE's first shader compilation can hold the shared graphics context
        # and stall UI drawing even with INVOKE_DEFAULT. Cycles' render job does
        # its material work off the UI thread, on the user's configured device.
        engine = 'BLENDER_WORKBENCH' if shading == 'solid' else 'CYCLES'
        if scene.render.engine != engine:
            # Every engine assignment, even of the same value, runs Blender's
            # engine-changed update (viewport resets, node-tree updates).
            self.set(scene.render, 'engine', engine)
        if shading == 'solid':
            # A workspace may have no world. Transparent Workbench pixels
            # otherwise become black when the model's JPEG drops alpha.
            world = bpy.data.worlds.new('_rv_solid')
            self.created.append((bpy.data.worlds, world))
            world.color = (.32, .32, .32)
            self.set(scene, 'world', world)
            self.set(scene.render, 'film_transparent', False)
            self.set(scene.display.shading, 'color_type', 'MATERIAL')
            self.set(scene.display, 'render_aa', '5')
        else:
            self.set(scene.cycles, 'samples', 8)
            self.set(scene.cycles, 'use_denoising', True)
            world = bpy.data.worlds.new('_rv_world')
            self.created.append((bpy.data.worlds, world))
            world.use_nodes = True
            background = _world_background(world)
            background.inputs[0].default_value = (.8, .8, .8, 1)
            background.inputs[1].default_value = .6
            self.set(scene, 'world', world)
            light = bpy.data.lights.new('_rv_sun', 'SUN')
            self.created.append((bpy.data.lights, light))
            light.energy = 4
            obj = bpy.data.objects.new('_rv_sun', light)
            self.created.append((bpy.data.objects, obj))
            inspection_capture.link(source, scene, obj)
            obj.rotation_euler = (math.radians(52), math.radians(8), math.radians(40))
        if scene is not source:
            from .render_scene import remember_rig
            remember_rig(scene, self.created)
        self.geometry = geometry
        self.metadata = {'success': True, 'hidden_shells': shells,
                         'focus': report, 'objects': [], 'capture_method': 'native_async',
                         'mark_camera_used': mark, 'capture_attempts': ['native_async'],
                         'engine': engine, 'object_id_palette': []}

    def faces(self):
        return inspection_capture.faces(self.source, self.hidden, self.layer)

    def project(self):
        if self.labels is None:
            self.labels = inspection_capture.labels(self.geometry, self.scene, self.asynchronous)
            self.geometry = None

    def finish(self, result):
        if result.get('status') == 'done':
            self.project()
            result.update(self.metadata)
            result['engine'] = result['render']['engine']
            result['objects'] = self.labels if isinstance(self.labels, list) else self.labels.result()
            result.update(image_base64=result.pop('image_url').split(',', 1)[1],
                          image_mime='image/png', width=result['render']['width'],
                          height=result['render']['height'])
        else:
            result['success'] = False
            result.setdefault('error', 'inspection_preview_' + result.get('status', 'failed'))

    def pending(self):
        # Undo must settle synchronously even between render_complete and
        # the first main-thread opportunity to read the render camera.
        if self.labels is None:
            return self.asynchronous
        return not isinstance(self.labels, list) and not self.labels.done()

    def cleanup(self):
        if self.labels is not None and self.pending():
            self.labels.cancel()
        for collection, item in reversed(self.created):
            try:
                collection.remove(item, do_unlink=True)
            except (ReferenceError, RuntimeError):
                pass
        self.created.clear()
