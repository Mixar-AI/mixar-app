# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Ordering invariants and small serialized comparisons without launching Blender."""
import os
from pathlib import Path
import struct

import pytest

import extended
import saved

ROOT = Path(__file__).resolve().parents[3]
EDITORS = ROOT / 'src/source/blender/editors'


def test_parent_evaluation_order():
    code = (EDITORS / 'object/object_relations.cc').read_text()
    vertex = code.split('static bool parent_set_vertex_parent_with_kdtree')[1].split('static bool parent_set_vertex_parent(')[0]
    assert vertex.index('CTX_DATA_BEGIN') < vertex.index('parent_set_vert_find(') < vertex.index('if (!parent_set(')
    assert 'parent_set_with_depsgraph(' not in vertex and 'ParentSortIndex' not in vertex
    single = code.split('bool parent_set(ReportList')[1].split('static void parent_set_vert_find')[0]
    assert single.index('CTX_data_ensure_evaluated_depsgraph(') < single.index('DEG_get_evaluated(')
    other = code.split('static bool parent_set_nonvertex_parent')[1].split('static bool parent_set_vertex')[0]
    assert other.index('DEG_get_evaluated(') < other.index('CTX_DATA_BEGIN') < other.index('parent_set_with_depsgraph(')
    assert set(extended.PARENTS.values()) == {
        (mode, keep) for mode in ('VERTEX', 'VERTEX_TRI', 'OBJECT', 'ARMATURE', 'CURVE', 'LATTICE')
        for keep in (True, False)
    }


def test_pencil_join_finishes_each_source_before_next_transform():
    code = (EDITORS / 'grease_pencil/intern/grease_pencil_edit.cc').read_text()
    join = code.split('static void join_object_with_active(')[1]
    assert join.index('curves.transform(') < join.index('BKE_fcurves_main_cb(')
    loop = join.split('ed::greasepencil::join_object_with_active(')[1].split('CTX_DATA_END')[0]
    assert 'base_free_and_unlink(bmain, scene, ob_iter);' in loop
    assert 'join_pencil_transformed' in extended.CASES


def dna():
    # Real SDNA encoding. Index 0 is reserved for untyped blocks.
    types = ['int', 'char', 'float', 'Dummy', 'ID', 'Object', 'Mesh', 'View2D', 'ARegion', 'Other',
             'SpaceButs', 'Attribute', 'AttributeArray', 'OtherIcon']
    names = ['name[8]', 'id', 'parentinv[4][4]', 'face_sets_color_seed', 'flag', 'winx', 'v2d',
             'dataicon', '*data']
    sizes = [4, 1, 4, 4, 8, 72, 8, 8, 16, 8, 8, 8, 8, 8]
    records = {
        3: [(0, 4)], 4: [(1, 0)], 5: [(4, 1), (2, 2)], 6: [(0, 3), (0, 4)],
        7: [(0, 5), (0, 4)], 8: [(7, 6), (0, 5), (0, 4)], 9: [(0, 3), (0, 5)],
        10: [(0, 7), (0, 4)], 11: [(12, 8)], 12: [(0, 8)], 13: [(0, 7), (0, 4)],
    }
    buf = bytearray(b'SDNA')
    for key, items in [(b'NAME', names), (b'TYPE', types)]:
        buf += key + struct.pack('<I', len(items)) + ('\0'.join(items) + '\0').encode()
        buf += bytes(-len(buf) % 4)
    buf += b'TLEN' + struct.pack('<14H', *sizes) + b'STRC' + struct.pack('<I', len(records))
    for typ, fields in records.items():
        buf += struct.pack('<HH', typ, len(fields))
        for pair in fields:
            buf += struct.pack('<HH', *pair)
    return buf


def test_only_named_fields_are_ignored_and_window_scope_is_local():
    for windowed in (False, True):
        schema = saved.layout(dna(), windowed)
        for index, expected in [(3, [0, 2]), (4, [0 if windowed else 1, 2]),
                                (5, [0, 2, 0, 4] if windowed else [1, 2, 3, 4]), (6, [1, 2]),
                                (7, [0, 2]), (10, [1, 2])]:
            fmt = struct.Struct(f'<{len(expected)}I')
            data = bytearray(fmt.pack(*range(1, len(expected)+1)) * 2)
            saved.normalize(data, {}, schema[index], 2)
            assert data == fmt.pack(*expected) * 2
    assert set(saved.WINDOW_GEOMETRY) == {'ScrVert', 'ScrArea', 'ScrGlobalAreaData', 'ARegion', 'View2D'}
    assert not any('flag' in names for names in saved.WINDOW_GEOMETRY.values())


def test_array_member_nesting_and_exact_scalar_values():
    members = {}
    schema = saved.layout(dna(), members=members)
    assert saved.field_at(members, schema[5], 20) == ('ARegion[1].v2d.flag', 20, 4, 'int')
    assert saved.field_at(members, schema[2], 72 + 8 + 4 * 14 + 1) == (
        'Object[1].parentinv[3][2]', 136, 4, 'float')
    assert saved.value(struct.pack('<f', 0.), 0, 4, 'float') != saved.value(
        struct.pack('<f', -0.), 0, 4, 'float')


def test_pinned_block_reader_reports_owner_indices_and_raw_bytes(monkeypatch, tmp_path):
    upstream = Path(os.environ.get('MIXAR_UPSTREAM_DIR', ROOT / 'upstream'))
    modules = upstream / 'scripts/modules'
    if not (modules / '_blendfile_header.py').is_file():
        pytest.skip('Set MIXAR_UPSTREAM_DIR for the pinned block reader')
    monkeypatch.syspath_prepend(str(modules))

    def block(code, index, content):
        return struct.pack('<4siQqq', code, index, 0, len(content), 1) + content

    def write(name, x):
        path = tmp_path / name
        ob = struct.pack('<8s16f', b'OBMesh', *([0.] * 12), x, 0., 0., 1.)
        path.write_bytes(b'BLENDER17-01v0503' + block(b'OB', 2, ob) +
                         block(b'DATA', 0, struct.pack('<f', x)) +
                         block(b'DNA1', 0, dna()) + block(b'ENDB', 0, b''))
        return path

    left, right = write('a', 0.), write('b', -.125)
    assert saved.fingerprint(left) != saved.fingerprint(right)
    message = saved.explain(left, right, 0)
    assert 'OBMesh Object[0].parentinv[3][0]' in message
    assert 'stock=0.0' in message and 'candidate=-0.125' in message
    message = saved.explain(left, right, 1)
    assert 'OBMesh raw@0' in message and 'float -0.125' in message


def test_metaball_basis_must_still_be_in_scene():
    code = (EDITORS / 'object/object_add.cc').read_text()
    families = code.split('class ConversionFamilies')[1].split('static void object_data_convert')[0]
    assert families.index('!deletions->removed(best.ob)') < families.index('return best.number')
    assert families.count('BKE_view_layer_object_bases_get(') == 1
    assert families.index('!family->ordered') < families.index('std::stable_sort')
    assert 'info.families.find(*bmain, *scene, ob_mball, &unlink_batch)' in code
    assert 'numbered_basis && !unlink_batch.removed(ob_mball)' in code
    assert 'convert_meta_numbered' in extended.CASES


@pytest.mark.parametrize('case', ['apply_modifiers', 'apply_shared'])
def test_apply_fixture_uses_single_user_data_unless_testing_sharing(case, tmp_path):
    from unittest.mock import MagicMock

    app = MagicMock()
    targets = [MagicMock() for _ in range(3)]
    for i, ob in enumerate(targets):
        ob.data.users = 2 if i == 1 else 1
        ob.data.library = None
        ob.data.copy.return_value.users = 1
        ob.modifiers.get.return_value = None
    old = [ob.data for ob in targets]
    run, ready, verify = extended.prepare(app, tmp_path, case, targets)
    assert ready()
    if case == 'apply_modifiers':
        assert targets[1].data is not old[1] and targets[0].data is old[0]
        assert all(ob.data.users == 1 for ob in targets)
    else:
        assert all(ob.data is old[0] for ob in targets)
    run()
    app.ops.object.modifier_apply.assert_called_once_with(
        modifier='Thickness', use_selected_objects=True, single_user=case == 'apply_shared')
    verify()


@pytest.mark.parametrize('case', ['outliner_delete', 'outliner_mixed', 'outliner_override'])
def test_outliner_requires_every_object(tmp_path, case):
    from unittest.mock import MagicMock, PropertyMock

    app = MagicMock()
    targets = [MagicMock(name_full=f'Mesh{i}') for i in range(3)]
    c = app.context
    view, area = MagicMock(type='VIEW_3D'), MagicMock(type='OUTLINER')
    area.regions = [MagicMock(type='WINDOW')]
    c.screen.areas = [view, area]
    if case != 'outliner_delete':
        loaded = app.data.libraries.load.return_value.__enter__.return_value
        group = MagicMock()
        dest = MagicMock()
        type(dest).collections = PropertyMock(return_value=[group])
        loaded.__iter__.return_value = iter([None, dest])
        if case == 'outliner_override':
            group = group.override_hierarchy_create.return_value
        targets.append(group.objects[0])
    c.selected_objects = targets
    app.data.objects = list(targets)
    run, ready, verify = extended.prepare(app, tmp_path, case, targets[:3])
    assert area.spaces.active.use_filter_collection is False
    assert area.spaces.active.use_filter_children is False
    c.selected_ids = targets[1:]
    assert not ready() and ready.delta == (['Mesh0'], [])
    c.selected_ids = targets + [MagicMock(name_full='Other')]
    assert not ready() and ready.delta == ([], ['Other'])
    c.selected_ids = targets
    assert ready()
    run()
    app.ops.outliner.delete.assert_called_once_with(hierarchy=case == 'outliner_override')
    with pytest.raises(AssertionError):
        verify()
    app.data.objects.clear()
    verify()


@pytest.mark.parametrize('keep', [False, True])
def test_diagnostic_survives_comparison_and_file_cleanup(keep, monkeypatch, tmp_path):
    import json
    from types import SimpleNamespace

    import differential

    detail = 'Object[0].parentinv[3][1] (float) stock=1.0 candidate=0.0'
    root = tmp_path / 'results'

    def launch(job, mode, cmd, timeout):
        assert mode == 'stock'
        job.mkdir()
        step = cmd[cmd.index('--') + 1]
        if step == 'create':
            (root / 'start.blend').write_bytes(b'fixture')
            return
        if step == 'op':
            (job / 'app.log').write_text('BEGIN OPERATOR\nEND OPERATOR')
            (root / 'result.blend').write_bytes(b'result')
            state = dict(ms=1, update_ms=2)
        else:
            (root / 'canonical.blend').write_bytes(b'canonical')
            state = dict(blocks=[job.name])
            if job.name == 'batch_active-bare-read':
                assert (root / 'batch_active-stock/canonical.blend').is_file()
                state['block_difference'] = detail
        (job / 'state.json').write_text(json.dumps(state))

    monkeypatch.setattr(differential, 'launch', launch)
    options = SimpleNamespace(stock='stock', mixar='stock', out=root, count=10, filler=0,
                              scene=None, linked=False, timeout=60, keep=keep, enforce=False,
                              cases=['batch_active'])
    assert differential.run(options) == 1
    assert json.loads((root / 'results.json').read_text())['batch_active']['error'] == detail
    assert len(list(root.rglob('canonical.blend'))) == (2 if keep else 0)


def test_attribute_targets_are_scoped_to_direct_data(monkeypatch, tmp_path):
    modules = Path(os.environ.get('MIXAR_UPSTREAM_DIR', ROOT / 'upstream')) / 'scripts/modules'
    if not (modules / '_blendfile_header.py').is_file():
        pytest.skip('Set MIXAR_UPSTREAM_DIR for the pinned block reader')
    monkeypatch.syspath_prepend(str(modules))

    def block(code, index, addr, content, count=1):
        return struct.pack('<4siQqq', code, index, addr, len(content), count) + content

    def mesh(i, addr, redirect=False, change=False, alias=False):
        # Each owner has two temporary descriptors and two equal backing arrays.
        a, b = 100 * i, 100 * i + 1
        return (block(b'ME', 1, i, f'ME{i}'.encode().ljust(8, b'\0')) +
                block(b'DATA', 8, a+2, struct.pack('<QQ', addr + int(redirect), addr+1), 2) +
                block(b'DATA', 0, a, struct.pack('<f', float(change))) +
                block(b'DATA', 9, addr, struct.pack('<Q', b if alias else a)) +
                block(b'DATA', 0, b, struct.pack('<f', 0.)) +
                block(b'DATA', 9, addr+1, struct.pack('<Q', b)))

    def write(name, reuse, **changes):
        path = tmp_path / name
        path.write_bytes(b'BLENDER17-01v0503' + mesh(1, 10, **changes) + mesh(2, 10 if reuse else 20)
                         + block(b'DNA1', 0, 0, dna()) + block(b'ENDB', 0, 0, b''))
        return path

    with pytest.raises(ValueError, match='duplicate DATA address'):
        invalid = write('duplicate', False)
        invalid.write_bytes(invalid.read_bytes().replace(
            block(b'DATA', 9, 11, struct.pack('<Q', 101)),
            block(b'DATA', 9, 10, struct.pack('<Q', 101))))
        saved.fingerprint(invalid)
    ref = write('distinct', False)
    assert saved.fingerprint(ref) == saved.fingerprint(write('reused', True))
    for option, index, field in [('redirect', 1, 'Attribute[0].*data'),
                                 ('change', 2, 'raw@0'), ('alias', 3, 'AttributeArray[0].*data')]:
        changed = write(option, True, **{option: True})
        assert saved.fingerprint(ref) != saved.fingerprint(changed)
        assert field in saved.explain(ref, changed, index)


@pytest.mark.parametrize('case', ['override_delete', 'override_cancel'])
def test_protected_active_object_must_survive(case, tmp_path):
    from unittest.mock import MagicMock, PropertyMock

    app = MagicMock()
    group, dest = MagicMock(), MagicMock()
    type(dest).collections = PropertyMock(return_value=[group])
    app.data.libraries.load.return_value.__enter__.return_value = None, dest
    protected = group.override_hierarchy_create.return_value.objects[0]
    targets = [MagicMock() for _ in range(3)]
    app.data.objects = targets + [protected]
    c = app.context
    c.selected_objects = [protected] if case == 'override_cancel' else list(app.data.objects)
    run, ready, verify = extended.prepare(app, tmp_path, case, targets)
    assert ready() and c.view_layer.objects.active == protected
    run()
    app.ops.object.delete.assert_called_once_with()
    c.active_object = protected
    c.selected_objects = [protected]
    if case == 'override_delete':
        app.data.objects = [protected]
    verify()
    c.active_object = None
    with pytest.raises(AssertionError):
        verify()
