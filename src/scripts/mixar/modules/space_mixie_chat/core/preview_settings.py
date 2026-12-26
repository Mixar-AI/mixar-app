# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Preview settings shared by the native render job and the worker."""
# The preview cap: a call that names no size keeps the scene's aspect scaled
# under this. A call that DOES name one is a final render and gets the size it
# asked for, up to FINAL_MAX_EDGE_PX.
MAX_EDGE_PX = 768
FINAL_MAX_EDGE_PX = 1920
CYCLES_SAMPLE_CAP = 32
# An explicitly requested Cycles final is the one render the user asked to be
# slow; it still may not run away, so the scene's own samples are capped here.
CYCLES_FINAL_SAMPLE_CAP = 128
EEVEE_SAMPLE_CAP = 16
# Maximum compression can stall save_render on the UI thread for seconds.
PNG_COMPRESSION = 15
_EEVEE_ENGINES = ("BLENDER_EEVEE", "BLENDER_EEVEE_NEXT")
_ENGINE_REQUESTS = {"auto": ("CYCLES",), "eevee": _EEVEE_ENGINES, "cycles": ("CYCLES",)}


def _render_info(scene) -> dict:
    """Engine / device / samples / size the job runs with (plain values only)."""
    render = scene.render
    engine = str(render.engine)
    info = {"engine": engine, "device": "engine_default", "samples": None,
            "width": int(render.resolution_x), "height": int(render.resolution_y),
            "elapsed_seconds": None}
    if engine == "CYCLES":
        info["device"] = str(getattr(scene.cycles, "device", "CPU"))
        info["samples"] = int(getattr(scene.cycles, "samples", 0))
    elif engine in _EEVEE_ENGINES:
        samples = getattr(getattr(scene, "eevee", None), "taa_render_samples", None)
        info["samples"] = int(samples) if samples is not None else None
    return info


def _engine_id(scene, requested):
    """The engine id to render with, or None to leave the scene's own alone.

    Auto uses bounded Cycles to avoid EEVEE's first-use graphics-context stall.
    Cycles is dynamically registered: RNA's static enum_items omits it, so its
    add-on's ``scene.cycles`` settings stand in for availability. With the
    add-on disabled the scene keeps its own engine rather than failing the job.
    Only EEVEE's historical id variants are selected from the static list.
    """
    candidates = _ENGINE_REQUESTS.get(str(requested or "").strip().lower())
    if not candidates:
        return None
    if candidates == ("CYCLES",):
        return "CYCLES" if hasattr(scene, "cycles") else None
    try:
        available = {str(item.identifier) for item in
                     scene.render.bl_rna.properties["engine"].enum_items}
    except Exception:
        available = set()
    for candidate in candidates:
        if not available or candidate in available:
            return candidate
    return None


def resolution(render, width, height):
    if width > 0 and height > 0:
        cap = FINAL_MAX_EDGE_PX
    else:
        cap = MAX_EDGE_PX
        width, height = render.resolution_x, render.resolution_y
    scale = min(1.0, cap / max(width, height, 1))
    return max(1, round(width * scale)), max(1, round(height * scale))


def _apply_resolution(render, set_value, width, height):
    width, height = resolution(render, width, height)
    set_value(render, "resolution_x", width)
    set_value(render, "resolution_y", height)


def _downgrade_over_budget(scene, set_value, max_faces):
    """Swap Cycles for EEVEE when the scene is too big for this machine.

    Per-object material links can defeat instancing. Replicated meshes and
    BVHs exhausted host memory during Cycles setup. EEVEE draws the
    same scene using real instances.

    So an over-budget final is DOWNGRADED, never refused and never allowed to
    crash the app. ``max_faces`` is the budget the backend derived from this
    machine's RAM; 0 (an older backend) means no limit. The engine read here is
    the one the JOB will actually use, because ``_apply_settings`` has already
    applied the call's own engine. Returns the disclosure dict, or None when
    nothing was changed.
    """
    from mixar.modules.common.render_coordinator.core.geometry_budget import downgrade_over_budget
    return downgrade_over_budget(scene, set_value, max_faces,
                                 _engine_id(scene, "eevee") or _EEVEE_ENGINES[0])


def _apply_settings(render_device, scene, set_value, width=0, height=0, engine="", max_faces=0, inspection=None,
                    use_gpu=None):
    render = scene.render
    wanted = _engine_id(scene, engine)
    if wanted is not None and str(render.engine) != wanted:
        set_value(render, "engine", wanted)
    # AFTER the call's own engine: the budget judges what this job will really
    # render with, so a scene the CALL turned into a Cycles render is downgraded
    # too — and the caps below then read the downgraded engine.
    downgraded = None
    if inspection is None:
        downgraded = _downgrade_over_budget(scene, set_value, max_faces)
        _apply_resolution(render, set_value, int(width or 0), int(height or 0))
        set_value(render, "resolution_percentage", 100)
    elif max_faces > 0 and render.engine == 'CYCLES':
        faces = inspection.faces()
        if faces > max_faces:
            set_value(render, "engine", 'BLENDER_WORKBENCH')
            downgraded = {'from': 'CYCLES', 'to': 'BLENDER_WORKBENCH',
                          'reason': f'{faces} unique faces over the {max_faces}-face budget for this machine'}
    # media_type BEFORE file_format: on Blender 5 a scene whose output is video
    # (FFMPEG) rejects PNG outright.
    if getattr(render.image_settings, "media_type", "IMAGE") != "IMAGE":
        set_value(render.image_settings, "media_type", "IMAGE")
    if render.image_settings.file_format != "PNG":
        set_value(render.image_settings, "file_format", "PNG")
    if inspection is not None and render.image_settings.compression != PNG_COMPRESSION:
        set_value(render.image_settings, "compression", PNG_COMPRESSION)
    engine_id = str(render.engine)
    if engine_id == "CYCLES":
        cap = (CYCLES_FINAL_SAMPLE_CAP if str(engine).strip().lower() == "cycles"
               else CYCLES_SAMPLE_CAP)
        set_value(scene.cycles, "samples", min(scene.cycles.samples, cap))
        if str(engine).strip().lower() == "auto":
            set_value(scene.cycles, "use_denoising", True)
        # The device is the user's preference, enabled once at startup; here it
        # is a per-job setting like any other, restored on every exit path.
        # A worker process is told the app's decision (``use_gpu``): the user may
        # have changed the preference this session without saving it.
        gpu = (render_device.use_gpu() if use_gpu is None
               else bool(use_gpu) and render_device.gpu_enabled())
        # The private scene can inherit GPU from startup or a saved file.
        # An explicit CPU choice must override that value for this job too.
        set_value(scene.cycles, "device", "GPU" if gpu else "CPU")
        if gpu:
            # CPU OpenImageDenoise crashed during GPU renders. Keep denoising on the GPU.
            if hasattr(scene.cycles, "denoising_use_gpu"):
                set_value(scene.cycles, "denoising_use_gpu", True)
    elif engine_id in _EEVEE_ENGINES:
        eevee = getattr(scene, "eevee", None)
        samples = getattr(eevee, "taa_render_samples", None)
        if samples is not None:
            set_value(eevee, "taa_render_samples", min(samples, EEVEE_SAMPLE_CAP))
    return downgraded


def _configure(render_device, context, source, scene, set_value, job, width=0, height=0, engine="",
               max_faces=0, inspection=None, use_gpu=None) -> dict:
    """Give ``scene`` the job's look: the inspection rig (its world, sun, camera
    and engine) or the call's engine, then size, samples, device and the
    geometry budget. Shared by the native job and the worker process, so both
    render the same picture. Returns the render info the reply carries.
    ``job['inspection']`` is set before the rig is built, so a failure part-way
    still cleans up what it created."""
    if inspection is not None:
        from .inspection_preview import Inspection
        if 'plan' in job:
            max_faces = 0  # Already checked on the source before creating the copy.
            if job.get('downgrade'):
                inspection = dict(inspection, shading='solid', engine='')
        job['inspection'] = Inspection(source, scene, inspection, set_value)
        if 'plan' in job:
            job['inspection'].plan = job.pop('plan')
        job['inspection'].prepare(context)
        engine = ''  # The inspection rig already chose its shading engine.
    downgraded = _apply_settings(render_device, scene, set_value, width, height, engine, max_faces,
                                job.get('inspection'), use_gpu=use_gpu)
    if inspection is not None and downgraded:
        set_value(scene.display.shading, 'color_type', 'MATERIAL')
    downgraded = job.get('downgrade') or downgraded
    if inspection is not None and downgraded:
        job['inspection'].metadata['warning'] = (
            'The capture exceeds the material-preview memory budget. This is a solid '
            'structural preview. Material nodes were not evaluated. Reduce the resolution '
            'or unique geometry before judging materials.')
    info = _render_info(scene)
    if downgraded:
        # Rides the render info the backend already forwards, so the model
        # discloses that it did not get the engine it asked for.
        info["engine_downgraded"] = downgraded
    return info
