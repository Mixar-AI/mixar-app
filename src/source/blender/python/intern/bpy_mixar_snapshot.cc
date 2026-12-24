/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** Original IDs only. No evaluation and no pointers into Main in any retained snapshot.
 * In particular a script can resize an unlinked mesh and throw before tagging the graph. */
#include <Python.h>

#include <algorithm>
#include <array>
#include <memory>
#include <string>
#include <utility>
#include <vector>

#include "BLI_map.hh"
#include "BLI_string_ref.hh"
#include "BLI_threads.hh"

#include "DNA_key_types.h"
#include "DNA_material_types.h"
#include "DNA_mesh_types.h"
#include "DNA_modifier_types.h"
#include "DNA_node_types.h"
#include "DNA_object_types.h"
#include "DNA_scene_types.h"

#include "BKE_anim_data.hh"
#include "BKE_collection.hh"
#include "BKE_global.hh"
#include "BKE_idprop.hh"
#include "BKE_key.hh"
#include "BKE_main.hh"
#include "BKE_material.hh"
#include "RNA_prototypes.hh"
#include "WM_stall_monitor.hh"

#include "bpy_mixar_recalc.hh"
#include "bpy_rna.hh"

namespace blender {
namespace {

using Counts = std::array<int, 4>;

struct Row {
  unsigned int uid;
  int type, slots;
  std::array<float, 9> transform;
  Counts mesh = {};
  bool detail;

  bool matches(const Row &other) const
  {
    /* Python name maps deliberately collapse same-name library IDs. */
    return !detail && !other.detail && type == other.type && slots == other.slots &&
           transform == other.transform && mesh == other.mesh;
  }
};

struct Snapshot {
  /* Main order is usually identical across a script, even without graph evaluation.
   * Keep unique local names in order so an unchanged scene builds no name index. */
  bool ordered = false;
  std::vector<std::pair<std::string, Row>> linear;
  Map<std::string, Row> rows;
  Map<std::string, int> materials;
  Map<unsigned int, int> node_counts;
  Map<unsigned int, Counts> sizes;
};

constexpr const char *capsule_name = "mixar.snapshot";

static Snapshot *unwrap(PyObject *capsule)
{
  return static_cast<Snapshot *>(PyCapsule_GetPointer(capsule, capsule_name));
}

static void release(PyObject *capsule)
{
  delete unwrap(capsule);
}

static PyObject *wrap(std::unique_ptr<Snapshot> snapshot)
{
  PyObject *result = PyCapsule_New(snapshot.get(), capsule_name, release);
  if (result) {
    snapshot.release();
  }
  return result;
}

static bool append_id(PyObject *list, ID &id)
{
  PyObject *item = pyrna_id_CreatePyObject(&id);
  if (!item) {
    return false;
  }
  const int status = PyList_Append(list, item);
  Py_DECREF(item);
  return status == 0;
}

static Counts counts(const Mesh &mesh)
{
  return {mesh.verts_num, mesh.edges_num, mesh.corners_num, mesh.faces_num};
}

static PyObject *mesh_guard(Main &bmain, const Snapshot *before)
{
  if (!before) {
    auto state = std::make_unique<Snapshot>();
    for (const Mesh &mesh : bmain.meshes) {
      state->sizes.add_overwrite(mesh.id.session_uid, counts(mesh));
    }
    return wrap(std::move(state));
  }
  PyObject *changed = PyList_New(0);
  if (!changed) {
    return nullptr;
  }
  for (Mesh &mesh : bmain.meshes) {
    const Counts *old = before->sizes.lookup_ptr(mesh.id.session_uid);
    if ((!old || *old != counts(mesh)) && !append_id(changed, mesh.id)) {
      Py_DECREF(changed);
      return nullptr;
    }
  }
  return changed;
}

/* Keep animation_effects.py authoritative for every potentially non-empty fingerprint.
 * A data ID or a shape key can own the animation even when the object has no AnimData. */
static bool needs_animation(Object &ob)
{
  if (ob.adt || ob.pose || ob.type == OB_ARMATURE || !ob.constraints.is_empty() ||
      (ob.id.properties && ob.id.properties->len != 0))
  {
    return true;
  }
  if (ob.data && BKE_animdata_from_id(ob.data)) {
    return true;
  }
  const Key *key = ob.data ? BKE_key_from_object(&ob) : nullptr;
  return key && key->adt;
}

static void capture(Object &ob, Snapshot &state, PyObject *details, const bool history)
{
  Row row{};
  row.uid = ob.id.session_uid;
  row.type = int(ob.type);
  row.slots = ob.totcol;
  std::copy_n(ob.loc, 3, row.transform.begin());
  std::copy_n(ob.rot, 3, row.transform.begin() + 3);
  std::copy_n(ob.scale, 3, row.transform.begin() + 6);
  if (history) {
    row.detail = !ob.modifiers.is_empty() || (ob.mode & OB_MODE_EDIT);
    if (ob.type == OB_MESH && ob.data) {
      row.mesh = counts(*reinterpret_cast<Mesh *>(ob.data));
    }
    /* BKE_object_material_get can write ob.totcol on stale linked slots. Read only. */
    const short *length = ob.totcol && ob.data ? BKE_object_material_len_p(&ob) : nullptr;
    Material ***slots = length ? BKE_object_material_array_p(&ob) : nullptr;
    for (int i = 0; length && i < std::min(int(*length), ob.totcol); i++) {
      Material **array = ob.matbits && ob.matbits[i] ? ob.mat : (slots ? *slots : nullptr);
      Material *mat = array ? array[i] : nullptr;
      if (mat && (ob.type != OB_GREASE_PENCIL || mat->gp_style)) {
        const int n = state.node_counts.lookup_or_add_cb(mat->id.session_uid, [&]() {
          return mat->nodetree ? mat->nodetree->nodes.count() : 0;
        });
        state.materials.add_overwrite(mat->id.name + 2, n);
      }
    }
  }
  else {
    row.detail = needs_animation(ob);
  }
  if (state.ordered) {
    if (row.detail && !append_id(details, ob.id)) {
      return;
    }
    state.linear.emplace_back(ob.id.name + 2, row);
    return;
  }
  const std::string name(ob.id.name + 2);
  if (row.detail || state.rows.contains(name)) {
    /* Last same-name ID wins, including when it has no detail. */
    if (!append_id(details, ob.id)) {
      return;
    }
    row.detail = true;
  }
  state.rows.add_overwrite(name, row);
}

static PyObject *pack(const Row &row)
{
  const auto &v = row.transform;
  return Py_BuildValue("(Iii(fff)(fff)(fff)(iii)i)",
                       row.uid,
                       row.type,
                       row.slots,
                       v[0],
                       v[1],
                       v[2],
                       v[3],
                       v[4],
                       v[5],
                       v[6],
                       v[7],
                       v[8],
                       row.mesh[0],
                       row.mesh[1],
                       row.mesh[3],
                       int(row.detail));
}

/* Materialize only unequal rows and the owners requiring Python details. */
static PyObject *difference(const Snapshot &state, const Snapshot &other)
{
  PyObject *result = PyDict_New();
  if (!result) {
    return nullptr;
  }
  /* Try matching both ends first. A single insertion or deletion only shifts
   * indices. A rename or reorder needs an exact lookup, never a guessed match. */
  Map<StringRef, const Row *> index;
  const auto lookup = [&](const std::string &name, size_t i) -> const Row * {
    if (!other.ordered) {
      return other.rows.lookup_ptr(name);
    }
    const auto &rows = other.linear;
    if (i < rows.size() && rows[i].first == name) {
      return &rows[i].second;
    }
    const size_t remaining = state.linear.size() - i;
    if (remaining && remaining <= rows.size() && rows[rows.size() - remaining].first == name) {
      return &rows[rows.size() - remaining].second;
    }
    if (index.is_empty()) {
      for (const auto &entry : rows) {
        index.add_overwrite(StringRef(entry.first), &entry.second);
      }
    }
    return index.lookup_default(StringRef(name), nullptr);
  };
  const auto compare = [&](const std::string &name, const Row &row, size_t i) {
    const Row *other_row = lookup(name, i);
    if (other_row && row.matches(*other_row)) {
      return true;
    }
    PyObject *tuple = pack(row);
    const bool ok = tuple && PyDict_SetItemString(result, name.c_str(), tuple) == 0;
    Py_XDECREF(tuple);
    return ok;
  };
  for (size_t i = 0; i < state.linear.size(); i++) {
    if (!compare(state.linear[i].first, state.linear[i].second, i)) {
      Py_DECREF(result);
      return nullptr;
    }
  }
  for (const auto item : state.rows.items()) {
    if (!compare(item.key, item.value, 0)) {
      Py_DECREF(result);
      return nullptr;
    }
  }
  return result;
}

static PyObject *objects(Main &bmain, Scene *scene)
{
  auto state = std::make_unique<Snapshot>();
  PyObject *details = PyList_New(0);
  if (!details) {
    return nullptr;
  }
  if (scene) {
    FOREACH_SCENE_OBJECT_BEGIN (scene, ob) {
      if (!PyErr_Occurred()) {
        capture(*ob, *state, details, true);
      }
    }
    FOREACH_SCENE_OBJECT_END;
  }
  else {
    state->ordered = bmain.libraries.is_empty();
    for (Object &ob : bmain.objects) {
      capture(ob, *state, details, false);
      if (PyErr_Occurred()) {
        break;
      }
    }
  }
  if (PyErr_Occurred()) {
    Py_DECREF(details);
    return nullptr;
  }
  return Py_BuildValue("NN", wrap(std::move(state)), details);
}

static PyObject *materials(const Snapshot &state)
{
  PyObject *result = PyDict_New();
  if (!result) {
    return nullptr;
  }
  for (const auto item : state.materials.items()) {
    PyObject *count = PyLong_FromLong(item.value);
    if (!count || PyDict_SetItemString(result, item.key.c_str(), count) < 0) {
      Py_XDECREF(count);
      Py_DECREF(result);
      return nullptr;
    }
    Py_DECREF(count);
  }
  return result;
}

/* Same fields and same name-based sharing rule as scene_cost.py. */
static PyObject *geometry_cost(Scene *scene)
{
  Map<std::string, int> shared;
  int objects = 0, unique = 0, library = 0;
  long long faces = 0;
  FOREACH_SCENE_OBJECT_BEGIN (scene, ob) {
    objects++;
    library += IDP_GetPropertyFromGroup_null(ob->id.properties, "mixar_terrain_asset") != nullptr;
    if (ob->type != OB_MESH || !ob->data) {
      continue;
    }
    const Mesh &mesh = *reinterpret_cast<const Mesh *>(ob->data);
    bool own = false;
    for (int i = 0; ob->matbits && i < ob->totcol; i++) {
      own |= ob->matbits[i] != 0;
    }
    for (const ModifierData &mod : ob->modifiers) {
      own |= (mod.mode & eModifierMode_Render) != 0;
    }
    if (own) {
      unique++;
      faces += mesh.faces_num;
    }
    else if (shared.add(mesh.id.name + 2, mesh.faces_num)) {
      faces += mesh.faces_num;
    }
  }
  FOREACH_SCENE_OBJECT_END;
  return Py_BuildValue("{s:L,s:i,s:i,s:i,s:i}",
                       "unique_faces",
                       faces,
                       "objects",
                       objects,
                       "meshes",
                       unique + int(shared.size()),
                       "unique_objects",
                       unique,
                       "library_instances",
                       library);
}

static bool legacy_candidate(const Object &ob)
{
  if (ob.type == OB_MESH) {
    if (IDP_GetPropertyFromGroup_null(ob.id.properties, "3DGS_Mesh_Type")) {
      return true;
    }
    for (const ModifierData &md : ob.modifiers) {
      if (md.type == eModifierType_Nodes) {
        const auto &nodes = reinterpret_cast<const NodesModifierData &>(md);
        if (nodes.node_group && StringRef(nodes.node_group->id.name + 2).startswith("KIRI_3DGS")) {
          return true;
        }
      }
    }
  }
  else if (ob.type == OB_EMPTY) {
    if (IDP_GetPropertyFromGroup_null(ob.id.properties, "gaussian_data") ||
        IDP_GetPropertyFromGroup_null(ob.id.properties, "is_gaussian_splat"))
    {
      return true;
    }
  }
  else {
    return false;
  }
  return IDP_GetPropertyFromGroup_null(ob.id.properties, "wl_role") != nullptr;
}

static PyObject *candidates(Main &bmain, const std::string &op)
{
  PyObject *result = PyList_New(0);
  if (!result) {
    return nullptr;
  }
  for (Object &ob : bmain.objects) {
    const bool include = op == "legacy" ? legacy_candidate(ob) :
                         op == "edit"   ? ob.type == OB_MESH && (ob.mode & OB_MODE_EDIT) :
                                          ob.type == OB_POINTCLOUD;
    if (include && !append_id(result, ob.id)) {
      Py_DECREF(result);
      return nullptr;
    }
  }
  return result;
}

static Scene *find_scene(Main &bmain, const unsigned int uid)
{
  for (Scene &scene : bmain.scenes) {
    if (scene.id.session_uid == uid) {
      return &scene;
    }
  }
  return nullptr;
}

}  // namespace

PyObject *bpy_mixar_snapshot(PyObject * /*self*/, PyObject *args)
{
  const char *mode;
  unsigned int uid = 0;
  PyObject *a = Py_None, *b = Py_None;
  if (!PyArg_ParseTuple(args, "s|IOO", &mode, &uid, &a, &b)) {
    return nullptr;
  }
  if (!BLI_thread_is_main() || !G_MAIN) {
    return PyErr_Format(PyExc_RuntimeError, "Snapshot requires Main on the main thread");
  }
  const std::string op(mode);
  const Snapshot *state = a == Py_None ? nullptr : unwrap(a);
  if (PyErr_Occurred()) {
    return nullptr;
  }
  if (op == "selection" || op == "recalc") {
    /* Only used inside depsgraph_update_post, while the evaluated ID is live.
     * RNA's three public flags alone cannot distinguish a rename from a click. */
    const PointerRNA *ptr = pyrna_struct_as_ptr(b, RNA_ID);
    if (!ptr) {
      return nullptr;
    }
    const ID &id = *static_cast<const ID *>(ptr->data);
    if (op == "recalc") {
      return PyLong_FromUnsignedLong(id.recalc);
    }
    return PyBool_FromLong(mixar_selection_only(id.recalc, GS(id.name) == ID_SCE));
  }
  if (op == "row" && state && PyUnicode_Check(b)) {
    const char *name = PyUnicode_AsUTF8(b);
    if (!name) {
      return nullptr;
    }
    const Row *row = state->rows.lookup_ptr(name);
    if (row) {
      return pack(*row);
    }
    Py_RETURN_NONE;
  }
  Mixar_StallScope scope("snapshot", mode);
  if (op == "meshes") {
    return mesh_guard(*G_MAIN, state);
  }
  if (op == "agent") {
    return objects(*G_MAIN, nullptr);
  }
  if (op == "legacy" || op == "splats" || op == "edit") {
    return candidates(*G_MAIN, op);
  }
  if (op == "cost") {
    if (Scene *scene = find_scene(*G_MAIN, uid)) {
      return geometry_cost(scene);
    }
  }
  if (op == "history") {
    if (Scene *scene = find_scene(*G_MAIN, uid)) {
      return objects(*G_MAIN, scene);
    }
  }
  if (op == "materials" && state) {
    return materials(*state);
  }
  if (op == "diff" && state) {
    if (const Snapshot *other = unwrap(b)) {
      return difference(*state, *other);
    }
    return nullptr;
  }
  return PyErr_Format(PyExc_ValueError, "Unknown snapshot request or expired scene");
}

}  // namespace blender
