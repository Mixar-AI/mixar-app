# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
"""Native invariants on builds where the real modal render tests cannot run."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / 'src/source/blender'


def test_private_layer_and_master_are_frozen_after_sync():
    bridge = (ROOT / 'python/intern/bpy_operator_function.cc').read_text()
    assert bridge.index('BKE_collection_object_cache_instanced_get(') < bridge.index('inspection_frozen = true')
    assert bridge.count('inspection_frozen = true') == 2
    layer = ''.join(p.read_text() for p in sorted((ROOT / 'blenkernel/intern').glob('layer*')))
    for function in ('void BKE_view_layer_need_resync_tag', 'bool BKE_layer_collection_sync',
                     'bool BKE_layer_collection_local_sync',
                     'bool BKE_main_collection_sync_remap'):
        assert 'inspection_frozen' in layer.split(function + '(', 1)[-1].split('\n}', 1)[0]
    collection = (ROOT / 'blenkernel/intern/collection.cc').read_text()
    free = collection.rsplit('static void collection_object_cache_free(', 1)[1]
    assert free.index('inspection_frozen') < free.index('object_cache.free_no_destruct')


def test_camera_cut_and_evaluated_projection():
    bridge = (ROOT / 'python/intern/bpy_mixar_inspection.cc').read_text()
    assert bridge.index('BKE_scene_camera_switch_find(') < bridge.index('R_NO_CAMERA_SWITCH')
    engine = (ROOT / 'render/intern/engine.cc').read_text()
    dispatch = engine.split('engine_depsgraph_init(engine, view_layer);', 1)[1]
    assert dispatch.index('DEG_get_evaluated_scene(') < dispatch.index('BKE_camera_view_frame(')
    assert 'inspection_camera' in bridge


def test_buffer_widths_are_explicit():
    bridge = (ROOT / 'python/intern/bpy_mixar_inspection.cc').read_text()
    assert 'uid <= INT_MAX' not in bridge
    for key in ('sizeof(float3)', 'sizeof(unsigned int)', 'sizeof(Corners)'):
        assert 'static_assert(' + key in bridge


def test_render_graph_build_is_outside_main_tag_broadcasts():
    source = (ROOT / 'depsgraph/intern/depsgraph.cc').read_text()
    new = source.split('Depsgraph *DEG_graph_new(', 1)[1].split('\n}', 1)[0]
    assert 'DAG_EVAL_RENDER' in new and 'inspection_hidden' in new
    assert new.index('if (!deg_depsgraph->inspection_render)') < new.index('deg::register_graph(')
    free = source.split('void DEG_graph_free(', 1)[1].split('\n}', 1)[0]
    assert free.index('if (!deg_depsgraph->inspection_render)') < free.index('deg::unregister_graph(')


def test_locked_inspection_preserves_viewport_caches_and_visibility():
    render = ROOT / 'editors/render'
    assert 'bool cleaned_viewports = false;' in (render / 'render_internal.cc').read_text()
    invoke = (render / 'render_internal_invoke.inc').read_text()
    lock = invoke.split('if (scene->r.use_lock_interface) {', 1)[1].split('\n  }', 1)[0]
    assert 'rj->inspection = scene->runtime && scene->runtime->inspection_hidden;' in invoke
    before, ordinary = lock.split('if (!rj->inspection) {')
    assert 'WM_locked_interface_set_with_flags(' in before and 'rj->interface_locked = true;' in before
    guarded = ordinary.split('\n    }', 1)[0]
    assert 'clean_viewport_memory(rj->main, scene);' in guarded and 'rj->cleaned_viewports = true;' in guarded
    job = (render / 'render_internal_job.inc').read_text()
    unlock = job.split('if (rj->interface_locked) {', 1)[1].split('\n  }', 1)[0]
    before, ordinary = unlock.split('if (rj->cleaned_viewports) {')
    assert 'WM_locked_interface_set(G_MAIN->wm.first(), false);' in before
    assert 'DEG_tag_on_visible_update(G_MAIN, false);' in ordinary.split('\n    }', 1)[0]


def test_masked_result_is_read_without_publishing_a_document_render(tmp_path):
    render = ROOT / 'editors/render'
    invoke = (render / 'render_internal_invoke.inc').read_text()
    assert 'WM_jobs_timer(wm_job, 0.2, rj->inspection ? 0 : NC_SCENE | ND_RENDER_RESULT, 0);' in invoke
    assert 'if (!rj->inspection) {\n    WM_event_add_notifier(C, NC_SCENE | ND_RENDER_RESULT, scene);' in invoke
    job = (render / 'render_internal_job.inc').read_text()
    start = job.index('static void render_endjob(')
    _execute(tmp_path, 'endjob', job[start:job.index('\n}', start) + 2])


def _execute(tmp_path, name, code):
    import shutil
    import subprocess
    import sys

    import pytest

    compiler = '/usr/bin/c++' if sys.platform == 'darwin' else shutil.which('c++')
    if not compiler:
        pytest.skip('requires C++20')
    (tmp_path / 'inspection.inc').write_text(code)
    binary = tmp_path / name
    subprocess.run([compiler, '-std=c++20', '-I', tmp_path,
                    Path(__file__).parent / 'inspection' / (name + '.cc'), '-o', binary], check=True)
    subprocess.run([binary], check=True)


def test_main_sync_and_both_cache_invalidation_paths(tmp_path):
    """Execute the overlay functions against a private master and shared child."""
    kernel = ROOT / 'blenkernel/intern'
    collection = (kernel / 'collection.cc').read_text()
    layer = ''.join(p.read_text() for p in sorted(kernel.glob('layer*')))

    def definition(code, name):
        start = code.rindex('\n' + name + '(')
        return code[start:code.index('\n}', start) + 2]

    functions = [definition(collection, f) for f in (
        'static void collection_object_cache_free',
        'static void collection_object_cache_free_parent_recursive',
        'void BKE_collection_object_cache_free',
        'void BKE_main_collections_object_cache_free')]
    functions.extend(definition(layer, f) for f in (
        'void BKE_view_layer_need_resync_tag', 'bool BKE_scene_collection_sync',
        'bool BKE_main_collection_sync'))
    _execute(tmp_path, 'invalidation', '\n'.join(functions))


def test_worker_does_not_rebuild_user_layers_during_frame_change(tmp_path):
    kernel = ROOT / 'blenkernel'
    header = (kernel / 'BKE_layer.hh').read_text()
    scope = header[header.index('class ScopedInspectionRender {'):]
    sync = (kernel / 'intern/layer_resync.inc').read_text()
    sync = sync[sync.index('bool BKE_main_view_layers_synced_ensure('):]
    job = (ROOT / 'editors/render/render_internal_job.inc').read_text()
    job = job[job.index('static void render_startjob('):]
    _execute(tmp_path, 'worker_sync', '\n'.join((
        scope[:scope.index('\n};') + 3], sync[:sync.index('\n}') + 2], job[:job.index('\n}') + 2])))


def test_inspection_join_precedes_recovery_and_fonts():
    wm = ROOT / 'windowmanager/intern'
    exit_code = (wm / 'wm_init_exit.cc').read_text().split('void WM_exit_ex(', 1)[1]
    order = ['BKE_CB_EVT_EXIT_PRE', 'scene.runtime->inspection_hidden',
             'WM_jobs_kill_type(wm, &scene, WM_JOB_TYPE_RENDER)', 'WM_snapshot_quit(',
             'WM_jobs_kill_all(wm)', 'RE_FreeAllRender()', 'BLF_exit()']
    positions = [exit_code.index(step) for step in order]
    assert positions == sorted(positions)
    kill = (wm / 'wm_jobs.cc').read_text().split('static void wm_jobs_kill_job(', 1)[1]
    assert kill.index('worker_status.stop = true') < kill.index('BLI_threadpool_end(') < kill.index('wm_job_end(')
