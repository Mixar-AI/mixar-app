# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pin editor effects against Blender and check scope cleanup on non-success exits."""
from collections import Counter
import os
from pathlib import Path
import re

import pytest


ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / 'src/source/blender'
UPSTREAM = Path(os.environ.get('MIXAR_UPSTREAM_DIR', ROOT / 'upstream')) / 'source/blender'


def source(name):
    return (SOURCE / name).read_text(encoding='utf8')


def test_collection_sync_releases_once_before_publication():
    guard = source('blenkernel/BKE_collection_sync_batch.hh')
    assert 'CollectionSyncBatch(const CollectionSyncBatch &) = delete;' in guard
    assert '~CollectionSyncBatch()\n  {\n    finish();' in guard
    finish = guard.split('void finish()')[1]
    assert finish.index('if (!main_)') < finish.index('main_ = nullptr;') < finish.index('resync_allow')
    assert guard.count('resync_forbid(') == guard.count('resync_allow(') == 1
    assert finish.index('resync_allow') < finish.index('BKE_main_collection_sync_remap')
    unlink = source('blenkernel/BKE_object_removal.hh')
    assert '~SceneObjectUnlink()\n  {\n    flush();' in unlink
    steps = ['sync_batch_.mark_remap()', 'std::move(pending_)', 'BKE_libblock_remap_multiple(',
             'BKE_id_free_ex(', 'sync_batch_.finish()']
    positions = [unlink.index(step) for step in steps]
    assert positions == sorted(positions)


def test_batch_exits():
    for file in ['object/object_add', 'object/object_collection', 'object/object_edit',
                 'object/object_relations', 'mesh/editmesh_tools', 'space_outliner/outliner_tools']:
        code = source(f'editors/{file}.cc')
        assert 'BKE_layer_collection_resync_forbid(' not in code
        assert 'sync_batch.begin(' in code and 'sync_batch.finish(' in code
    separate = source('editors/mesh/editmesh_tools.cc').split('struct SeparateBatch')[1]
    assert separate.index('BLI_SCOPED_DEFER(') < separate.index('BKE_object_duplicate(')
    assert separate.index('batch.finish();') < separate.index('if (changed_multi)')
    real = source('editors/object/object_add.cc').split('static void make_object_duplilist_real')[1]
    assert real.index('BLI_SCOPED_DEFER(') < real.index('ID_NEW_SET(ob_src')
    assert real.index('sync_batch.finish();') < real.index('base_select(base, BA_SELECT);')
    append = source('blenkernel/intern/blendfile_link_append.cc').split('void BKE_blendfile_append(')[1]
    assert append.index('BLI_SCOPED_DEFER(') < append.index('blendfile_append_define_actions(')
    assert append.index('  finish_localization();\n\n') < append.index('BKE_libblock_relink_to_newid(')
    rna = source('python/intern/bpy_rna_id_collection.cc').split('static PyObject *bpy_batch_remove')[1]
    after = rna.split('BKE_id_multi_delete(')[1].split('Py_RETURN_NONE')[0]
    assert re.findall(r'WM_main_add_notifier\((.*?)\)', after) == ['NC_WINDOW, nullptr']


@pytest.mark.parametrize('file', [
    'armature/armature_relations', 'armature/armature_utils', 'curve/editcurve',
    'curves/intern/join', 'grease_pencil/intern/grease_pencil_edit', 'mesh/editmesh_tools',
    'mesh/editmesh_utils', 'mesh/mesh_join', 'object/object_add', 'object/object_collection',
    'object/object_edit', 'object/object_modifier', 'object/object_relations',
    'pointcloud/intern/join', 'render/render_shading', 'space_outliner/outliner_tools',
])
def test_editor_effect_call_sites(file):
    """Structural guard only. Execution order and branch coverage require the live suite."""
    path = f'editors/{file}.cc'
    if not (UPSTREAM / path).exists():
        pytest.skip('Set MIXAR_UPSTREAM_DIR for pinned editor sources')

    def effects(text):
        calls = re.findall(r'\b(?:WM_\w*notifier|WM_msg_publish\w*|ED_undo\w+|DEG_\w*tag\w*)'
                           r'\([^;]+?\);|\b(?:OPTYPE_\w*|OPERATOR_\w*)', text)
        return Counter(re.sub(r'\s+', '', call) for call in calls)

    stock = effects((UPSTREAM / path).read_text(encoding='utf8'))
    candidate = effects(source(path))
    if file == 'mesh/editmesh_tools':
        # Separate inlines add_duplicate and object_add_duplicate_internal.
        stock.update(['DEG_id_tag_update(&ob->id,ID_RECALC_TRANSFORM|ID_RECALC_GEOMETRY);',
                      'DEG_id_tag_update_ex(&main,ob->data,ID_RECALC_EDITORS);'])
    if file == 'object/object_modifier':
        # The first copy still uses single_obdata_users, later copies tag directly.
        stock.update(['DEG_id_tag_update(&ob.id,ID_RECALC_GEOMETRY);'])
    if file == 'object/object_add':
        stock.subtract(['DEG_id_tag_update(&ob_dst->id,ID_RECALC_SELECT);'])
        stock.update(['DEG_id_tag_update(&ob->id,ID_RECALC_SELECT);'])
    assert candidate == stock
