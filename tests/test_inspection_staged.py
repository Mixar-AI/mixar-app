# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
"""Real staging, detached planning, native start and poll, with RNA at the boundary."""
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from test_async_preview import KEY, preview, _pixels
from test_inspection_geometry import snapshot
from test_preview_private_scene import isolated
from test_preview_deferral import deferral, _fake_client, _req, KEY as DEFERRED_KEY
from mixar.modules.common.render_worker import memory


@pytest.fixture
def staged(preview, isolated, monkeypatch):
    fake = preview.bpy
    ctx, source = fake.context, fake.context.scene
    source.name, source.frame_current, source.session_uid = 'Agent', 17, 42
    source.view_layers = isolated.create(source, inspection=True).view_layers
    isolated.created.clear()
    ctx.view_layer = source.view_layers[1]
    shown = NS(name='User', frame_current=17)
    writes, calls = [], []

    class Window:
        screen = NS(is_temporary=False)
        width = height = 500
        view_layer = NS(name='Other')

        @property
        def scene(self):
            return shown

        @scene.setter
        def scene(self, value):
            writes.append(value)

    win = ctx.window = Window()
    ctx.window_manager.windows = [win]
    fake.data.objects = range(2048)

    @contextmanager
    def override(**kw):
        previous = ctx.scene, ctx.view_layer
        ctx.scene = kw.get('scene', win.scene)
        ctx.view_layer = kw.get('view_layer', win.view_layer)
        try:
            yield
        finally:
            ctx.scene, ctx.view_layer = previous

    ctx.temp_override.side_effect = override
    stage = preview.inspection_job
    monkeypatch.setattr(stage, 'bpy', fake)
    monkeypatch.setattr(memory, 'readings', lambda: (1 << 30, 8 << 30))
    monkeypatch.setattr(stage.inspection_capture, 'capture', lambda *_: snapshot(3))
    create = isolated.create

    def copy(scene, *, inspection):
        private = create(scene, inspection=inspection)
        private.render.image_settings.compression = scene.render.image_settings.compression
        private.frame_current = scene.frame_current
        private.render.engine = 'CYCLES'
        private.render.use_single_layer = True
        return private

    isolated.create = copy

    class Rig:
        def __init__(self, source, scene, params, set_value):
            self.scene, self.metadata, self.params = scene, {}, params
            self.set = set_value

        def prepare(self, context):
            assert self.plan[1][2]['objects'][0]['name'] == 'obj1'
            if self.params.get('shading') == 'solid':
                self.scene.render.engine = 'BLENDER_WORKBENCH'
            else:
                self.set(self.scene.cycles, 'use_denoising', True)

        def cleanup(self):
            pass

        def finish(self, result):
            pass

    from mixar.modules.space_mixie_chat.core import inspection_preview
    monkeypatch.setattr(inspection_preview, 'Inspection', Rig)

    def render(mode, **kw):
        # Blender's screen_render_single_layer_set copies the context frame.
        target = isolated.created[-1][0] if 'scene' in kw else ctx.scene
        calls.append((target.name, ctx.scene.frame_current, kw.get('layer', ctx.view_layer.name)))
        return {'RUNNING_MODAL'}

    fake.ops.render.render.side_effect = render

    def start(max_faces=0):
        result = preview.start(ctx, KEY, inspection={'focus_objects': ['obj1']}, max_faces=max_faces)
        assert result['status'] == 'running'
        job = preview._job
        job['future'].result(timeout=5)
        ctx.scene, ctx.view_layer = shown, win.view_layer
        return fake.app.timers.register.call_args.args[0]

    return NS(start=start, shown=shown, writes=writes, calls=calls, scenes=isolated, source=source)


@pytest.mark.parametrize('frame', [17, 92])
def test_hidden_tab_uses_its_frame_and_layer_without_window_writes(preview, staged, frame):
    staged.shown.frame_current = frame
    assert staged.start()() is None
    assert staged.writes == []
    assert staged.calls == [('~Mixar agent render', 17, 'ViewLayer')]
    _pixels(preview)
    preview._finish(KEY, True)
    assert preview.poll(KEY)['status'] == 'done'


def test_png_readback_does_not_write_rna_at_completion(preview, staged):
    staged.source.render.image_settings.compression = 87
    assert staged.start()() is None
    private = staged.scenes.created[-1][0]
    settings = private.render.image_settings
    assert (settings.file_format, settings.compression) == ('PNG', 15)
    assert staged.source.render.image_settings.compression == 87

    # Even writing the current value triggers RNA's update callbacks.
    class ReadOnly:
        __slots__ = ()
        file_format, compression = settings.file_format, settings.compression

    private.render.image_settings = ReadOnly()
    _pixels(preview)
    preview._finish(KEY, True)
    assert preview.poll(KEY)['status'] == 'done'


@pytest.mark.parametrize('unchanged', [False, True])
def test_cycles_pass_callbacks_only_see_private_layer(preview, staged, monkeypatch, unchanged):
    ctx = preview.bpy.context
    monkeypatch.setattr(preview.render_device, 'use_gpu', lambda: False)
    advance = staged.start()
    create = staged.scenes.create
    callbacks = []

    class Cycles:
        samples = 64
        device = 'CPU' if unchanged else 'GPU'
        use_denoising = unchanged

        def __setattr__(self, name, value):
            if name in {'device', 'use_denoising'}:
                callbacks.append((name, ctx.scene, ctx.view_layer))
            super().__setattr__(name, value)

    def copy(*args, **kwargs):
        private = create(*args, **kwargs)
        private.cycles = Cycles()
        return private

    staged.scenes.create = copy
    assert advance() is None
    private = staged.scenes.created[-1][0]
    assert [name for name, *_ in callbacks] == ([] if unchanged else ['use_denoising', 'device'])
    assert all(scene is private and layer is private.view_layers[1] for _, scene, layer in callbacks)
    assert ctx.scene is staged.shown and ctx.view_layer is ctx.window.view_layer
    assert not staged.writes
    preview._finish(KEY, False)


def test_preparation_does_not_consume_native_lost_grace(preview, staged):
    advance = staged.start()
    preview._job['started_at'] -= 10
    assert advance() is None
    assert preview.poll(KEY)['status'] == 'running'
    assert not staged.scenes.removed
    preview._job['started_at'] -= 5
    # WM_jobs_has_running includes suspended jobs.
    preview.bpy.app.is_job_running.return_value = True
    assert preview.poll(KEY)['status'] == 'running'
    preview.bpy.app.is_job_running.return_value = False
    assert preview.poll(KEY)['status'] == 'lost'
    assert preview.poll(KEY)['render']['elapsed_seconds'] >= 10


def test_late_contention_waits_without_publishing_busy(preview, staged):
    advance = staged.start()
    preview.bpy.app.is_job_running.return_value = True
    for _ in range(2):
        assert advance() > 0
        assert preview.poll(KEY)['status'] == 'running'
        assert not staged.scenes.created and KEY not in preview._records
    preview.bpy.app.is_job_running.return_value = False
    assert advance() is None and len(staged.calls) == 1
    preview._finish(KEY, False)


def test_insufficient_frame_memory_stops_before_private_copy(preview, staged, monkeypatch):
    advance = staged.start()
    monkeypatch.setattr(memory, 'readings', lambda: (1 << 30, 1024))
    assert advance() is None
    assert not staged.calls and not staged.scenes.created
    assert preview.poll(KEY)['error'] == 'inspection_insufficient_memory'
    assert not preview.render_slot.busy()


@pytest.mark.parametrize('max_faces,faces', [
    (100, 101), (0, 100_000_000), (40_000_000, 25_000_000),
])
def test_face_limit_selects_solid_before_rig_and_invoke(preview, staged, monkeypatch, max_faces, faces):
    measured = []

    def cost(scene, hidden, layer):
        assert len(hidden) == 8 and layer == 'ViewLayer'
        assert not staged.scenes.created
        measured.append(scene.name)
        return faces

    monkeypatch.setattr(preview.inspection_job.inspection_capture, 'faces', cost)
    advance = staged.start(max_faces)
    assert advance() is None
    assert measured == ['Agent']
    assert preview.poll(KEY)['render']['engine_downgraded']['to'] == 'BLENDER_WORKBENCH'
    assert staged.calls
    preview._finish(KEY, False)


def test_timeout_withdraws_preparation_waiting_for_a_slot(deferral, monkeypatch):
    _fake_client(monkeypatch)
    job = dict(key=DEFERRED_KEY, preparing=True)
    monkeypatch.setattr(deferral.preview_render, "_job", job)
    deferral.defer_response(_req(), DEFERRED_KEY)
    deferral._pending["started"] -= deferral.PREVIEW_DEFERRED_MAX_S + 1
    assert deferral._tick() is None
    assert job["cancel_requested"]


def test_playback_advancing_after_capture_does_not_change_render_frame(preview, staged):
    advance = staged.start()
    staged.source.frame_current = 18
    assert advance() is None
    assert staged.calls == [('~Mixar agent render', 17, 'ViewLayer')]
    assert staged.source.frame_current == 18 and not staged.writes
    preview._finish(KEY, False)


def test_render_probe_includes_jobs_suspended_by_wm():
    root = Path(__file__).resolve().parents[1] / 'src/source/blender'
    app = (root / 'python/intern/bpy_app.cc').read_text()
    jobs = (root / 'windowmanager/intern/wm_jobs.cc').read_text()
    assert 'WM_jobs_has_running(wm, nullptr' in app.split('static PyObject *bpy_app_is_job_running(')[1]
    assert 'job.running || job.suspended' in jobs.split('bool WM_jobs_has_running(')[1]


def test_native_capture_ensures_evaluation_before_reading_any_bounds(monkeypatch):
    from mixar.modules.space_mixie_chat.core import inspection_capture

    calls = []
    context = NS(evaluated_depsgraph_get=lambda: calls.append('evaluated'))
    monkeypatch.setattr(inspection_capture, '_native', lambda: lambda mode, uid: calls.append((mode, uid)))
    inspection_capture.capture(context, NS(session_uid=123))
    assert calls == ['evaluated', ('capture', 123)]


def test_preparation_refuses_writes_without_blocking_its_own_invoke(preview, staged):
    from mixar.modules.space_mixie_chat.core import render_gate
    advance = staged.start()
    assert preview.render_slot.native_render_kind() is None
    for _ in range(3):
        refusal = render_gate.refusal('execute_bpy_script')
        assert refusal and refusal['error_type'] == 'render_in_progress'
        assert refusal['render_kind'] == 'preview'
        assert render_gate.refusal('list_scene_meshes') is None
    assert advance() is None and len(staged.calls) == 1
    preview._finish(KEY, False)
    assert render_gate.refusal('execute_bpy_script') is None


@pytest.mark.parametrize('via_undo', [False, True])
def test_preparation_cancel_code(preview, staged, via_undo):
    advance = staged.start()
    if via_undo:
        preview._before_undo()
    else:
        preview._job['cancel_requested'] = True
        advance()
    result = preview.poll(KEY)
    assert result['status'] == 'cancelled' and result['error'] == 'inspection_preview_cancelled'
    assert result['success'] is False and not preview.render_slot.busy()


@pytest.mark.parametrize('params,code', [
    ({'view': 'invalid'}, 'inspection_view_unsupported'),
    ({'view': 'mark:missing'}, 'inspection_mark_unavailable'),
    ({'shading': 'invalid'}, 'inspection_mode_unsupported'),
    ({}, 'async_render_unavailable'),
])
def test_failed_begin_is_terminal_and_invalid_options_skip_capture(preview, staged, monkeypatch, params, code):
    calls = []

    def fail(*_):
        calls.append(1)
        raise RuntimeError('private file path')

    monkeypatch.setattr(preview.inspection_job.inspection_capture, 'capture', fail)
    first = preview.start(preview.bpy.context, KEY, inspection=params)
    assert calls == ([] if params else [1])
    assert first['error'] == code and first == preview.poll(KEY)
    assert preview.start(preview.bpy.context, KEY, inspection=params) == first
    assert not preview.render_slot.busy() and len(calls) <= 1


def test_focused_budget_skips_mask_before_deduplication(preview, staged):
    mesh = NS(polygons=range(6), name='shared')
    staged.source.objects = [
        NS(type='MESH', data=mesh, session_uid=1),
        NS(type='MESH', data=mesh, session_uid=2, material_slots=[NS(link='OBJECT')]),
        NS(type='MESH', data=NS(polygons=range(500), name='big'), session_uid=3),
        NS(type='MESH', data=mesh, session_uid=4, modifiers=[NS(show_render=True)], hide_render=True),
    ]
    assert staged.start(6)() is None
    assert 'engine_downgraded' not in preview.poll(KEY)['render']
    preview._finish(KEY, False)


@pytest.mark.parametrize('shading', ['material', 'solid'])
def test_small_capture_with_low_host_memory_runs(preview, staged, monkeypatch, shading):
    monkeypatch.setattr(memory, 'readings', lambda: (1 << 30, 128 << 20))
    advance = staged.start()
    preview._job['args']['inspection']['shading'] = shading
    assert advance() is None and staged.calls
    assert 'engine_downgraded' not in preview.poll(KEY)['render']
    preview._finish(KEY, False)


def test_material_budget_uses_render_device(preview, staged, monkeypatch):
    monkeypatch.setattr(memory, 'readings', lambda: (1 << 30, 8 << 30))
    monkeypatch.setattr(preview.render_device, 'use_gpu', lambda: True)
    monkeypatch.setattr(preview.render_device, 'gpu_enabled', lambda: True)
    monkeypatch.setattr(preview.inspection_job, '_device_memory', lambda *_: (64 << 20, 1 << 30))
    staged.source.objects = [NS(session_uid=1, type='MESH',
                                data=NS(name='large', polygons=range(500000)))]
    assert staged.start()() is None and staged.calls
    result = preview.poll(KEY)
    assert result['render']['engine_downgraded']['to'] == 'BLENDER_WORKBENCH'
    assert 'warning' in preview._job['inspection'].metadata
    preview._finish(KEY, False)


def test_gpu_available_memory_does_not_use_discrete_host_ram(preview, staged, monkeypatch):
    import platform
    monkeypatch.setattr(platform, 'system', lambda: 'Windows')
    monkeypatch.setattr(memory, 'readings', lambda: (1 << 30, 128 << 20))
    monkeypatch.setattr(preview.render_device, 'use_gpu', lambda: True)
    monkeypatch.setattr(preview.render_device, 'uses_display_gpu', lambda: True)
    staged.source.objects = [NS(session_uid=1, type='MESH',
                                data=NS(name='big', polygons=range(500000)))]
    advance = staged.start()

    def native(mode, uid, *args):
        return {'gpu_memory': 2 << 30, 'faces': 500000}[mode]

    monkeypatch.setattr(preview.inspection_job.inspection_capture, '_native', lambda: native)
    assert advance() is None
    assert preview.poll(KEY)['render']['device'] == 'GPU'
    preview._finish(KEY, False)


def test_shared_memory_estimate_allows_solid_only(preview, staged, monkeypatch):
    monkeypatch.setattr(preview.inspection_job, '_device_memory', lambda *_: (128 << 20, 128 << 20))
    staged.source.objects = [NS(session_uid=1, type='MESH',
                                data=NS(name='big', polygons=range(500000)))]
    assert staged.start()() is None and staged.calls
    assert preview.poll(KEY)['render']['engine_downgraded']['to'] == 'BLENDER_WORKBENCH'
    assert preview._job['inspection'].metadata['warning']
    preview._finish(KEY, False)


@pytest.mark.parametrize("shading", ["solid", "material"])
def test_no_safe_device_fails_before_copy(preview, staged, monkeypatch, shading):
    monkeypatch.setattr(preview.inspection_job, '_device_memory', lambda *_: (32 << 20, 32 << 20))
    staged.source.objects = [NS(session_uid=1, type='MESH',
                                data=NS(name='big', polygons=range(2_000_000)))]
    advance = staged.start()
    preview._job['args']['inspection']['shading'] = shading
    assert advance() is None
    assert not staged.calls and not staged.scenes.created
    assert preview.poll(KEY)['error'] == 'inspection_insufficient_memory'
    assert not preview.render_slot.busy()


@pytest.mark.parametrize('phase', ['preparing', 'rendering', 'projection'])
def test_exit_detaches_timers_and_joins_inspection_pool(preview, staged, monkeypatch, phase):
    import threading
    from concurrent.futures import ThreadPoolExecutor

    capture = preview.inspection_job.inspection_capture
    pool = ThreadPoolExecutor(max_workers=1)
    monkeypatch.setattr(capture, '_pool', pool)
    handlers = preview.bpy.app.handlers
    handlers.exit_pre = []
    advance = staged.start()
    if phase != 'preparing':
        assert advance() is None
        preview.bpy.app.is_job_running.return_value = phase == 'rendering'
    if phase == 'projection':
        preview._schedule(True)
        preview._job['inspection'].pending = lambda: True

    # Keep one task active until shutdown cancels the queued task. This
    # also covers detached work still running after an earlier cancellation.
    started, release = threading.Event(), threading.Event()

    def work():
        started.set()
        assert release.wait(timeout=5)
        return threading.current_thread()

    running = pool.submit(work)
    assert started.wait(timeout=5)
    queued = pool.submit(lambda: None)
    queued.add_done_callback(lambda _: release.set())
    preview._install()
    assert handlers.exit_pre == [preview._before_exit]
    handlers.exit_pre[0](True)
    assert queued.cancelled() and running.done() and not running.result().is_alive()
    assert preview._job is None and preview.render_slot._active is None
    assert not handlers.render_cancel and not handlers.render_complete
    assert advance() is None and preview._finish(KEY, True) is None
    assert not staged.scenes.removed  # A live render still owns its copy.
    preview.bpy.data.images.get.assert_not_called()
