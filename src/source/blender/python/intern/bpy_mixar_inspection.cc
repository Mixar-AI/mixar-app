/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include <Python.h>

#include <algorithm>
#include <array>
#include <climits>
#include <cstdint>
#include <cstring>
#include <memory>
#include <string>

#include "BLI_bounds.hh"
#include "BLI_listbase.hh"
#include "BLI_threads.hh"
#include "BKE_collection.hh"
#include "BKE_context.hh"
#include "BKE_duplilist.hh"
#include "BKE_global.hh"
#include "BKE_idprop.hh"
#include "BKE_layer.hh"
#include "BKE_main.hh"
#include "BKE_mesh.hh"
#include "BKE_object.hh"
#include "BKE_scene.hh"
#include "BKE_scene_runtime.hh"
#include "DEG_document_update.hh"
#include "GPU_capabilities.hh"
#include "GPU_context.hh"
#include "DNA_collection_types.h"
#include "DNA_modifier_types.h"
#include "DEG_depsgraph_query.hh"
#include "DNA_layer_types.h"
#include "DNA_mesh_types.h"
#include "DNA_object_types.h"
#include "DNA_scene_types.h"
#include "DNA_windowmanager_types.h"
#include "bpy_capi_utils.hh"
#include "bpy_rna.hh"
#include "RNA_prototypes.hh"
#include "WM_stall_monitor.hh"

namespace blender {
namespace {

/* Keep the float products and double accumulator of mathutils Matrix @ Vector. */
float3 transform(const float4x4 &matrix, const float3 &v)
{
  float3 point;
  for (int i = 0; i < 3; i++) {
    double dot = 0;
    for (int j = 0; j < 3; j++) {
      dot += double(matrix[j][i] * v[j]);
    }
    point[i] = float(dot + matrix[3][i]);
  }
  return point;
}

using Corners = std::array<float3, 8>;
/* NumPy reads sequential fields with no padding, including the 100-byte
 * instance and 16-byte vertex records. No native struct crosses the ABI. */
static_assert(sizeof(unsigned int) == 4);
static_assert(sizeof(ID::session_uid) == 4);
static_assert(sizeof(float3) == 12);
static_assert(sizeof(Corners) == 96);

Corners world_bounds(Object &ob, const float4x4 &matrix)
{
  Corners points;
  if (const auto box = BKE_object_boundbox_eval_cached_get(&ob)) {
    points = bounds::corners(*box);
  }
  else {
    points.fill(float3(0));
  }
  for (float3 &p : points) {
    p = transform(matrix, p);
  }
  return points;
}

template<typename T> void append(std::string &dst, const T &value)
{
  dst.append(reinterpret_cast<const char *>(&value), sizeof(value));
}

PyObject *bytes(const std::string &data)
{
  return PyBytes_FromStringAndSize(data.data(), Py_ssize_t(data.size()));
}

PyObject *capture(bContext *C, Scene *scene)
{
  ViewLayer *layer = CTX_data_view_layer(C);
  if (scene != CTX_data_scene(C) || !layer || BLI_findindex(&scene->view_layers, layer) < 0) {
    return PyErr_Format(PyExc_ValueError, "Missing inspection view layer");
  }
  if (!BKE_view_layer_synced_ensure(*G_MAIN, scene, layer)) {
    return PyErr_Format(PyExc_RuntimeError, "Cannot synchronize inspection source");
  }
  const View3D *view = CTX_wm_view3d(C);
  std::string rows, names, points, order, instances;
  Set<unsigned int> owners, members;
  FOREACH_SCENE_OBJECT_BEGIN (scene, ob) {
    members.add(ob->id.session_uid);
    const Base *base = BKE_view_layer_base_find(layer, ob);
    const bool visible = base && BASE_VISIBLE(view, base);
    append(order, ob->id.session_uid);
    append(order, uint32_t(visible));
    if (visible && (ob->transflag & OB_DUPLICOLLECTION)) {
      owners.add(ob->id.session_uid);
    }
  }
  FOREACH_SCENE_OBJECT_END;

  /* File order determines sibling order. Descendants need not belong to the scene. */
  const size_t member_count = size_t(members.size());
  rows.reserve(member_count * 12);
  names.reserve(member_count * 16);
  points.reserve(member_count * sizeof(Corners));
  for (Object &ob : G_MAIN->objects) {
    const bool geometry = OB_TYPE_IS_GEOMETRY(ob.type) &&
                          (members.contains(ob.id.session_uid) || (ob.parent && ob.type == OB_MESH));
    const uint32_t flags = (ob.type == OB_MESH ? 1 : 0) | (geometry ? 2 : 0) |
                           (ELEM(ob.type, OB_LAMP, OB_CAMERA) ? 4 : 0) |
                           (ob.visibility_flag & OB_HIDE_RENDER ? 8 : 0);
    append(rows, ob.id.session_uid);
    append(rows, ob.parent ? ob.parent->id.session_uid : 0u);
    append(rows, flags);
    names.append(ob.id.name + 2);
    names.push_back('\0');
    if (flags & 2) {
      append(points, world_bounds(ob, ob.object_to_world()));
    }
  }
  if (!owners.is_empty()) {
    DEGObjectIterSettings settings{};
    settings.depsgraph = CTX_data_ensure_evaluated_depsgraph(C);
    settings.flags = DEG_OBJECT_ITER_FOR_RENDER_ENGINE_FLAGS;
    DEGObjectIterData data{&settings, settings.depsgraph, int(settings.flags)};
    BLI_Iterator iter{};
    iter.valid = true;
    DEG_iterator_objects_begin(&iter, &data);
    for (; iter.valid; DEG_iterator_objects_next(&iter)) {
      auto *ob = static_cast<Object *>(iter.current);
      if (!data.dupli_object_current || !data.dupli_parent ||
          ELEM(ob->type, OB_EMPTY, OB_CAMERA, OB_LAMP) ||
          !(BKE_object_visibility(ob, data.eval_mode) & OB_VISIBLE_SELF))
      {
        continue;
      }
      const ID *owner = DEG_get_original_id(&data.dupli_parent->id);
      if (owners.contains(owner->session_uid)) {
        append(instances, owner->session_uid);
        append(instances, world_bounds(*ob, float4x4(data.dupli_object_current->mat)));
      }
    }
    DEG_iterator_objects_end(&iter);
  }
  return Py_BuildValue(
      "NNNNN", bytes(rows), bytes(names), bytes(points), bytes(order), bytes(instances));
}

PyObject *samples(const Set<unsigned int> &ids)
{
  std::string result;
  for (const Object &ob : G_MAIN->objects) {
    if (!ids.contains(ob.id.session_uid) || ob.type != OB_MESH || !ob.data) {
      continue;
    }
    const auto vertices = reinterpret_cast<const Mesh *>(ob.data)->vert_positions();
    const int64_t step = std::max<int64_t>(1, vertices.size() / 80);
    for (int64_t i = 0; i < vertices.size(); i += step) {
      append(result, ob.id.session_uid);
      append(result, transform(ob.object_to_world(), vertices[i]));
    }
  }
  return bytes(result);
}

/* Count the union of renderable bases, including members of retained collection
 * instances. Deduplicate only after masking, using the original mesh identity. */
PyObject *faces(Scene &scene, const Set<unsigned int> &hidden, const char *layer_name)
{
  Set<const Object *> visited;
  Set<const void *> shared;
  int64_t total = 0;
  auto count = [&](auto &self, const Object &ob) -> void {
    if (hidden.contains(ob.id.session_uid) || (ob.visibility_flag & OB_HIDE_RENDER) ||
        !visited.add(&ob))
    {
      return;
    }
    if ((ob.transflag & OB_DUPLICOLLECTION) && ob.instance_collection) {
      for (const Base &base : BKE_collection_object_cache_get(ob.instance_collection)) {
        if (base.flag & BASE_ENABLED_RENDER) {
          self(self, *base.object);
        }
      }
    }
    if (ob.type != OB_MESH || !ob.data) {
      return;
    }
    bool own = false;
    for (int i = 0; ob.matbits && i < ob.totcol; i++) {
      own |= ob.matbits[i] != 0;
    }
    for (const ModifierData &modifier : ob.modifiers) {
      own |= (modifier.mode & eModifierMode_Render) != 0;
    }
    if (own || shared.add(ob.data)) {
      total += reinterpret_cast<const Mesh *>(ob.data)->faces_num;
    }
  };
  ViewLayer *single = nullptr;
  if (scene.r.scemode & R_SINGLE_LAYER) {
    single = BKE_view_layer_find(&scene, layer_name);
    if (!single) {
      single = scene.view_layers.first();
    }
  }
  for (ViewLayer &layer : scene.view_layers) {
    if (single ? single != &layer : !(layer.flag & VIEW_LAYER_RENDER)) {
      continue;
    }
    if (!BKE_view_layer_synced_ensure(*G_MAIN, &scene, &layer)) {
      return PyErr_Format(PyExc_RuntimeError, "Cannot read inspection render bases");
    }
    for (const Base *base : layer.object_bases_array()) {
      if (base->flag & BASE_ENABLED_RENDER) {
        count(count, *base->object);
      }
    }
  }
  return PyLong_FromLongLong(total);
}

}  // namespace

PyObject *bpy_mixar_inspection(PyObject *, PyObject *args)
{
  const char *mode;
  unsigned int uid;
  PyObject *buffer = nullptr;
  if (!PyArg_ParseTuple(args, "sI|O", &mode, &uid, &buffer)) {
    return nullptr;
  }
  if (!BLI_thread_is_main() || !G_MAIN || !BPY_context_get()) {
    return PyErr_Format(PyExc_RuntimeError, "Inspection requires the main thread");
  }
  if (STREQ(mode, "changed") && buffer) {
    const PointerRNA *ptr = pyrna_struct_as_ptr(buffer, RNA_Depsgraph);
    if (!ptr) {
      return nullptr;
    }
    return PyBool_FromLong(DEG_document_updated(static_cast<const Depsgraph *>(ptr->data)));
  }
  Mixar_StallScope scope("inspection", mode);
  if (STREQ(mode, "gpu_memory")) {
    if (!G.background && GPU_context_active_get() && GPU_mem_stats_supported()) {
      int total_kb = 0, free_kb = -1;
      GPU_mem_stats_get(&total_kb, &free_kb);
      if (free_kb >= 0 && (total_kb > 0 || free_kb > 0)) {
        return PyLong_FromLongLong(int64_t(free_kb) * 1024);
      }
    }
    Py_RETURN_NONE;
  }
  if (STREQ(mode, "at_least")) {
    /* Main uses a linked list. A length query would traverse every ID. */
    return PyBool_FromLong(uid == 0 || (uid <= static_cast<unsigned int>(INT_MAX) &&
                                        BLI_findlink(&G_MAIN->objects, int(uid - 1)) != nullptr));
  }
  for (Scene &scene : G_MAIN->scenes) {
    if (scene.id.session_uid != uid || !scene.runtime) {
      continue;
    }
    if (STREQ(mode, "capture")) {
      return capture(BPY_context_get(), &scene);
    }
    if (STREQ(mode, "link") || STREQ(mode, "mask")) {
      if (G.is_rendering || !STRPREFIX(scene.id.name + 2, "~Mixar agent render") ||
          &scene == CTX_data_scene(BPY_context_get()))
      {
        break;
      }
      for (const wmWindowManager &wm : G_MAIN->wm) {
        for (const wmWindow &window : wm.windows) {
          if (window.scene == &scene) {
            return PyErr_Format(PyExc_ValueError, "Inspection scene must be private");
          }
        }
      }
    }
    if (STREQ(mode, "link") && buffer && scene.runtime->inspection_hidden) {
      const PointerRNA *ptr = pyrna_struct_as_ptr(buffer, RNA_Object);
      if (!ptr) {
        return nullptr;
      }
      Object *ob = static_cast<Object *>(ptr->data);
      if (!ob || !ELEM(ob->type, OB_CAMERA, OB_LAMP) || ob->id.us != 0 ||
          !STRPREFIX(ob->id.name + 2, "_rv_") ||
          (ob->id.tag & (ID_TAG_NO_MAIN | ID_TAG_TEMP_MAIN)) ||
          BLI_findindex(&G_MAIN->objects, ob) < 0)
      {
        break;
      }
      /* Only the private master gains a member. A global resync would
       * invalidate every window's layer and every viewport graph. */
      BKE_layer_collection_resync_forbid(*G_MAIN);
      const bool linked = BKE_collection_object_add_notest(G_MAIN, scene.master_collection, ob);
      BKE_layer_collection_resync_allow(*G_MAIN);
      /* This only tags the private layers. Synchronize once the rig is complete. */
      if (!linked || !BKE_scene_collection_sync(*G_MAIN, &scene)) {
        break;
      }
      Py_RETURN_NONE;
    }
    if (STREQ(mode, "camera")) {
      if (G.is_rendering || !scene.runtime->inspection_camera) {
        Py_RETURN_NONE;
      }
      const auto &camera = *scene.runtime->inspection_camera;
      return Py_BuildValue("y#y#i",
                           reinterpret_cast<const char *>(camera.world),
                           Py_ssize_t(sizeof(camera.world)),
                           reinterpret_cast<const char *>(camera.frame),
                           Py_ssize_t(sizeof(camera.frame)),
                           int(camera.ortho));
    }
    const char *layer_name = nullptr;
    if (STREQ(mode, "faces") && buffer && PyTuple_Check(buffer)) {
      PyObject *request = buffer;
      if (!PyArg_ParseTuple(request, "Os", &buffer, &layer_name)) {
        return nullptr;
      }
    }
    if (!buffer || !PyBytes_Check(buffer) || PyBytes_GET_SIZE(buffer) % 4) {
      break;
    }
    auto ids = std::make_unique<Set<unsigned int>>();
    const char *data = PyBytes_AS_STRING(buffer);
    for (Py_ssize_t i = 0; i < PyBytes_GET_SIZE(buffer); i += 4) {
      uint32_t id;
      memcpy(&id, data + i, sizeof(id));
      ids->add(id);
    }
    if (layer_name) {
      return faces(scene, *ids, layer_name);
    }
    if (STREQ(mode, "samples")) {
      return samples(*ids);
    }
    if (STREQ(mode, "mask") && !scene.runtime->inspection_hidden &&
        IDP_GetPropertyFromGroup_null(scene.id.properties, "mixar_internal_render_scene"))
    {
      scene.runtime->inspection_hidden = std::move(ids);
      /* Resolve timeline cuts at the captured time on the main thread.
       * The rig can still choose an explicit view or frame a focused copy. */
      if (Object *camera = BKE_scene_camera_switch_find(&scene, int(BKE_scene_ctime_get(&scene)))) {
        scene.camera = camera;
      }
      scene.r.mode |= R_NO_CAMERA_SWITCH;
      Py_RETURN_NONE;
    }
    break;
  }
  return PyErr_Format(PyExc_ValueError, "Invalid inspection request or expired scene");
}
}  // namespace blender
