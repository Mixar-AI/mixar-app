# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Pins the MIXAR-2205 data-block wrapper liveness overlays (mixar-backend#2205).

Freeing an ID invalidates only its one cached struct wrapper (`ID::py_instance`). Every
other Python wrapper of it kept a raw pointer into the freed ID: property and array
wrappers (`ob.modifiers`, `image.size`), the wrapper behind every `mathutils` view
(`ob.matrix_world`), wrappers of structs inside the ID (`mesh.vertices[0]`,
`scene.render`) and bound functions. A script that kept `ob.matrix_world.translation`
across `bpy.data.objects.remove()` or a file reload crashed the app in
`Object_matrix_world_get`. The fix builds on the MIXAR-2232 registry:

- `blenkernel/intern/lib_id_delete.cc`: the `MIXAR-2205` hunk ensures
  `BKE_libblock_free_data_py` calls upstream's `BPY_id_release` for every freed ID
  (upstream: only in `WITH_PYTHON_SAFETY` builds).
- `python/intern/bpy_rna.cc`: `BPY_id_release` releases the ID in the registry; bound
  functions are tracked and refuse a call on removed data; the property-wrapper entry
  points upstream leaves unchecked (it never invalidates those wrappers) check validity.
- `python/intern/bpy_rna_node_liveness.{hh,cc}`: every wrapper with an owner ID is
  tracked under that ID (nodes and sockets stay keyed by their own address).
- `makesrna/intern/rna_depsgraph.cc`: the instance iterator releases its temporary
  objects (`inst.object` kept past the loop).

The running-app proof is the QA harness scenario `stale_id_wrapper_e2e`, which runs
`tests/qa/stale_id_wrapper_e2e.py`. Delete the overlays once upstream invalidates the
wrappers of a freed ID.
"""

import os
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src/source/blender"
MIXAR_SPDX = " * SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited\n"
MARKED = re.compile(r"[ \t]*/\* MIXAR-2205 begin \*/\n.*?[ \t]*/\* MIXAR-2205 end \*/\n", re.S)
CHECK = re.compile(r"PYRNA_PROP_CHECK_(?:OBJ|INT)\(self\)")


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8").replace("\r\n", "\n")


def _upstream(rel: str):
    override = os.environ.get("MIXAR_UPSTREAM_DIR")
    for base in (Path(override) if override else ROOT / "upstream", ROOT.parents[1] / "upstream"):
        path = base / "source/blender" / rel
        if path.exists():
            return _read(path)
    return None


def _body(text: str, signature: str) -> str:
    """The body of the definition (not a forward declaration) starting with `signature`."""
    start = 0
    while True:
        start = text.index(signature, start)
        head = text[start : start + 400]
        brace, semi = head.find("{"), head.find(";")
        if brace != -1 and (semi == -1 or brace < semi):
            return text[start : text.index("\n}\n", start)]
        start += len(signature)


RNA = _read(SRC / "python/intern/bpy_rna.cc")
REGISTRY = _read(SRC / "python/intern/bpy_rna_node_liveness.cc")


def test_lib_id_delete_overlay_preserves_liveness_and_isolates_inspection_cleanup():
    rel = "blenkernel/intern/lib_id_delete.cc"
    upstream = _upstream(rel)
    if upstream is None:
        pytest.skip("no upstream checkout")
    overlay = _read(SRC / rel)
    assert MIXAR_SPDX in overlay
    assert overlay.count("/* MIXAR-2205 begin */") == 1
    repeat = """          /* Only a library can add IDs from a list already visited.
           * Shape keys were detached above, and never-null users below
           * explicitly request another pass. */
          keep_looping |= id_iter->id_type() == ID_LI;"""
    # Pin each exception exactly, including the full remap and sync for ordinary deletes.
    edits = [
        (repeat, "          keep_looping = true;"),
        ('''#include "DNA_scene_types.h"
#include "DNA_object_types.h"
#include "DNA_collection_types.h"
#include "BKE_collection.hh"
#include "BKE_scene_runtime.hh"
''', ""),
        ('#include "DEG_document_update.hh"\n', ""),
        ("    DEG_document_id_removed(bmain, *id);\n", ""),
        ('#include "inspection_delete.hh"\n\n', ""),
        ("  Scene *inspection = inspection_batch(ids_to_delete);\n", ""),
        ("""    if (!mixar_remap_locked(bmain, id_remapper, remapping_flags, inspection != nullptr)) {
      inspection = nullptr;
    }""", "    BKE_libblock_remap_multiple_locked(bmain, id_remapper, remapping_flags);"),
        ("""  const bool isolated = inspection != nullptr;
  if (isolated) {
    inspection_detach_parents(*inspection);
  }
  BKE_libblock_relink_multiple(
      isolated ? nullptr : bmain,""", "  BKE_libblock_relink_multiple(\n      bmain,"),
        ("""    /* A type broadcast alone runs viewport callbacks and editor updates.
     * Only omit it for runtime IDs with no surviving users. */
    const bool private_id = isolated && (id->tag & ID_TAG_RUNTIME);
    id_free(bmain, id, private_id ? free_flag | LIB_ID_FREE_NO_DEG_TAG : free_flag, false);""",
         "    id_free(bmain, id, free_flag, false);"),
        ("""  if (!isolated) {
    BKE_main_collection_sync_remap(bmain);
  }
  if (!isolated && !options.prevent_invariants_update) {""",
         "  BKE_main_collection_sync_remap(bmain);\n  if (!options.prevent_invariants_update) {"),
    ]
    original = overlay
    for changed, before in edits:
        assert original.count(changed) == 1
        original = original.replace(changed, before)
    assert MARKED.sub("", original.replace(MIXAR_SPDX, "", 1)) == upstream


def test_every_freed_id_is_reported_to_python():
    body = _body(_read(SRC / "blenkernel/intern/lib_id_delete.cc"), "void BKE_libblock_free_data_py(ID *id)")
    hunk = MARKED.search(body + "\n").group(0)
    # Called once whichever way `WITH_PYTHON_SAFETY` is set, before the cached wrapper goes.
    assert "#  ifndef WITH_PYTHON_SAFETY\n  BPY_id_release(id);\n#  endif\n" in hunk
    assert body.index(hunk) < body.index("if (id->py_instance)")


def test_id_release_clears_the_registry_first_and_needs_no_gil():
    body = _body(RNA, "void BPY_id_release(ID *id)")
    release = "BPy_rna_node_liveness_release(id);"
    # Not inside upstream's `USE_PYRNA_INVALIDATE_*` branches, which take the GIL: an evaluated
    # copy is freed by depsgraph workers while the thread that started the evaluation holds it.
    assert body.index(release) < body.index("#ifdef USE_PYRNA_INVALIDATE_GC")
    for forbidden in ("PyGILState", "Python.h", "PyEval_"):
        assert forbidden not in REGISTRY, forbidden
    public = _body(REGISTRY, "void BPy_rna_node_liveness_release(const void *address)")
    assert "release_listener(address);" in public
    assert "address->" not in REGISTRY


def test_every_owned_wrapper_is_tracked_in_constant_time():
    key = _body(REGISTRY, "const void *key_address(const PointerRNA &slot)")
    assert "slot.owner_id" in key
    # One ID can have 100k live wrappers (`list(mesh.vertices)`): untrack never walks a list.
    for sig in ("void untrack_locked(Registry &reg, PointerRNA *slot)",
                "void unlink_locked(Registry &reg, const SlotNode &node)"):
        body = _body(REGISTRY, sig)
        assert "for (" not in body and "while (" not in body, sig
    # Node-based maps, never an open-addressing table (`blender::Map`): a wrapper created and
    # freed at one address in a loop left a removed slot behind each time, and every lookup
    # then walked them (`ob.visible_get()` went from 0.9 us to tens of us per call).
    assert REGISTRY.count("std::unordered_map<") == 2
    assert "BLI_map.hh" not in REGISTRY and "Map<" not in REGISTRY.replace("unordered_map<", "")
    listener = _body(REGISTRY, "void release_listener(const void *address)")
    assert listener.index("tracked_num.load(") < listener.index("std::scoped_lock")
    assert "reg.by_address.find(address)" in listener


def test_release_of_unwrapped_data_takes_no_lock():
    """Some wrapper is alive at nearly any time in the app, so `tracked_num` alone would send
    every freed node, socket and evaluated ID to the mutex, from depsgraph worker threads."""
    listener = _body(REGISTRY, "void release_listener(const void *address)")
    check = "address_filter_bucket(address).load(std::memory_order_acquire) == 0"
    assert listener.index(check) < listener.index("return;") < listener.index("std::scoped_lock")
    # A bucket counts the addresses that have a list head: every head goes through these two.
    assert "address_filter_bucket(address).fetch_add(1" in _body(
        REGISTRY, "SlotNode &head_ensure_locked(Registry &reg, const void *address)"
    )
    assert "address_filter_bucket(address).fetch_sub(1" in _body(
        REGISTRY, "void head_erase_locked(Registry &reg, const void *address)"
    )
    assert REGISTRY.count("reg.by_address.try_emplace(") == 1
    assert REGISTRY.count("reg.by_address.erase(") == 1
    shut = _body(REGISTRY, "void BPy_rna_node_liveness_exit()")
    assert "bucket.store(0, std::memory_order_release);" in shut


def test_wrapper_churn_reuses_map_nodes_and_skips_the_type_walk():
    """`ob.location` in a loop creates and frees one wrapper per iteration."""
    untrack = _body(REGISTRY, "void untrack_locked(Registry &reg, PointerRNA *slot)")
    assert "reg.spare_nodes.push_back(reg.by_slot.extract(it));" in untrack
    assert "reg.spare_nodes.size() < spare_nodes_max" in untrack
    track = _body(REGISTRY, "void BPy_rna_node_liveness_track(PointerRNA *slot)")
    assert "reg.by_slot.insert(std::move(spare))" in track
    # A slot that was already tracked keeps its node: the spare one goes back.
    assert "reg.spare_nodes.push_back(std::move(inserted.node));" in track
    key = _body(REGISTRY, "const void *key_address(const PointerRNA &slot)")
    assert key.index("slot.data == slot.owner_id") < key.index("is_node_or_socket_type(")


def test_nothing_is_tracked_or_cleared_after_python_shuts_down():
    """Wrappers leaked by Python's finalization must never be written to afterwards."""
    exit_body = _body(RNA, "void BPY_rna_exit()")
    assert exit_body[exit_body.index("{\n") + 2 :].lstrip().startswith(
        "BPy_rna_node_liveness_exit(); /* MIXAR-2205 */"
    )
    shut = _body(REGISTRY, "void BPy_rna_node_liveness_exit()")
    for line in ("reg.is_shut_down = true;", "reg.by_slot.clear();", "reg.by_address.clear();",
                 "tracked_num.store(0, std::memory_order_release);"):
        assert line in shut, line
    track = _body(REGISTRY, "void BPy_rna_node_liveness_track(PointerRNA *slot)")
    assert track.index("if (reg.is_shut_down) {") < track.index("reg.by_slot")
    # Python can restart in one process (`BPY_python_reset`).
    assert "reg.is_shut_down = false;" in _body(REGISTRY, "void BPy_rna_node_liveness_init()")


def test_bound_functions_are_tracked_and_refuse_removed_data():
    create = _body(RNA, "static PyObject *pyrna_func_CreatePyObject(const PointerRNA *ptr, FunctionRNA *func)")
    assert create.index("pyfunc->ptr = *ptr;") < create.index(
        "BPy_rna_node_liveness_track(&pyfunc->ptr.value()); /* MIXAR-2205 */"
    )
    dealloc = _body(RNA, "static void pyrna_func_dealloc(PyObject *self)")
    assert dealloc.index("BPy_rna_node_liveness_untrack(&self_func->ptr.value());") < dealloc.index(
        "self_func->ptr.~optional();"
    )
    call = _body(RNA, "static PyObject *pyrna_func_vectorcall(PyObject *callable,")
    check = call.index("if (self_ptr->type == nullptr) {")
    assert "PyExc_ReferenceError" in call[check : check + 200]
    # Before anything reads the pointer's type or data.
    assert check < call.index("RNA_struct_identifier(self_ptr->type)")
    assert check < call.index("RNA_parameter_list_create(")
    for sig in ("static PyObject *pyrna_func_repr(BPy_FunctionRNA *self)",
                "static PyObject *pyrna_func_doc_get(BPy_FunctionRNA *self, void * /*closure*/)"):
        body = _body(RNA, sig)
        assert body.index("if (self->ptr->type == nullptr) {") < body.index("RNA_struct_identifier(self->ptr->type)"), sig


@pytest.mark.parametrize(
    "signature",
    [
        "static int pyrna_prop_array_contains(BPy_PropertyRNA *self, PyObject *value)",
        "static int pyrna_prop_collection_contains(BPy_PropertyRNA *self, PyObject *key)",
        "static PyObject *pyrna_prop_path_from_module(BPy_PropertyRNA *self)",
        "static PyObject *pyrna_prop_path_from_id(BPy_PropertyRNA *self)",
        "static PyObject *pyrna_prop_as_bytes(BPy_PropertyRNA *self)",
        "static PyObject *pyrna_prop_update(BPy_PropertyRNA *self)",
        "static PyObject *pyrna_prop_dir(BPy_PropertyRNA *self)",
        # Every method of an array or collection wrapper (`keys`, `new`, `foreach_get`, ...) is
        # looked up through these two.
        "static PyObject *pyrna_prop_array_getattro(BPy_PropertyRNA *self, PyObject *pyname)",
        "static PyObject *pyrna_prop_collection_getattro(BPy_PropertyRNA *self, PyObject *pyname)",
        "static int pyrna_prop_collection_setattro(BPy_PropertyRNA *self, PyObject *pyname, PyObject *value)",
    ],
)
def test_property_wrapper_entry_points_check_validity_first(signature):
    body = _body(RNA, signature)
    first = body[body.index("{\n") + 2 :].lstrip().split("\n", 1)[0]
    assert CHECK.search(first) and first.endswith("/* MIXAR-2205 */"), first


def test_no_property_wrapper_slot_reads_the_pointer_unchecked():
    """A cleared wrapper has no type and no data: reading either without the check is a crash."""
    pattern = re.compile(r"^static [^\n;{]*?\b(\w+)\(([^)]*)\)\n\{\n(.*?)^\}\n", re.S | re.M)
    # Helpers reached only from a caller that checked, methods looked up through the checked
    # `getattro` of the array and collection types, and construction / teardown.
    helpers = {
        "pyrna_prop_hash", "pyrna_py_to_prop_array_index", "pyrna_prop_collection_type_check",
        "pyrna_prop_collection_string_subscript_unsupported_error",
        "pyrna_prop_collection_subscript_str_lib_pair_ptr", "pyrna_dir_members_py",
        "pyrna_prop_collection_keys", "pyrna_prop_collection_items", "pyrna_prop_collection_values",
        "pyrna_prop_collection_idprop_add", "pyrna_prop_collection_idprop_remove",
        "pyrna_prop_collection_idprop_clear", "pyrna_prop_collection_idprop_move",
        "foreach_attr_type", "foreach_parse_args", "foreach_getset", "pyprop_array_foreach_getset",
        "pyrna_property_init", "pyrna_property_dealloc", "pyrna_property_array_init",
    }
    unchecked = []
    for match in pattern.finditer(RNA):
        name, args, body = match.groups()
        if not re.search(r"BPy_Property(?:Array)?RNA \*self", args):
            continue
        if "self->ptr" not in body or name in helpers:
            continue
        if not re.search(r"PYRNA_PROP_CHECK|pyrna_prop_validity_check|PYRNA_PROP_IS_VALID", body):
            unchecked.append(name)
    assert unchecked == []


def test_instance_iterator_releases_its_temporary_objects():
    text = _read(SRC / "makesrna/intern/rna_depsgraph.cc")
    body = _body(text, "static void rna_Depsgraph_object_instances_end(CollectionPropertyIterator *iter)")
    release = "BPY_id_release(&data->temp_dupli_object.id);"
    # Inside the loop over both iterator halves, before the iterator is freed.
    assert body.index("for (int i = 0;") < body.index(release) < body.index("MEM_delete(di_it);")


def test_replay_covers_every_data_block_type_and_free_path():
    replay = _read(ROOT / "tests/qa/stale_id_wrapper_cases.py")
    for case in ("valid", "object_remove", "object_delete_ops", "mesh", "material", "image",
                 "collection", "node_tree", "scene", "evaluated", "instance_object", "undo", "reload"):
        assert f"('{case}', " in replay, case


@pytest.mark.parametrize(
    "path",
    [
        SRC / "python/intern/bpy_rna_node_liveness.hh",
        SRC / "python/intern/bpy_rna_node_liveness.cc",
        ROOT / "tests/qa/stale_id_wrapper_e2e.py",
        ROOT / "tests/qa/stale_id_wrapper_cases.py",
        ROOT / "tests/test_id_liveness_overlay.py",
    ],
)
def test_mixar_files_stay_under_500_lines(path):
    assert len(_read(path).splitlines()) <= 500, path
