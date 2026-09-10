/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "../../../sequencer/intern/cache/final_image_cache.hh"
#include "../../../sequencer/intern/prefetch.hh"
#include "../../BPY_parallel_diagnostic.hh"
#include "../bpy_task_admission.hh"
#include "BKE_global.hh"
#include "BKE_lib_id.hh"
#include "BKE_mixar_task_admission.hh"
#include "BKE_scene.hh"
#include "BLI_threads.h"
#include "DNA_scene_types.h"
#include "DNA_sequence_types.h"
#include "IMB_imbuf.hh"
#include "IMB_imbuf_types.hh"
#include "SEQ_add.hh"
#include "SEQ_prefetch.hh"
#include "SEQ_render.hh"
#include "SEQ_sequencer.hh"
#include <Python.h>
#include <cmath>

namespace {
bool denied() {
  BPYTaskHostScope host;
  bool valid = !host.enter() && PyErr_ExceptionMatches(PyExc_RuntimeError);
  PyErr_Clear();
  BPYTaskBatchScope batch;
  valid &= !batch.enter() && PyErr_ExceptionMatches(PyExc_RuntimeError);
  PyErr_Clear();
  return valid;
}
bool red_frame(Scene *scene) {
  ImBuf *frame = blender::seq::final_image_cache_get(scene, 2, 0, 0, {32, 32});
  if (!frame) {
    return false;
  }
  bool valid = frame->x == 32 && frame->y == 32;
  for (int i = 0; valid && i < frame->x * frame->y; ++i) {
    if (frame->float_buffer.data) {
      const float *rgba = frame->float_buffer.data + i * 4;
      valid &= std::abs(rgba[0] - 1) < 1e-6 && std::abs(rgba[1]) < 1e-6 &&
               std::abs(rgba[2]) < 1e-6 && std::abs(rgba[3] - 1) < 1e-6;
    } else if (frame->byte_buffer.data) {
      const unsigned char *rgba = frame->byte_buffer.data + i * 4;
      valid &= rgba[0] == 255 && rgba[1] == 0 && rgba[2] == 0 && rgba[3] == 255;
    } else {
      valid = false;
    }
  }
  IMB_freeImBuf(frame);
  return valid;
}
} // namespace

PyObject *bpy_mixar_task_prefetch_probe(PyObject *, PyObject *) {
  if (!BLI_thread_is_main() || !G.background ||
      !BPY_parallel_diagnostic_active() || BPY_parallel_source_active() ||
      BPY_task_host_active() || BPY_task_batch_active() ||
      BKE_mixar_task_admission().reserved_jobs() != 0) {
    PyErr_SetString(PyExc_RuntimeError,
                    "Prefetch probe requires idle fixed diagnostic Main");
    return nullptr;
  }
  using namespace blender::seq;
  bool valid = true;
  {
    BPYTaskHostScope host;
    if (!host.enter()) {
      return nullptr;
    }
    // Deliberately null: denial must happen before context/scene dereference.
    seq_prefetch_start(nullptr, 1);
    valid &= BKE_mixar_task_admission().reserved_jobs() == 0;
    BPYTaskBatchScope batch;
    if (!batch.enter()) {
      return nullptr;
    }
    seq_prefetch_start(nullptr, 1);
    valid &= BKE_mixar_task_admission().reserved_jobs() == 0;
  }

  Scene *scene = BKE_scene_add(G_MAIN, "MixarPrefetchAdmissionProbe");
  scene->r.sfra = 1;
  scene->r.efra = 5;
  Editing *ed = editing_ensure(scene);
  ed->cache_flag = SEQ_CACHE_PREFETCH_ENABLE | SEQ_CACHE_STORE_FINAL_OUT;
  LoadData load = {};
  add_load_data_init(&load, "Red admission probe", nullptr, 1, 1);
  load.effect.type = STRIP_TYPE_COLOR;
  load.effect.length = 5;
  Strip *strip = add_effect_strip(scene, &ed->seqbase, &load);
  if (!strip) {
    BKE_id_free(G_MAIN, scene);
    PyErr_SetString(PyExc_AssertionError,
                    "Prefetch probe strip creation failed");
    return nullptr;
  }
  auto *color = static_cast<SolidColorVars *>(strip->effectdata);
  color->col[0] = 1;
  color->col[1] = color->col[2] = 0;
  blender::seq::RenderData context;
  render_new_render_data(G_MAIN, nullptr, scene, 32, 32, SEQ_RENDER_SIZE_SCENE,
                         nullptr, &context);

  for (int run = 0; run < 2; ++run) {
    final_image_cache_clear(scene);
    seq_prefetch_start(&context, 1);
    valid &= ed->prefetch_job != nullptr &&
             BKE_mixar_task_admission().reserved_jobs() >= 1 && denied();
    // Each actual worker renders frame 2 before observing this stop request.
    prefetch_stop(scene);
    valid &= red_frame(scene) &&
             BKE_mixar_task_admission().reserved_jobs() == 1 && denied();
  }
  seq_prefetch_free(scene);
  valid &= ed->prefetch_job == nullptr &&
           BKE_mixar_task_admission().reserved_jobs() == 0;
  {
    BPYTaskHostScope recovered;
    valid &= recovered.enter();
  }
  seq_prefetch_start(&context, 1);
  valid &= ed->prefetch_job != nullptr &&
           BKE_mixar_task_admission().reserved_jobs() >= 1 && denied();
  // Scene destruction owns the final job stop/join/evaluated-data cleanup.
  BKE_id_free(G_MAIN, scene);
  valid &= BKE_mixar_task_admission().reserved_jobs() == 0;
  if (!valid) {
    PyErr_SetString(PyExc_AssertionError,
                    "Native prefetch admission probe failed");
    return nullptr;
  }
  BPYTaskHostScope recovered;
  if (!recovered.enter()) {
    return nullptr;
  }
  Py_RETURN_TRUE;
}
