# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
"""Advance detached inspection preparation under the preview reservation."""
import platform
import time

import bpy

from mixar.modules.common.render_coordinator import core as render_slot

from . import inspection_capture, render_device

_DEFAULT_MEMORY = 16 * 1024**3
_BYTES_PER_FACE = 130


def large(bpy, inspection):
    # Check the file, not just the scene. A worker save includes every tab.
    if inspection is None:
        return False
    native = inspection_capture._native()
    return native('at_least', 2048) if native else len(bpy.data.objects) >= 2048


def begin(context, key, source, session, args, revision, resume):
    from .inspection_preview import validate
    validate(args['inspection'])
    token = render_slot.acquire('agent-preview:' + key)
    if token is None:
        return None
    try:
        job = dict(key=key, scene=source, scene_session=session, args=args, render={},
                   revision=revision, reservation=token, started_at=time.monotonic(),
                   frame=source.frame_current, subframe=getattr(source, 'frame_subframe', 0.0),
                   view_layer=context.view_layer.name, preparing=True, finishing=False)
        job['stages'] = inspection_capture.stages(context, source, args['inspection'])
        job['future'] = next(job['stages'])
        bpy.app.timers.register(lambda: resume(job), first_interval=.01)
    except Exception:
        render_slot.release(token)
        raise
    return job


def _device_memory(gpu, host):
    """Available bytes for Cycles and Workbench, respectively, when known."""
    if platform.system() == 'Darwin' and platform.machine() == 'arm64':
        return host, host  # Apple silicon uses a shared pool.
    native = inspection_capture._native()
    display = native('gpu_memory', 0) if native else None
    if not gpu:
        return host, display
    # The display GPU may not be the Cycles device. Never assign its
    # available memory to a different card or to a multi-device render.
    return (display if display is not None and render_device.uses_display_gpu() else None,
            display)


def _preflight(source, args, hidden, layer):
    """Compare each renderer's estimate with its own memory pool."""
    from mixar.modules.common.render_worker.memory import readings
    from .inspection_preview import shading_mode
    from .preview_settings import resolution

    params = args['inspection']
    material = shading_mode(params) == 'material'
    width, height = resolution(source.render, int(params.get('width', 1024)),
                               int(params.get('height', 768)))
    pixels = max(width, 4) * max(height, 4)
    # Even GPU renders return a float RGBA result in host memory.
    _, host = readings()
    if host is not None and pixels * 16 > host:
        raise MemoryError
    cycles, solid = _device_memory(material and render_device.use_gpu(), host)
    if not material and solid is None:
        return None
    faces = inspection_capture.faces(source, hidden, layer)
    if material:
        # Keep the backend's 3x geometry headroom and allow for float
        # render passes and denoising alongside the geometry.
        available = _DEFAULT_MEMORY if cycles is None else cycles
        limit = (available - pixels * 64) // (3 * _BYTES_PER_FACE)
        if args.get('max_faces', 0) > 0:
            limit = min(limit, args['max_faces'])
        if faces <= limit:
            return None
    # Workbench uses shared draw buffers and no Cycles BVH. Check its
    # cheaper estimate only if we would actually run it.
    if solid is not None and (faces + pixels) * 32 > solid:
        raise MemoryError
    if material:
        return {'from': 'CYCLES', 'to': 'BLENDER_WORKBENCH',
                'reason': f'{faces} unique faces and {pixels} pixels exceed the Cycles budget'}
    return None


def cancelled(job):
    return dict(job_id=job['key'], scene_session=job['scene_session'], status='cancelled',
                success=False, error='inspection_preview_cancelled')


def failure(key, session, exc):
    if isinstance(exc, ReferenceError):
        code = 'scene_unavailable'
    elif isinstance(exc, MemoryError):
        code = 'inspection_insufficient_memory'
    elif str(exc) in {'inspection_focus_not_found', 'inspection_mode_unsupported',
                      'inspection_view_unsupported', 'inspection_mark_unavailable'}:
        code = str(exc)
    else:
        code = 'async_render_unavailable'
    return dict(job_id=key, scene_session=session, status='failed', success=False, error=code)


def advance(job, window, start_native):
    """Advance only while safe to read Main. A deferred call cannot return busy."""
    def terminal(status, **fields):
        return dict(job_id=job['key'], status=status, scene_session=job['scene_session'],
                    success=False, **fields)

    if job.get("cancel_requested"):
        return cancelled(job)
    future = job['future']
    if not future.done():
        return None
    try:
        # Leave the generator suspended, including before a second sampling pass.
        if render_slot.native_render_kind() is not None:
            return None
        try:
            job['future'] = job['stages'].send(future.result())
            return None
        except StopIteration as ready:
            plan = ready.value
        win = window()
        if win is None:
            return terminal('failed', error='camera_and_window_required')
        source = job['scene']
        job['downgrade'] = _preflight(source, job['args'], plan[1][0], job['view_layer'])
        return start_native(bpy.context, job['key'], source, job['scene_session'], win,
                            plan=plan, prepared=job, **job['args'])
    except Exception as exc:
        return failure(job['key'], job['scene_session'], exc)


def restore_frame(scene, prepared):
    # Playback can advance while the detached plan is being computed. Never
    # call frame_set here: the render job evaluates the copy at this time.
    if scene.frame_current != prepared['frame']:
        scene.frame_current = prepared['frame']
    if getattr(scene, 'frame_subframe', 0.0) != prepared['subframe']:
        scene.frame_subframe = prepared['subframe']


def private_context(context, scene, layer_name):
    layer = scene.view_layers.get(layer_name) or scene.view_layers[0]
    return context.temp_override(scene=scene, view_layer=layer)


def set_render_pass(context, scene, layer_name, owner, name, value):
    # Cycles' update_render_passes callback takes its layer from context,
    # even when assigning the current value on another scene's settings.
    if getattr(owner, name) != value:
        with private_context(context, scene, layer_name):
            setattr(owner, name, value)


def _release_route_pin(source, scene) -> bool:
    """Release a routed window before invoke only when both frames match."""
    if scene is source:
        return False
    try:
        from . import main_thread_routing as routing
    except ImportError:
        return False
    target = routing.pin_restore_target()
    if target is None or target.frame_current != source.frame_current:
        return False
    return routing.release_pin("native_render")


def invoke(bpy, win, scene, layer_name):
    """No scene= operator argument: Blender would copy the displayed frame.

    The private scene and its own layer are context overrides only. The Mixar
    operator bridge skips the redundant viewport evaluation for a masked render.
    """
    with bpy.context.temp_override(window=win):
        with private_context(bpy.context, scene, layer_name):
            if bpy.context.scene != scene:
                raise RuntimeError('scene_unavailable')
            return bpy.ops.render.render("INVOKE_DEFAULT", write_still=False)


def abandon(job):
    job['future'].cancel()
    job['stages'].close()
    render_slot.release(job['reservation'])
