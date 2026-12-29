# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Standalone work bounds, profiler controls and mutation tests."""
import json
from pathlib import Path
import struct
import sys
from types import SimpleNamespace as NS

import pytest

import differential
import saved
from mixar.modules.space_mixie_chat.core import export_preflight, export_reimport, lane_scene_sweep

ROOT = Path(__file__).resolve().parents[3] / 'src/source/blender'


def source(path):
    return (ROOT / path).read_text(encoding='utf8')


def test_removal_has_no_per_item_main_query():
    checks = source('blenkernel/BKE_object_removal.hh')
    assert checks.index('main.libraries.is_empty()') < checks.index('BKE_main_lists_get(main)')
    assert checks.count('BKE_main_lists_get(') == 1
    assert 'IDWALK_CB_LOOPBACK' in checks
    flush = checks.split('void flush()', 1)[1].split('void before_check', 1)[0]
    assert flush.count('BKE_libblock_remap_multiple(') == 1
    assert 'BKE_id_free_us(' not in flush
    delete = source('editors/object/object_add.cc').split('static wmOperatorStatus object_delete_exec')[1]
    loop = delete.split('unlink_batch.before_check(ob);')[1].split('CTX_DATA_END')[0]
    assert 'checks.indirect(ob)' in loop
    assert 'BKE_library_ID_is_indirectly_used' not in loop
    join = source('editors/mesh/mesh_join.cc')
    assert 'unlink_batch.remove(object)' in join
    assert join.count('unlink_batch.flush()') == 1


def test_collection_membership_is_indexed_and_invalidated():
    code = source('blenkernel/intern/collection.cc')
    fill = code.split('static void collection_object_cache_fill(')[1].split('ListBaseT<Base> BKE_')[0]
    assert 'BLI_findptr' not in fill
    assert fill.count('index.add_new(') == 1
    for suffix in ('', '_instanced'):
        name = 'collection->runtime->object_index' + suffix
        assert f'MEM_SAFE_DELETE({name})' in code
        assert f'{name}->contains(ob)' in code
    relations = source('editors/object/object_relations.cc')
    assert 'BKE_object_scenes_users_get(' not in relations
    assert 'parent_clear_impl(bmain, ob, type, &index)' in relations


def test_paste_owner_scan_and_base_sync_are_outside_ordinary_item_loop():
    app = source('blenkernel/intern/blendfile_link_append.cc')
    assert app.count('lib_id_tag_localized_users(') == 1
    region = app.split('struct PendingBase')[1].split('static void loose_data_instantiate_obdata')[0]
    body = region.split('for (BlendfileLinkAppendContextItem')[1]
    assert 'BKE_view_layer_synced_ensure' not in body
    assert 'loose_data_gather_instanciated_objects(' not in body
    lib = source('blenkernel/intern/lib_id.cc')
    clear = lib.split('static void clear_library_data(')[1].split('Key *key = BKE_key_from_id')[0]
    assert 'FOREACH_MAIN_ID_BEGIN' not in clear
    assert 'batch->localized.add(id)' in clear
    assert 'insert_local(lb, id, *batch)' in lib


def test_lane_batch_is_one_call_and_excludes_shared(monkeypatch):
    shared = NS(name='keep')
    owned = [NS(name=str(i)) for i in range(800)]
    lane = NS(collection=NS(all_objects=[shared, *owned]))
    main = NS(collection=NS(all_objects=[shared]))
    batches = []
    data = NS(scenes=[main, lane], batch_remove=lambda ids: batches.append(ids))
    monkeypatch.setattr(sys.modules['bpy'], 'data', data)
    monkeypatch.setattr(lane_scene_sweep, '_retention_reason', lambda lane: '')
    monkeypatch.setattr(lane_scene_sweep, '_point_windows_away_from', lambda lane: None)
    assert lane_scene_sweep._remove_lane_scene(lane)
    assert batches == [owned] and data.scenes == [main]


def test_import_cleanup_one_batch_per_type(monkeypatch):
    blocks = [NS(name=str(i)) for i in range(200)]
    batches = []
    monkeypatch.setattr(export_reimport.bpy, 'data', NS(batch_remove=lambda ids: batches.append(ids)))
    monkeypatch.setattr(export_reimport, '_new_blocks',
                        lambda before, name: blocks if name == 'objects' else [])
    export_reimport._remove_new({})
    assert batches == [blocks]


def test_export_outside_users_visits_each_object_once(monkeypatch):
    seen = []

    def obj(i):
        return NS(type='MESH', as_pointer=lambda: i, data=NS(as_pointer=lambda: i+1000),
                  material_slots=[NS(material=NS(as_pointer=lambda: i+2000))])

    class Objects:
        def __iter__(self):
            for i in range(500):
                seen.append(i)
                yield obj(i)

    monkeypatch.setattr(export_preflight.bpy, 'data', NS(objects=Objects()))
    data, materials = export_preflight._outside_users([obj(i) for i in range(200)], True)
    assert data == set(range(1200, 1500)) and materials == set(range(2200, 2500))
    assert seen == list(range(500))


def test_sdna_pointer_arrays_and_embedded_fields():
    # ID {int session_uid, int users}, Holder {ID id, ID *refs[2]}
    buf = bytearray(b'SDNANAME')
    for key, names in [(b'', ['session_uid', 'users', 'id', '*refs[2]']),
                       (b'TYPE', ['int', 'ID', 'Holder'])]:
        buf.extend(key + struct.pack('<I', len(names)))
        buf.extend(('\0'.join(names) + '\0').encode())
        buf.extend(bytes(-len(buf) % 4))
    buf.extend(b'TLEN' + struct.pack('<4H', 4, 8, 24, 0))
    buf.extend(b'STRC' + struct.pack('<I12H', 2, 1, 2, 0, 0, 0, 1, 2, 2, 1, 2, 1, 3))
    info = saved.layout(buf)[1]

    def normalize(uid, users, ptr, other):
        data = bytearray(struct.pack('<IIQQ', uid, users, ptr, other))
        saved.normalize(data, {11: 2, 22: 3, 99: 2}, info, 1)
        return data

    expected = normalize(40, 3, 11, 22)
    assert expected == normalize(99, 3, 99, 22)
    assert expected != normalize(40, 4, 11, 22)
    assert expected != normalize(40, 3, 22, 11)
    assert expected != normalize(40, 3, 11, 0)


@pytest.mark.parametrize('key', ['parents', 'layers', 'groups', 'blocks', 'reports', 'ids'])
def test_difference_fails_for_order_and_missing_data(key):
    ref = {key: ['Piece', 'Piece.001']}
    assert differential.difference(ref, {key: list(reversed(ref[key]))})
    assert differential.difference(ref, {})
    assert not differential.difference(ref, json.loads(json.dumps(ref)))


def test_reports_are_scoped_and_required():
    assert differential.reports('Info: start\nBEGIN OPERATOR\nWarning: linked\nEND OPERATOR') == [
        'Warning: linked']
    with pytest.raises(ValueError):
        differential.reports('startup only')


def test_native_batch_boundaries():
    outliner = source('editors/space_outliner/outliner_tools.cc')
    batch = outliner.split('static bool outliner_delete_batch')[1].split('static wmOperatorStatus')[0]
    assert batch.count('BKE_id_multi_delete(') == 1
    assert 'ids.add(&ob->id);\n  }\n  flush();' in batch
    assert 'outliner_object_delete_fn(C, reports, scene, ob);\n      continue;' in batch
    remap = source('blenkernel/intern/lib_remap.cc')
    batch = remap.split('if (batch_object_unlink) {')[-1].split('libblock_remap_foreach_idpair(')[0]
    assert batch.count('BKE_collections_object_remove_invalids(') == 1
    assert batch.count('bmain->objects') == 1
    materials = source('blenkernel/intern/material.cc')
    sync = materials.split('MaterialSlotUsers::ensure')[1].split('static void object_material_assign')[0]
    assert sync.count('main.objects') == 1 and 'if (users_.is_empty())' in sync
    assert 'users.synced_length == *length' in sync


def test_baking_probes_do_not_bypass_rna(monkeypatch):
    objects = [NS(type='MESH'), NS(type='LIGHT_PROBE')]
    removed = []
    data = NS(objects=NS(remove=lambda obj, do_unlink: removed.append(obj)))
    monkeypatch.setattr(export_reimport.bpy, 'data', data)
    monkeypatch.setattr(export_reimport, '_new_blocks',
                        lambda before, name: objects if name == 'objects' else [])
    export_reimport._remove_new({})
    assert removed == objects


@pytest.mark.parametrize('fault', ['none', 'missing', 'crash', 'reopened', 'slow', 'report'])
def test_differential_fails_closed(monkeypatch, tmp_path, fault):
    root = tmp_path / 'out'
    calls = []

    def launch(job, mode, cmd, timeout):
        job.mkdir()
        action = cmd[cmd.index('--') + 1]
        calls.append((mode, action))
        if action == 'create':
            (root / 'start.blend').write_bytes(b'fixture')
            return
        if action == 'op':
            assert str(root / 'start.blend') in cmd
            if mode == 'bare' and fault == 'crash':
                raise RuntimeError('aborted')
            if mode == 'bare' and fault == 'missing':
                return
            (root / 'result.blend').write_bytes(b'result')
            state = dict(ms=301 if mode == 'bare' and fault == 'slow' else 3, update_ms=4)
            report = 'Warning: unexpected' if mode == 'bare' and fault == 'report' else ''
            (job / 'app.log').write_text(f'BEGIN OPERATOR\n{report}\nEND OPERATOR')
        else:
            assert mode == 'stock' and str(root / 'result.blend') in cmd
            (root / 'canonical.blend').write_bytes(b'data')
            state = dict(blocks=['changed' if 'bare' in job.name and fault == 'reopened' else 'ok'])
        (job / 'state.json').write_text(json.dumps(state))

    monkeypatch.setattr(differential, 'launch', launch)
    code = differential.run(NS(stock='stock', mixar='mixar', out=root, count=200, filler=0,
                               scene=None, linked=False, timeout=60, keep=False,
                               enforce=True, cases=['join']))
    assert code == (fault != 'none')
    assert calls.count(('bare', 'op')) == 1


def test_duplicate_and_move_do_not_search_all_scene_collections_per_item():
    duplicate = source('editors/object/object_add.cc').split('static wmOperatorStatus duplicate_exec')[1]
    loop = duplicate.split('sync_batch.begin(*bmain);')[1].split('sync_batch.finish();')[0]
    assert 'memberships.add_from(*bmain, *scene, src, *link.object_new)' in loop
    assert 'BKE_collection_object_add_from(' not in loop
    move = source('editors/object/object_edit.cc').split('static wmOperatorStatus move_to_collection_exec')[1]
    loop = move.split('for (LinkData &link : objects)')[1].split('objects.free_no_destruct();')[0]
    assert loop.index('BKE_collection_object_add(') < loop.index('BKE_collection_object_remove(')
    assert 'memberships.get(*src_scene, *ob)' in loop
    cycle = source('blenkernel/intern/collection.cc').split(
        'static bool collection_object_cyclic_check_internal')[1].split('bool BKE_collection_has_object(')[0]
    assert 'BKE_main_id_tag_listbase' not in cycle
    assert 'ancestors.add(instance)' in cycle and 'ancestors.remove(instance)' in cycle


def test_failed_lane_batch_does_not_reuse_stale_rna(monkeypatch):
    lane = NS(collection=NS(all_objects=[NS(name='one'), NS(name='two')]))
    main = NS(collection=NS(all_objects=[]))

    def fail(ids):
        raise RuntimeError('partial removal')

    data = NS(scenes=[main, lane], batch_remove=fail)
    monkeypatch.setattr(sys.modules['bpy'], 'data', data)
    monkeypatch.setattr(lane_scene_sweep, '_retention_reason', lambda lane: '')
    monkeypatch.setattr(lane_scene_sweep, '_point_windows_away_from', lambda lane: None)
    with pytest.raises(RuntimeError, match='partial'):
        lane_scene_sweep._remove_lane_scene(lane)
    assert lane in data.scenes


def test_probe_failure_continues_and_removes_lane(monkeypatch):
    objects = [NS(name=str(i), type='MESH') for i in range(200)]
    objects[1].type = 'LIGHT_PROBE'
    lane = NS(collection=NS(all_objects=objects))
    main = NS(collection=NS(all_objects=[objects[0]]))
    attempts, warnings = [], []

    def remove(ob, do_unlink):
        assert do_unlink
        attempts.append(ob.name)
        if ob.type == 'LIGHT_PROBE':
            raise RuntimeError('bake active')

    data = NS(scenes=[main, lane], objects=NS(remove=remove))
    monkeypatch.setattr(sys.modules['bpy'], 'data', data)
    monkeypatch.setattr(lane_scene_sweep, '_retention_reason', lambda lane: '')
    monkeypatch.setattr(lane_scene_sweep, '_point_windows_away_from', lambda lane: None)
    monkeypatch.setattr(lane_scene_sweep, 'logger', NS(warning=lambda *a, **kw: warnings.append(kw)))
    assert lane_scene_sweep._remove_lane_scene(lane)
    assert attempts == [str(i) for i in range(1, 200)]
    assert len(warnings) == 1
    assert data.scenes == [main]


def function_body(path, entry):
    return source(path).split(entry, 1)[1].split('\n}', 1)[0]


def test_preview_wait_targets_only_removed_id_on_workers_and_in_nested_icon_setup():
    setup = function_body('editors/interface/interface_icons.cc', 'static void icon_set_image(')
    restore = setup.index('BLI_SCOPED_DEFER([]() { --preview_depth; })')
    assert setup.index('++preview_depth') < restore < setup.index('ED_preview_icon_job(')
    body = function_body('editors/interface/interface_icons.cc', 'void stop_previews_before_delete(')
    guard = body.split('if (!BLI_thread_is_main() || preview_depth) {')[1].split('\n  }')[0]
    assert ' '.join(guard.split()) == 'if (id) { ED_preview_kill_jobs_for_id(bmain->wm.first(), id); } return;'


def test_preview_wait_joins_jobs_without_scanning_node_editors():
    body = function_body('editors/interface/interface_icons.cc', 'void stop_previews_before_delete(')
    assert 'bmain->screens' not in body and 'free_previews(' not in body
    steps = ['WM_jobs_has_running(wm, nullptr, WM_JOB_TYPE_RENDER_PREVIEW)', 'BPy_BEGIN_ALLOW_THREADS',
             'ED_preview_kill_jobs_for_undo(wm, bmain)', 'BPy_END_ALLOW_THREADS',
             'if (bmain->need_preview_render_restart)', 'last_preview_interruption = BLI_time_now_seconds()']
    assert steps == sorted(steps, key=body.index)


def test_python_remove_joins_other_ids_previews_before_either_free_path():
    body = function_body('makesrna/intern/rna_main_api.cc', 'static void rna_Main_ID_remove(')
    steps = ['WM_JOB_TYPE_LIGHT_BAKE', 'if (do_unlink || ID_REAL_USERS(id) <= 0)',
             'ui::stop_previews_before_delete(bmain, id)', 'if (do_unlink)', 'BKE_id_delete(', 'BKE_id_free_ex(']
    assert steps == sorted(steps, key=body.index)


def test_python_orphans_purge_joins_previews_only_for_nonempty_purge():
    body = function_body('python/intern/bpy_rna_id_collection.cc', 'static PyObject *bpy_orphans_purge(')
    join = body.index('ui::stop_previews_before_delete(bmain);')
    assert body.index('return PyLong_FromSize_t(0);') < join < body.index('BKE_id_multi_tagged_delete(')


def test_python_batch_preflights_and_joins_preview_readers_once():
    body = function_body('python/intern/bpy_rna_id_collection.cc', 'static PyObject *bpy_batch_remove(')
    assert body.count('ui::stop_previews_before_delete(bmain)') == body.count('BKE_id_multi_delete(') == 1
    guards = ['BLI_thread_is_main', 'PySequence_Fast(', 'Database changed during iteration',
              'PYRNA_STRUCT_IS_VALID', 'ID_TAG_NO_MAIN', 'WM_JOB_TYPE_LIGHT_BAKE',
              'BKE_scene_find_replacement', 'ED_scene_replace_active_for_deletion',
              'BKE_main_idmap_lookup_uid', 'stop_previews_before_delete(', 'WM_jobs_progress_test',
              'RE_GetSceneRender', 'RE_FreeRender', 'BKE_id_multi_delete(']
    indexes = [body.index(guard) for guard in guards]
    assert indexes == sorted(indexes)
    assert 'ids_to_delete.contains(const_cast<ID *>(&other.id))' in body
    assert 'ids_to_delete.contains(&scene.id.lib->id)' in body


def test_cancelled_icons_retry_after_deletion_timers_even_without_a_notifier():
    body = function_body('windowmanager/intern/wm_event_system.cc', 'void wm_event_do_notifiers(')
    assert body.count('ED_preview_restart_work(C)') == 1
    steps = ['wm_event_timers_execute(C)', 'bmain->need_preview_render_restart',
             '!wm->runtime->is_interface_locked', 'wm->windows.first()',
             'BLI_time_now_seconds() - bmain->last_preview_interruption >= 0.25',
             'wmWindow *window = wm->windows.first()', 'ED_check_engine_supports_preview(win.scene)',
             'window = &win;', 'break;', 'CTX_wm_window_set(C, window)', 'ED_preview_restart_work(C)',
             'CTX_wm_window_set(C, nullptr)', 'notifier_queue.first()']
    assert steps == sorted(steps, key=body.index)


def test_outliner_joins_before_delete_including_hierarchy_and_menu_paths():
    edit = source('editors/space_outliner/outliner_edit.cc')
    tools = source('editors/space_outliner/outliner_tools.cc')
    for code, entry, delete in [
        (edit, 'outliner_id_delete_invoke', 'BKE_id_multi_tagged_delete'),
        (edit, 'outliner_orphans_purge_exec', 'BKE_id_multi_tagged_delete'),
        (tools, 'case OUTLINER_IDOP_DELETE:', 'BKE_id_multi_tagged_delete'),
        (tools, 'case OL_LIB_DELETE:', 'BKE_id_multi_tagged_delete'),
        (tools, 'outliner_delete_exec', 'if (delete_hierarchy)'),
        (tools, 'scene_fn(', 'ED_scene_delete('),
        (tools, 'id_override_library_clear_single_process', 'BKE_id_delete('),
        (tools, 'id_override_library_delete_hierarchy_process', 'BKE_lib_override_library_delete('),
    ]:
        body = code.split(entry)[1].split('\n}')[0]
        assert body.index('ED_preview_kill_jobs_for_undo(') < body.index(delete)


def test_hierarchy_visits_bases_once_and_batches_unlink():
    code = source('editors/space_outliner/outliner_tools.cc')
    region = code.split('static void outliner_batch_delete_object_tag')[1].split('OL_OP_SELECT')[0]
    assert region.count('BKE_view_layer_object_bases_get(') == 1
    assert region.count('ObjectRemovalChecks checks(') == 1
    assert 'BKE_library_ID_is_indirectly_used(' not in region
    assert 'first.add(ob, none)' in region
    assert 'memberships.unlink(*bmain, *scene, ob_iter, false)' in region
    assert region.count('BKE_id_multi_tagged_delete(') == 1
    checks = source('blenkernel/BKE_object_removal.hh')
    assert 'BKE_library_ID_is_indirectly_used(' not in checks
    assert 'rigid_.detach(' in checks and 'id_us_clear_real' in checks
    rigid = source('blenkernel/intern/rigidbody.cc').split('static void rigidbody_remove_object(')[1]
    assert 'batch && !batch->built' in rigid and 'batch->removed_constraints.contains(owner)' in rigid


@pytest.mark.parametrize('file', ['armature/armature_relations', 'curve/editcurve', 'curves/intern/join',
                                  'pointcloud/intern/join'])
def test_join_uses_one_scene_unlink_batch(file):
    code = source(f'editors/{file}.cc')
    assert 'base_free_and_unlink(' not in code
    assert code.count('unlink_batch.flush();') == 1
    assert 'BKE_fcurves_main_cb(' not in code


def test_edit_mode_and_separate_bound_global_work():
    index = source('editors/include/ED_mesh_edit_users.hh')
    assert index.count('main.objects') == 1 and 'if (!built_)' in index
    toggle = source('editors/object/object_edit.cc').split('static wmOperatorStatus editmode_toggle_exec')[1]
    toggle = toggle.split('WM_msg_publish')[0]
    assert toggle.count('MeshEditUsers users;') == 1 and toggle.count('&users)') == 4
    convert = source('bmesh/intern/bmesh_mesh_convert.cc').split('void BM_mesh_bm_to_me(')[1]
    # The first parallel pass builds the index tables. The second can overwrite indices.
    phases = convert.split('threading::parallel_invoke(')
    assert 'bmesh_to_mesh_calc_object_remap(' in phases[1]
    assert 'params->update_shapekey_indices' in phases[2]
    separate = source('editors/mesh/editmesh_tools.cc').split('struct SeparateBatch')[1].split(
        'void MESH_OT_separate')[0]
    assert separate.count('BKE_view_layer_synced_ensure(') == 1
    assert 'BKE_main_id_newptr_and_tag_clear' not in separate
    assert 'BKE_objects_materials_sync_length_all' not in separate
    assert 'batch.materials.assign_array(' in separate and 'batch.finish();' in separate


def test_local_collection_sync_and_append_order():
    for path, mutation in (('object_collection', 'memberships.clear_groups(*bmain, *scene, *base->object)'),
                           ('object_relations', 'memberships.clear_groups(*bmain, *scene, *ob_dst)')):
        before, after = source(f'editors/object/{path}.cc').split(mutation)
        assert 'sync_batch.begin(*bmain);' in before[-3000:]
        assert 'sync_batch.finish();' in after[:5000]
    append = source('blenkernel/intern/blendfile_link_append.cc')
    collections = append.split('static void loose_data_instantiate_collection_process')[1].split(
        'static void gather_instance_members')[0]
    assert collections.count('BKE_view_layer_synced_ensure(') == 1
    assert 'is_collection_instantiated_by_other_link_append_data' not in append
    assert append.count('IDInsertScope scope(*bmain, names)') == 2
    assert 'rigidbody_ensure_local_objects(*bmain, bodies);' in append
    rigid = source('blenkernel/intern/rigidbody.cc').split('void rigidbody_ensure_local_objects')[1]
    rigid = rigid.split('void BKE_rigidbody_ensure_local_object')[0]
    assert rigid.count('BKE_view_layer_object_bases_get') == 1
    assert 'BKE_scene_object_find' not in rigid
    lib = source('blenkernel/intern/lib_id.cc')
    assert 'batch.order.clear()' not in append + lib
    assert 'IDInsertScope scope(*bmain, batch)' in lib


def test_make_real_modifier_and_conversion_indexes():
    code = source('editors/object/object_add.cc')
    real = code.split('static void make_object_duplilist_real')[1].split('void OBJECT_OT_duplicates_make_real')[0]
    assert real.count('BKE_main_id_newptr_and_tag_clear(') == 1
    assert real.count('BKE_view_layer_synced_ensure(') == 1 and 'links.add_from(' in real
    assert 'BKE_mball_basis_find(' not in code
    assert 'for (Object &other_object : bmain->objects)' not in code
    modifier = source('editors/object/object_modifier.cc').split('static wmOperatorStatus modifier_apply_exec_ex')[1]
    assert 'single_users.make(' in modifier and 'BKE_main_id_newptr_and_tag_clear(' not in modifier
    slots = source('editors/render/render_shading.cc')
    assert slots.count('bke::MaterialSlotUsers users;') == 3


def test_extended_cases_and_outliner_launch(monkeypatch, tmp_path):
    import extended

    assert set(extended.CASES + extended.LINKED) < set(differential.CASES)
    calls = []

    def launch(job, mode, cmd, timeout):
        calls.append(cmd)
        raise RuntimeError('mock launch')

    monkeypatch.setattr(differential, 'launch', launch)
    options = NS(stock='stock', mixar='mixar', out=tmp_path / 'output', count=200, filler=0,
                 scene=tmp_path / 'input.blend', linked=False, timeout=60, keep=False,
                 enforce=False, cases=['outliner_hierarchy', 'separate_loose'])
    assert differential.run(options) == 1
    assert len(calls) == 2 and '-b' not in calls[0] and '-b' in calls[1]


def test_hierarchy_buckets_match_stock_tag_order_and_bound_parent_reads():
    """Model the two traversals including nested selections and missing bases."""
    from random import Random

    rng = Random(7)
    for size in (7, 71, 800):
        for _ in range(10):
            parent = {i: rng.randrange(-1, i) for i in range(size)}
            bases = rng.sample(range(size), size * 4 // 5)
            visible = set(bases)
            roots = [i for i in rng.sample(range(size), size // 2) if i in visible]

            def tag_order(groups):
                tagged = {}
                for root, members in zip(roots, groups):
                    if root in tagged:
                        continue
                    tagged[root] = True
                    for ob in members:
                        p = parent[ob]
                        while p != -1 and p not in tagged:
                            p = parent[p]
                        if p != -1:
                            while ob not in tagged:
                                tagged[ob] = True
                                ob = parent[ob]
                return list(tagged)

            # Stock tests every base for each unprocessed root.
            expected = tag_order([bases] * len(roots))
            rank = {root: i for i, root in enumerate(roots)}
            buckets = [[] for _ in roots]
            first = {-1: size}
            reads = 0
            for member in bases:
                ob = member
                path = []
                while ob not in first:
                    path.append(ob)
                    ob = parent[ob]
                    reads += 1
                owner = first[ob]
                for ob in reversed(path):
                    owner = first[ob] = min(owner, rank.get(ob, size))
                if owner != size:
                    buckets[owner].append(member)
            assert reads <= size
            assert sum(map(len, buckets)) <= len(bases)
            tagged = {}
            for root, members in zip(roots, buckets):
                if root in tagged:
                    continue
                tagged[root] = True
                for ob in members:
                    while ob != -1 and ob not in tagged:
                        tagged[ob] = True
                        ob = parent[ob]
            assert list(tagged) == expected
