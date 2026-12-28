# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later

"""Run the production eligibility and chunk code without Blender. Check its integration separately."""

from pathlib import Path
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[2] / "src/source/blender"
BKE = ROOT / "blenkernel/intern"


@pytest.mark.parametrize("source", [
    "undo_batch_work.cc", "undo_proof_work.cc", "undo_cursor_work.cc", "undo_load_work.cc", "undo_work.cc", "undo_topology_work.cc", "undo_selection_work.cc", "undo_transform_work.cc",
])
def test_native_work(tmp_path, source):
    compiler = shutil.which("c++") or shutil.which("clang++") or shutil.which("g++")
    if not compiler:
        pytest.skip("C++ compiler unavailable")
    binary = tmp_path / "undo_work"
    subprocess.run([compiler, "-std=c++20", "-Wall", "-Wsign-compare", "-Werror", "-I", str(BKE), "-I", str(ROOT / "blenloader"),
                    str(Path(__file__).with_name(source)), "-o", str(binary)], check=True)
    if source == "undo_load_work.cc":
        import os
        result = subprocess.run([str(binary)], text=True, capture_output=True, check=True,
                                env=dict(os.environ, MIXAR_UNDO_DIFF="1"))
        assert result.stderr.count("AttributeArray.*data+0 old=0x") == 2
        assert result.stderr.count(" new=0x") == 2
    elif source == "undo_proof_work.cc":
        import os
        for policy, verify in (("1", "0"), ("0", "0"), ("1", "1")):
            result = subprocess.run([str(binary)], text=True, capture_output=True, check=True,
                                    env=dict(os.environ, MIXAR_UNDO_SPARSE_PLAN=policy,
                                             MIXAR_UNDO_VERIFY=verify))
            assert ("UNDO_BASES result=ok" in result.stderr) == (verify == "1")
            assert "result=mismatch" not in result.stderr
    elif source == "undo_transform_work.cc":
        result = subprocess.run([str(binary)], text=True, capture_output=True, check=True)
        for kind, name in (("MA", "Paint"), ("LA", "Lamp"), ("WO", "Sky")):
            marker = f"UNDO_PROFILE reuse_declined type={kind} name={name} reason=content"
            assert result.stderr.count(marker) == 1
    else:
        subprocess.run([str(binary)], check=True)


def test_reader_guards_and_stock_fallback():
    reader = (ROOT / "blenloader/intern/readfile.cc").read_text()
    restore = reader.split("static bool read_libblock_undo_restore(", 1)[1].split(
        "static BHead *read_libblock(", 1)[0]
    assert "do_partial_undo && tab_walk" in restore
    assert restore.index("STREQ(id->name, id_old->name)") < restore.index("partial_try_reuse")
    assert "ID_RECALC_SOURCE" in restore
    assert "!tab_walk && read_libblock_is_identical" in restore
    assert restore.index("UndoPartialDecision::Restore") < restore.index("partial_try_reuse")
    assert restore.index("partial_try_reuse") < restore.index("partial_record")
    assert "image_packed_sources_changed" in reader
    assert "BKE_main_idmap_lookup_uid(fd->new_idmap_uid, id->session_uid) != original" in reader
    assert "read_undo_partial_rescue_kept_references(fd)" in reader


def test_lifetimes_and_mode_isolation():
    system = (BKE / "undo_system.cc").read_text()
    assert "if (ustack->mixar_reuse_source == us)" in system
    assert "ustack->mixar_reuse_source = nullptr;\n    UNDO_NESTED_CHECK_BEGIN;" in system
    assert "BKE_undo_tabs_partial_source_valid()" in system
    assert "ustack->mixar_reuse_source = us->mixar_owners ? us : nullptr" in system
    parts = "\n".join(p.read_text() for p in BKE.glob("undo_tabs*"))
    assert "g_step_index" not in parts
    assert "sources.lookup_default(walked.serial, nullptr)" in parts
    assert "memfile_id_chunks(file, uids)" in parts
    assert "const bool same = undo_tabs_same_partition(live, step_owners);" in parts
    assert "*r_partition = same ? live : step_owners;" in parts
    assert "undo_tabs_owner_retain(us->mixar_owners)" in parts
    assert "same && offset == size_t(words_.size())" in parts
    assert "undo_tabs_topology_clear();" in (BKE / "undo_tabs.cc").read_text()
    editor = (ROOT / "editors/undo/memfile_undo.cc").read_text()
    assert "id_cast<Object *>(id)->type == OB_ARMATURE" in editor
    assert "tree_pending = tree && tree->id.recalc_after_undo_push" in parts
    assert "undo_tabs_same_tree" in parts
    for name in ("readfile.cc", "readfile_undo_batch.hh"):
        assert "undo_tree_recalc(fd, tree)" in (ROOT / "blenloader/intern" / name).read_text()
    sculpt = editor.split("void ED_undosys_stack_memfile_id_changed_tag", 1)[1]
    assert "ustack->mixar_reuse_source = nullptr" in sculpt


def test_translation_is_verified_before_graph_extraction():
    editor = (ROOT / "editors/undo/memfile_undo.cc").read_text()
    body = editor.split("static void memfile_undosys_step_decode(", 1)[1]
    attempt = body.index("BKE_undo_tabs_try_translation")
    assert attempt < body.index("return;", attempt) < body.index("BKE_scene_undo_depsgraphs_extract")
    assert "BKE_scene_free_depsgraph_hash" not in body and "BKE_scene_ensure_depsgraph" not in body
    assert body.count("BKE_scene_undo_depsgraphs_restore") == 2  # success and decode failure
    transform = (BKE / "undo_tabs_transform.hh").read_text()
    transform += (BKE / "undo_tabs_plan.hh").read_text()
    for check in ("BKE_view_layer_is_synced", "DEG_is_fully_evaluated",
                  "DEG_get_input_view_layer", "DEG_get_input_scene", "DEG_get_bmain",
                  "DEG_is_evaluating", "before.equals(after)",
                  "prove_selection", "ID_RECALC_TRANSFORM | ID_RECALC_SYNC_TO_EVAL"):
        assert check in transform
    assert "DEG_graph_replace_owners" not in transform
    assert "DEG_graph_tag_relations_update" not in transform
    assert transform.index("plan_translation(*bmain") < transform.index("apply_translation(move")
    assert "BLO_write_file_mem" not in transform
    assert "scene.ed ||" not in transform
    assert "main.libraries.is_empty" not in transform
    assert "mixar_declined" in (BKE / "undo_tabs_history.hh").read_text()


def test_property_reader_and_timer_replay_contract():
    import ast

    reader = (ROOT / "blenloader/intern/readfile.cc").read_text()
    direct = reader.split("bool BLO_undo_read_properties(", 1)[1].split(
        "static void oldnewmap_free", 1)[0]
    assert "IDP_BlendDataRead(&reader, root)" in direct
    assert direct.index("items[i] = static_cast<IDProperty *>") < direct.index("IDP_BlendDataRead")
    assert "entry.nr == 1" in direct
    assert "oldnewmap_clear(&map)" in direct
    patch = (BKE / "undo_tabs_properties.hh").read_text()
    assert patch.index("BKE_libblock_free_data_py") < patch.index("std::swap(*dst_custom")
    assert "IDP_FreeProperty_ex(custom, false)" in patch
    fallback = (BKE / "undo_tabs_partial.cc").read_text()
    fallback += (BKE / "undo_tabs_reader.hh").read_text()
    proof = (BKE / "undo_tabs_proof.hh").read_text()
    assert "BLO_undo_capture_live" in proof and "reuse.compare_live(probe" in proof
    assert "properties_match(" not in fallback

    scenario = Path(__file__).parents[1] / "qa/undo_reuse_e2e.py"
    source = scenario.read_text()
    blocks = {n.targets[0].id: n.value.value for n in ast.parse(source).body
              if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name)
              and isinstance(n.value, ast.Constant) and isinstance(n.value.value, str)}
    check = next(n.value for n in ast.parse(source).body if isinstance(n, ast.Assign)
                 and isinstance(n.targets[0], ast.Name) and n.targets[0].id == "CHECK")
    blocks["CHECK"] = check.left.left.value + blocks["HELD"] + check.right.value
    for name in ("SAVE", "OPEN", "MOVE", "TIMER", "CHECK"):
        compile(blocks[name], str(scenario), "exec")
    assert "bpy.app.timers.register" in blocks["TIMER"]
    assert "mixie_asset_training" in blocks["TIMER"]
    assert "except ReferenceError" in blocks["CHECK"]
    assert "property_tick(qa, 9)" in source
    assert "assert state['translation_in_place'] and not state['declined']" in source


def test_reader_invalidates_old_owners_only_on_a_swap():
    source = (ROOT / "blenloader/intern/readfile.cc").read_text()
    kept, swap = source.split("static void read_libblock_undo_restore_at_old_address(", 1)
    kept = kept.split("static void read_libblock_undo_restore_identical(", 1)[1]
    assert "BKE_libblock_free_data_py" not in kept
    before = swap.split("BKE_lib_id_swap_full(", 1)[0]
    for expected in ("BKE_libblock_free_data_py(owner)", "owner->py_instance = nullptr",
                     "invalidate(&tree->id)", "invalidate(&master->id)", "invalidate(id_old)"):
        assert expected in before
    assert "FOREACH_MAIN_ID" not in before
    replay = (Path(__file__).parents[1] / "qa/undo_reuse_e2e.py").read_text()
    assert "QA Force Reader" in replay and "qa.eval(HELD +" in replay


def test_coverage_matrix_saves_and_verifies_both_directions(tmp_path):
    import runpy
    from types import SimpleNamespace

    path = Path(__file__).parents[1] / "qa/undo_coverage_e2e.py"
    module = runpy.run_path(str(path))
    assert len(set(module['CASES'])) == 37
    assert module['EXPECTED_IN_PLACE'] < set(module['CASES'])
    call = module['run_case']
    env = call.__globals__
    world = {"x": 0}
    env.update(
        bpy=SimpleNamespace(ops=SimpleNamespace(
            wm=SimpleNamespace(open_mainfile=lambda **kw: {'FINISHED'}),
            ed=SimpleNamespace(undo=0, redo=1))),
        window=lambda: SimpleNamespace(view_layer=SimpleNamespace(update=lambda: None)),
        prepare=lambda case: world.update(x=0),
        edit=lambda case: world.update(x=1),
        push=lambda label: None,
        operator=lambda x: world.update(x=x),
        snapshot=lambda: world.copy(),
        history=lambda: dict(name='test', type='GLOBAL_UNDO', memfile=True,
                             translation_in_place=True, last_reread=0, declined=''),
    )
    row = {}
    call('move', path, tmp_path, row)
    assert set(row) == {'push_and_update_ms', 'undo', 'redo'}
    assert not row['undo']['diff'] and not row['redo']['diff']
    fast_history = env['history']
    env['history'] = lambda: dict(fast_history(), translation_in_place=False, declined="dirty")
    with pytest.raises(AssertionError, match="expected in place"):
        call('move', path, tmp_path, row)
    with pytest.raises(AssertionError):
        call('delete', path, tmp_path, row)
    env['history'] = lambda: dict(fast_history(), translation_in_place=False, live_batch=True,
                                  last_reread=2, read_types={"OB": 1, "SC": 1})
    call('delete', path, tmp_path, row)
    env['history'] = fast_history
    env['operator'] = lambda x: None
    with pytest.raises(AssertionError):
        call('move', path, tmp_path, row)
    assert row['undo']['diff'] == {'x': [0, 1]}


def test_reader_cursor_preserves_native_restore_and_global_layer_mapping():
    source = (ROOT / 'blenloader/intern/readfile.cc').read_text()
    probe = source.split('static void read_undo_kept_runs(', 1)[1].split(
        'static void read_libblock_undo_restore_at_old_address', 1)[0]
    for check in ('live != head.bhead.old', 'ID_IS_LINKED(live)', 'BKE_undo_tabs_partial_decide',
                  'BKE_undo_tabs_partial_try_reuse', 'direct_link_id_restore_recalc'):
        assert probe.index(check) < probe.index('read_libblock_undo_restore_identical')
    read = source.split('  ViewLayer *fresh = nullptr', 1)[1].split('  return bhead;', 1)[0]
    assert 'a.is_single() && b.is_single()' in read
    assert 'global && global->newp == fresh' in read
    assert read.index('read_libblock_undo_restore_at_old_address') < read.index(
        'std::swap(*fresh, *retained)') < read.index('globmap->map.lookup_ptr(layer_key)->newp = retained')
    assert 'if (native || bhead->code == BLO_CODE_DNA1)' in source
    partial = (BKE / 'undo_tabs_partial.cc').read_text()
    assert 'dna::pointers::PointersInDNA' in partial
    assert 'bindings.scene = g_partial.tab' in partial
    assert 'p.member_type_name == "ID"' in partial
    assert 'index < sdna->structs.size()' in partial
    assert 'layout.get_for_struct(index)' in partial


def test_coverage_requires_structural_walks_in_both_directions():
    import runpy
    harness = runpy.run_path(str(Path(__file__).parents[1] / "qa/undo_coverage_e2e.py"))
    assert {"parent", "modifier_add", "modifier_remove", "material_assign", "material_permute"
            } <= harness["EXPECTED_IN_PLACE"]
    assert "reader_then_move" not in harness["EXPECTED_IN_PLACE"]


def test_differential_checks_both_walks_and_resets_environment(tmp_path, monkeypatch):
    import os
    import runpy
    from types import SimpleNamespace

    run = runpy.run_path(str(Path(__file__).parents[1] / "qa/undo_reader_differential.py"))["run"]
    replay = run.__globals__
    data = SimpleNamespace(libraries=[], objects=[])
    resets = []

    def reset(use_empty):
        assert use_empty
        resets.append(len(data.libraries))
        data.libraries.clear()
        data.objects.clear()
        return {'FINISHED'}

    wm = SimpleNamespace(open_mainfile=lambda **kw: {'FINISHED'}, read_factory_settings=reset)
    api = SimpleNamespace(bpy=SimpleNamespace(data=data, ops=SimpleNamespace(wm=wm)))
    seen = []
    mismatch = False

    def compare(api, case="rebind", seed=None):
        flag = os.environ["MIXAR_UNDO_REFERENCE"]
        assert flag == os.environ["MIXAR_UNDO_SERIAL"]
        seen.append((case, flag))
        if case == "linked_reload":
            data.libraries.append("editor pin")
        if case == "modes":
            data.objects.append(SimpleNamespace(mode="EDIT"))
        return {"undo": 1, "redo": int(mismatch and case == "units" and flag == "0")}

    def slots(api):
        api.work.extend([("undo", "", {}, "", True)] * 3 + [("undo", "", {"ME": 1}, "", True)])
        return compare(api, "relocated_slots")

    replay["relocated_slots"] = slots
    for name in ("tabs", "rebind", "pair"):
        replay[name] = compare
    monkeypatch.setenv("MIXAR_UNDO_REFERENCE", "before")
    run(api, None, tmp_path, 7)
    assert len(seen) == len(resets) == 40 and sum(resets) == 2
    assert {name for name, flag in seen if flag == '0'} >= {
        "color", "units", "bone", "bone_reader", "fake_user", "failure", "linked_reload",
        "prune", "modes", "pending_mode", "rebind", "silent7", "relocated_slots"}
    mismatch = True
    with pytest.raises(RuntimeError, match="Undo differential failed"):
        run(api, None, tmp_path, 7)
    assert os.environ["MIXAR_UNDO_REFERENCE"] == "before"


def test_failed_memfile_does_not_publish_applied_or_advance_cursor():
    reader = (ROOT / "blenloader/intern/readfile.cc").read_text()
    decode = reader.split("FileData *blo_filedata_from_memfile(", 1)[1].split("void blo_filedata_free(", 1)[0]
    assert decode.index("blo_decode_and_check(") < decode.index("MIXAR_UNDO_FAIL_DECODE") < decode.index("state->setup()")
    mem = (ROOT / "editors/undo/memfile_undo.cc").read_text()
    failure = mem.split("if (!decoded) {", 1)[1].split("memfile_mark_applied(us_p)", 1)[0]
    assert failure.index("mixar_decode_failed = true") < failure.index("return;")
    system = (BKE / "undo_system.cc").read_text()
    decode = system.split("us->mixar_decode_failed = false;", 1)[1]
    assert decode.index("if (us->mixar_decode_failed)") < decode.index("ustack->step_active_memfile = us")
    assert "if (!undosys_step_decode(C, G_MAIN, ustack, target, dir, is_final))" in system
    assert "BKE_undo_tabs_can_open(undosys_tab_preload_step" in system


def test_pending_mode_binds_before_edit_and_foreign_checkpoint():
    system = (BKE / "undo_system.cc").read_text()
    init = system.split("UndoStep *BKE_undosys_step_push_init_with_type(", 1)[1]
    assert init.index("BKE_undo_step_tab_annotate(") < init.index("ut->step_encode_init(C, us)")
    close = init.split("if (!undosys_step_encode(", 1)[1]
    assert close.index("if (!us->mixar_serial)") < close.index("BKE_undo_step_tab_annotate(")
    editor = (ROOT / "editors/undo/ed_undo.cc").read_text()
    split = editor.split("stack->step_init->mixar_tab_uid != BKE_undo_tabs_push_tab(C)", 1)[1]
    assert (split.index("BKE_undo_tabs_push_override_set(stack->step_init->mixar_tab_uid)")
            < split.index("BKE_undosys_step_push(")
            < split.index("BKE_undo_tabs_push_override_set(saved)")
            < split.index("BKE_undosys_step_push_with_type("))


def test_inventory_bounds_redo_by_modifier_owners(tmp_path):
    from types import SimpleNamespace as NS
    import runpy

    run = runpy.run_path(str(Path(__file__).parents[1] / "qa/undo_reader_inventory.py"))["run"]
    subject = NS(location=NS(x=0), delta_scale=NS(y=1), modifiers=[NS(type="BEVEL")])

    class Objects(list):
        def __getitem__(self, name):
            assert name == "Subject"
            return subject

    data = NS(libraries=[], objects=Objects([subject]))
    run.__globals__.update(paint_curve=lambda *_: None, populate=lambda *_: ["BEVEL"],
                           inventory=lambda _: {"objects": 1})
    w = NS(view_layer=NS(update=lambda: None), scene=NS(unit_settings=NS(scale_length=1)))
    ops = NS(ed=NS(undo=0, redo=1), wm=NS(read_factory_settings=lambda **_: None,
                                        open_mainfile=lambda **_: {'FINISHED'}))
    row = {}

    def walk(redo):
        import os
        assert os.environ["MIXAR_UNDO_REREAD_ALL"] == str(1 - redo)
        subject.location.x = redo
        subject.delta_scale.y = w.scene.unit_settings.scale_length = 1
        row.update(translation_in_place=bool(redo), last_reread=reads if redo else 1,
                   declined="" if redo else "inventory reader")

    api = NS(bpy=NS(ops=ops, data=data), window=lambda: w, history=lambda: row,
             operator=walk, push=lambda _: None)
    reads = 0
    run(api, tmp_path / "file", tmp_path)
    subject.location.x = 0
    reads = 11  # One modifier owner plus the fixed allowance.
    run(api, tmp_path / "file", tmp_path)
    subject.location.x = 0
    reads = 12
    with pytest.raises(AssertionError, match="last_reread"):
        run(api, tmp_path / "file", tmp_path)


def test_mixed_replay_covers_branches_and_rejects_population_work():
    import runpy

    module = runpy.run_path(str(Path(__file__).parents[1] / "qa/undo_walk_sequences.py"))
    schedule = list(module["schedule"](42))
    assert schedule[5:7] == [("undo", "dup200"), ("edit", "add")]
    batch = schedule[12:]
    n = len(module["KINDS"])
    assert len(batch) == 4 * n and schedule != list(module["schedule"](43))
    for i, op in enumerate(("edit", "undo", "redo", "undo")):
        steps = batch[i*n:(i+1)*n]
        assert {key for action, key in steps if action == op} == set(module["KINDS"])
    for count in (1, 200):
        row = dict(memfile=True, kind="delete200", last_reread=2*count + 1,
                   read_types={"OB": count, "ME": count, "SC": 1})
        module["assert_work"](row, count)
        with pytest.raises(AssertionError):
            module["assert_work"](dict(row, last_reread=512, read_types={"ME": 512}), count)
        for code, allowed in {"MA": 1, "GR": 1, "SC": 1, "IM": 0, "LA": 0, "WO": 0,
                              "ME": count + 2, "OB": count + 4}.items():
            if allowed:
                module["assert_work"](dict(row, last_reread=allowed, read_types={code: allowed}), count)
            with pytest.raises(AssertionError):
                module["assert_work"](dict(row, last_reread=allowed + 1,
                                           read_types={code: allowed + 1}), count)
    # Only the immediately following walk can settle a large recreation.
    for code in ("ME", "OB"):
        row = dict(memfile=True, kind="move", last_reread=199, read_types={code: 199})
        module["assert_work"](row, 1, settling=200)
        with pytest.raises(AssertionError):
            module["assert_work"](row, 1, settling=1)


def test_recreated_pairs_never_charge_an_unrelated_step():
    import runpy

    check = runpy.run_path(str(Path(__file__).parents[1] / "qa/undo_walk_sequences.py"))[
        "assert_relocation_work"]
    first = dict(memfile=True, last_reread=401, read_types={"ME": 200, "OB": 200, "SC": 1})
    check(0, first)
    for step in range(1, 13):
        check(step, dict(memfile=True, last_reread=2, read_types={"SC": 1, "OB": 1}))
        check(step, dict(memfile=True, last_reread=1, read_types={"ME": 1}))
        for n in (2, 199, 201):
            with pytest.raises(AssertionError):
                check(step, dict(memfile=True, last_reread=n, read_types={"ME": n}))


def test_library_scenario_server_scripts():
    import ast

    path = Path(__file__).parents[1] / "qa/undo_library_reuse_e2e.py"
    tree = ast.parse(path.read_text(), filename=str(path))
    scripts = {stmt.targets[0].id: ast.literal_eval(stmt.value)
               for stmt in tree.body if isinstance(stmt, ast.Assign)
               and isinstance(stmt.value, ast.Constant)}
    compile(scripts["SOURCE"], str(path), "exec")
    for action in ("SETUP", "STRUCTURAL", "EDIT", "STATE"):
        compile(scripts["COMMON"] + scripts[action], str(path), "exec")
