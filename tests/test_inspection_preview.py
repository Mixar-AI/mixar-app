# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
"""Inspection rig lifetime across asynchronous render exits."""
from types import SimpleNamespace

import pytest

from test_async_preview import KEY, OTHER, preview, _pixels  # noqa: F401


@pytest.fixture
def rig(preview, monkeypatch):
    state = {'prepared': 0, 'cleaned': 0, 'fail_prepare': False, 'fail_finish': False}
    class Inspection:
        def __init__(self, source, scene, params, set_value):
            assert source is scene      # the pass-through stand-in renders the source
            self.scene, self.set = scene, set_value
        def prepare(self, context):
            state['prepared'] += 1
            self.set(self.scene, 'camera', 'temporary-camera')
            self.set(self.scene, 'world', 'temporary-world')
            if state['fail_prepare']:
                raise ValueError('inspection_focus_not_found')
        def finish(self, result):
            assert self.scene.camera == 'temporary-camera'
            assert preview.render_slot.busy()
            if state['fail_finish']:
                raise ValueError('label projection failed')
            if result.get('status') == 'done':
                result['image_base64'] = result.pop('image_url').split(',', 1)[1]
                result['focus'] = {'objects': ['watch']}
        def cleanup(self):
            assert self.scene.camera is None and self.scene.world == 'original-world'
            state['cleaned'] += 1
    from mixar.modules.space_mixie_chat.core import inspection_preview
    monkeypatch.setattr(inspection_preview, 'Inspection', Inspection)
    preview.bpy.context.scene.camera = None
    preview.bpy.context.scene.world = 'original-world'
    return state


@pytest.mark.parametrize('completed', [True, False])
def test_inspection_keeps_rig_until_native_teardown(preview, rig, completed):
    ctx=preview.bpy.context
    assert preview.start(ctx, KEY, inspection={'view':'hero'})['status']=='running'
    assert preview.start(ctx, OTHER, inspection={})['status']=='busy'
    assert rig['prepared']==1
    _pixels(preview)
    preview.bpy.app.is_job_running.return_value=True
    assert preview._finish(KEY, completed)==.1
    assert ctx.scene.camera=='temporary-camera' and rig['cleaned']==0
    preview.bpy.app.is_job_running.return_value=False
    preview._finish(KEY, completed)
    result=preview.poll(KEY)
    assert result['status']==('done' if completed else 'cancelled')
    assert ('image_base64' in result)==completed
    assert rig['cleaned']==1 and not preview.render_slot.busy()


def test_failed_preparation_rolls_back_without_starting_render(preview,rig):
    rig['fail_prepare']=True
    result=preview.start(preview.bpy.context,KEY,inspection={})
    assert result['status']=='failed' and result['error']=='inspection_focus_not_found'
    assert rig['cleaned']==1 and not preview.render_slot.busy()
    preview.bpy.ops.render.render.assert_not_called()


def test_failed_metadata_still_restores_and_releases(preview,rig):
    rig['fail_finish']=True
    preview.start(preview.bpy.context,KEY,inspection={})
    _pixels(preview)
    preview._finish(KEY,True)
    assert preview.poll(KEY)['status']=='failed'
    assert rig['cleaned']==1 and not preview.render_slot.busy()


def test_lost_native_callback_cleans_inspection(preview,rig):
    preview.start(preview.bpy.context,KEY,inspection={})
    preview._job['started_at']-=3
    assert preview.poll(KEY)['status']=='lost'
    assert rig['cleaned']==1 and not preview.render_slot.busy()


@pytest.mark.parametrize('engine', ['auto', 'cycles'])
def test_disabled_cycles_addon_keeps_the_scene_engine(preview, engine):
    scene = preview.bpy.context.scene
    scene.render.engine = 'BLENDER_EEVEE'
    del scene.cycles  # the add-on's unregister removes Scene.cycles
    result = preview.start(preview.bpy.context, KEY, engine=engine, width=800, height=600)
    assert result['status'] == 'running'
    assert scene.render.engine == 'BLENDER_EEVEE'
    _pixels(preview)
    preview._finish(KEY, True)
    assert preview.poll(KEY)['status'] == 'done'


@pytest.mark.parametrize('engine,cap', [('auto', 32), ('cycles', 128)])
def test_final_selects_dynamic_cycles_from_eevee_and_restores_settings(preview, engine, cap):
    scene = preview.bpy.context.scene
    scene.render.engine = 'BLENDER_EEVEE'
    # This is Blender's real static RNA list; addon renderers are dynamic.
    scene.render.bl_rna = SimpleNamespace(properties={'engine': SimpleNamespace(
        enum_items=[SimpleNamespace(identifier='BLENDER_EEVEE')])})
    scene.cycles.samples = 512
    result = preview.start(preview.bpy.context, KEY, engine=engine, width=800, height=600)
    assert result['status'] == 'running'
    assert result['render']['engine'] == 'CYCLES'
    assert result['render']['samples'] == cap
    assert scene.cycles.use_denoising is (engine == 'auto')
    _pixels(preview)
    preview._finish(KEY, True)
    assert scene.render.engine == 'BLENDER_EEVEE'
    assert scene.cycles.samples == 512 and not scene.cycles.use_denoising


def test_solid_inspection_uses_private_opaque_world(monkeypatch):
    from unittest.mock import MagicMock
    from mixar.modules.space_mixie_chat.core import inspection_preview as module

    source = MagicMock(objects=[])
    source.render.film_transparent = True
    source.world = None
    scene = MagicMock(camera=source.camera)
    scene.render.film_transparent = True
    fake = MagicMock()
    monkeypatch.setattr(module, "bpy", fake)
    monkeypatch.setattr(module.inspection_capture, "prepare", lambda *_: (None, (b"", [], None, None)))
    monkeypatch.setattr(module.inspection_capture, "labels", lambda *_: [])
    job = module.Inspection(source, scene, {"shading": "solid"}, setattr)
    job.prepare(MagicMock())
    world = fake.data.worlds.new.return_value
    assert scene.world is world
    assert world.color == (.32, .32, .32)
    assert scene.render.film_transparent is False
    assert source.world is None and source.render.film_transparent is True
    job.cleanup()
    fake.data.worlds.remove.assert_called_once_with(world, do_unlink=True)


@pytest.mark.parametrize("exit_kind", ["done", "undo", "load", "failed", "withdrawn"])
def test_large_preparation_holds_reservation_and_never_saves(preview, rig, monkeypatch, exit_kind):
    from concurrent.futures import Future

    future = Future()

    def stages(*_):
        return (yield future)

    fake = preview.bpy
    fake.data.objects = range(30000)
    fake.context.scene.frame_current = 1
    fake.context.scene.view_layers = {fake.context.view_layer.name: fake.context.view_layer}
    fake.context.window_manager.windows = [SimpleNamespace(
        screen=SimpleNamespace(is_temporary=False), width=800, height=600)]
    monkeypatch.setattr(preview.inspection_job, 'bpy', fake)
    monkeypatch.setattr(preview.inspection_job.inspection_capture, 'stages', stages)
    monkeypatch.setattr(preview, '_start_worker', lambda *_: pytest.fail('document save'))
    assert preview.start(fake.context, KEY, inspection={'view': 'hero'})['status'] == 'running'
    assert preview.start(fake.context, OTHER, inspection={})['status'] == 'busy'
    advance = fake.app.timers.register.call_args.args[0]
    assert advance() > 0 and not rig['prepared']
    if exit_kind == 'undo':
        preview._before_undo()
        assert future.cancelled() and preview.poll(KEY)['status'] == 'cancelled'
    elif exit_kind == 'load':
        preview._before_load(None)
        assert future.cancelled() and preview.poll(KEY)['status'] == 'lost'
    elif exit_kind == 'withdrawn':
        preview._job['cancel_requested'] = True
        assert advance() is None
        assert future.cancelled() and preview.poll(KEY)['status'] == 'cancelled'
    elif exit_kind == 'failed':
        future.set_exception(ValueError('inspection_focus_not_found'))
        assert advance() is None
        assert preview.poll(KEY)['error'] == 'inspection_focus_not_found'
    else:
        future.set_result((None, (b'', [], None, None)))
        assert advance() is None and rig['prepared'] == 1
        _pixels(preview)
        preview._finish(KEY, True)
        assert preview.poll(KEY)['status'] == 'done'
    assert advance() is None and not preview.render_slot.busy()


def test_label_future_never_blocks_the_finish_timer(preview, rig, monkeypatch):
    preview.start(preview.bpy.context, KEY, inspection={'view': 'hero'})
    inspection = preview._job['inspection']
    inspection.pending = lambda: True
    assert preview._finish(KEY, True) > 0
    assert rig['cleaned'] == 0 and preview.render_slot.busy()
    preview.bpy.data.images.get.assert_not_called()
    inspection.pending = lambda: False
    _pixels(preview)
    assert preview._finish(KEY, True) is None
    assert rig['cleaned'] == 1 and preview.poll(KEY)['status'] == 'done'


@pytest.mark.parametrize("changed", [False, True])
def test_revision_probe_does_not_iterate_the_graph(preview, monkeypatch, changed):
    class Graph:
        mode = 'VIEWPORT'

        def id_type_updated(self, key):
            pytest.fail("queried a type-only notification")

        @property
        def updates(self):
            pytest.fail("scanned the dependency graph")

    monkeypatch.setattr(preview.inspection_job.inspection_capture, '_native',
                        lambda: lambda mode, uid, graph: mode == 'changed' and changed)
    before = preview._revision
    preview._changed(None, Graph())
    assert preview._revision == before + int(changed)


def test_revision_ignores_type_only_and_private_updates(preview):
    graph = SimpleNamespace(mode='VIEWPORT', id_type_updated=lambda key: True, updates=[])
    preview._changed(None, graph)
    assert preview._revision == 0
    graph.updates.append(SimpleNamespace(id=SimpleNamespace(
        original=SimpleNamespace(is_runtime_data=True))))
    preview._changed(None, graph)
    assert preview._revision == 0
    graph.updates.append(SimpleNamespace(id=SimpleNamespace(
        original=SimpleNamespace(is_runtime_data=False))))
    preview._changed(None, graph)
    assert preview._revision == 1


def test_inspection_resolution_does_not_tag_user_camera(monkeypatch):
    from unittest.mock import MagicMock
    from mixar.modules.space_mixie_chat.core import inspection_preview, preview_settings
    scene = MagicMock()
    source = MagicMock(camera=scene.camera)
    monkeypatch.setattr(inspection_preview, 'bpy', MagicMock())
    monkeypatch.setattr(inspection_preview.inspection_capture, 'prepare',
                        lambda *_: (None, (b'', [], None, None)))
    monkeypatch.setattr(inspection_preview.inspection_capture, 'labels', lambda *_: [])
    writes = []

    def apply(owner, attr, value):
        if attr in ('resolution_x', 'resolution_y'):
            assert scene.camera is not source.camera
            writes.append(attr)
        setattr(owner, attr, value)

    preview_settings._configure(MagicMock(), MagicMock(), source, scene, apply, {},
                                inspection={'shading': 'solid', 'view': 'camera'})
    assert writes == ['resolution_x', 'resolution_y']
    assert scene.camera is source.camera


def test_labels_use_the_render_frame(monkeypatch):
    from mixar.modules.space_mixie_chat.core import inspection_preview as ip
    from unittest.mock import MagicMock
    source = MagicMock()
    scene = MagicMock(camera=source.camera)
    scene.frame_current = 7
    monkeypatch.setattr(ip, 'bpy', MagicMock())
    monkeypatch.setattr(ip.inspection_capture, 'prepare', lambda *_: (None, (b'', [], None, None)))
    monkeypatch.setattr(ip.inspection_capture, 'labels', lambda geometry, scene, *_: [scene.frame_current])
    rig = ip.Inspection(source, scene, {'shading': 'solid'}, setattr)
    rig.prepare(None)
    scene.frame_current = 12
    result = dict(status='done', image_url='data:,pixels', render=dict(engine='x', width=4, height=4))
    rig.finish(result)
    assert result['objects'] == [12]
