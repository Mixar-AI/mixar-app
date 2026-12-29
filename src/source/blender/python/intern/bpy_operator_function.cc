/* SPDX-FileCopyrightText: 2023 Blender Authors
 * SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup pythonintern
 *
 * This file implements the #BPyOpFunction type,
 * a Python C-API implementation of a callable Blender operator.
 */

#include <Python.h>
#include <optional>

#include "DNA_windowmanager_types.h"
#include "RNA_types.hh"

#include "BLI_listbase.hh"
#include "BLI_string.hh"

#include "../generic/py_capi_rna.hh"
#include "../generic/py_capi_utils.hh"
#include "../generic/python_compat.hh" /* IWYU pragma: keep. */

#include "BPY_extern.hh"
#include "bpy_capi_utils.hh"
#include "bpy_operator_function.hh"
#include "bpy_rna.hh" /* for setting argument properties & type method `get_rna_type`. */

#include "RNA_access.hh"
#include "RNA_enum_types.hh"
#include "RNA_prototypes.hh"

#include "WM_api.hh"
#include "WM_types.hh"

#include "MEM_guardedalloc.h"

#include "BKE_context.hh"
#include "BKE_layer.hh"
#include "BKE_main.hh"
#include "BKE_report.hh"
#include "BKE_scene.hh"
/* MIXAR inspection includes begin */
#include "BKE_collection.hh"
#include "DNA_collection_types.h"
#include "DNA_layer_types.h"
#include "BKE_scene_runtime.hh"
#include "BLI_threads.hh"
#include "WM_stall_monitor.hh"
/* MIXAR inspection includes end */

#include "DNA_scene_types.h"

#include "DEG_depsgraph.hh"

#include "CLG_log.h"

namespace blender {

/**
 * A callable operator.
 *
 * Exposed by `bpy.ops.{module}.{operator}()` to allow Blender operators to be called from Python.
 */
struct BPyOpFunction {
  PyObject_HEAD
  /** Operator ID name (e.g., `OBJECT_OT_select_all`). */
  char idname[OP_MAX_TYPENAME];
};

/* so operators called can spawn threads which acquire the GIL */
#define BPY_RELEASE_GIL

/**
 * Convert a Blender-format operator name to Python-format, returning the buffer for inline use.
 */
static const char *opname_as_py(const char *opname, char opname_buf[OP_MAX_TYPENAME])
{
  WM_operator_py_idname(opname_buf, opname);
  return opname_buf;
}

/* -------------------------------------------------------------------- */
/** \name Private Utility Functions
 * \{ */

/**
 * Update view layer dependencies.
 * If there is no active view layer update all view layers.
 */
static void bpy_op_view_layer_update(bContext *C)
{
  /* MIXAR-2058 begin */
  /* MIXAR: no main-thread depsgraph update while a job thread owns the data, the same rule as
   * #wm_event_do_depsgraph. A render or bake locks the interface and the main loop stops
   * evaluating, but timers keep running, so a timer's `bpy.ops` call could evaluate the graph
   * the render thread was tagging; the likely cause of the #deg_graph_flush_updates crashes
   * reached from a timer's `bpy.ops` (mixar-backend#2058). Tags stay pending and the main loop
   * evaluates them once the lock is released; until then an operator run here sees the last
   * evaluated state. */
  if (CTX_wm_manager(C) && CTX_wm_interface_locked(C)) {
    return;
  }
  /* MIXAR-2058 end */

  Main *bmain = CTX_data_main(C);
  ViewLayer *view_layer = CTX_data_view_layer(C);

  BKE_main_view_layers_synced_ensure(bmain);

  /* None in background mode. */
  if (view_layer) {
    /* Update the active view layer. */
    Scene *scene = CTX_data_scene(C);
    Depsgraph *depsgraph = BKE_scene_ensure_depsgraph(bmain, scene, view_layer);
    if (depsgraph && !DEG_is_evaluating(depsgraph)) {
      DEG_make_active(depsgraph);
      BKE_scene_graph_update_tagged(depsgraph, bmain);
    }
  }
  else {
    /* No active view layer: update all view layers in all scenes. */
    for (Scene &scene_iter : bmain->scenes) {
      for (ViewLayer &vl : scene_iter.view_layers) {
        Depsgraph *depsgraph = BKE_scene_ensure_depsgraph(bmain, &scene_iter, &vl);
        if (depsgraph && !DEG_is_evaluating(depsgraph)) {
          DEG_make_active(depsgraph);
          BKE_scene_graph_update_tagged(depsgraph, bmain);
        }
      }
    }
  }
}

static bool bpy_op_parse_args(PyObject *args, const char **r_context_str, bool *r_is_undo)
{
  const char *C_exec = "EXEC_DEFAULT";
  bool C_undo = false;
  bool is_exec = false;
  bool is_undo_set = false;

  Py_ssize_t args_len = PyTuple_GET_SIZE(args);
  for (Py_ssize_t i = 0; i < args_len; i++) {
    PyObject *arg = PyTuple_GET_ITEM(args, i);

    if (!is_exec && PyUnicode_Check(arg)) {
      if (is_undo_set) {
        PyErr_SetString(PyExc_ValueError, "string arg must come before the boolean");
        return false;
      }
      C_exec = PyUnicode_AsUTF8(arg);
      is_exec = true;
    }
    else if ((r_is_undo != nullptr) && (!is_undo_set && (PyBool_Check(arg) || PyLong_Check(arg))))
    {
      C_undo = PyObject_IsTrue(arg);
      is_undo_set = true;
    }
    else {
      PyErr_SetString(PyExc_ValueError, "1-2 args execution context is supported");
      return false;
    }
  }

  *r_context_str = C_exec;
  if (r_is_undo) {
    *r_is_undo = C_undo;
  }
  return true;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Operator Function: Poll
 * \{ */

static PyObject *bpy_op_fn_poll_impl(const char *opname, const char *context_str)
{
  char opname_buf[OP_MAX_TYPENAME];
  wm::OpCallContext context = wm::OpCallContext::ExecDefault;

  /* XXX TODO: work out a better solution for passing on context,
   * could make a tuple from self and pack the name and Context into it. */
  bContext *C = BPY_context_get();

  if (C == nullptr) {
    PyErr_SetString(PyExc_RuntimeError, "Context is None, cannot poll any operators");
    return nullptr;
  }

  wmOperatorType *ot = WM_operatortype_find(opname, true);

  if (ot == nullptr) {
    PyErr_Format(PyExc_AttributeError,
                 "Polling operator \"bpy.ops.%s\" error, "
                 "could not be found",
                 opname_as_py(opname, opname_buf));
    return nullptr;
  }

  if (context_str) {
    int context_int = int(context);

    if (RNA_enum_value_from_id(rna_enum_operator_context_items, context_str, &context_int) == 0) {
      char *enum_str = pyrna_enum_repr(rna_enum_operator_context_items);
      PyErr_Format(PyExc_TypeError,
                   "Calling operator \"bpy.ops.%s.poll\" error, "
                   "expected a string enum in (%s)",
                   opname_as_py(opname, opname_buf),
                   enum_str);
      MEM_delete(enum_str);
      return nullptr;
    }
    /* Copy back to the properly typed enum. */
    context = wm::OpCallContext(context_int);
  }

  /* main purpose of this function */
  PyObject *ret = WM_operator_poll_context(C, ot, context) ? Py_True : Py_False;

  return Py_NewRef(ret);
}

PyDoc_STRVAR(
    /* Wrap. */
    bpy_op_fn_poll_doc,
    ".. method:: poll(context='EXEC_DEFAULT', /)\n"
    "\n"
    "Test if the operator can be executed in the current context.\n"
    "\n"
    ":param context: Execution context (optional)\n"
    ":type context: str\n"
    ":return: True if the operator can be executed\n"
    ":rtype: bool\n");
static PyObject *bpy_op_fn_poll(BPyOpFunction *self, PyObject *args)
{
  const char *context_str;
  if (!bpy_op_parse_args(args, &context_str, nullptr)) {
    return nullptr;
  }

  return bpy_op_fn_poll_impl(self->idname, context_str);
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Operator Function: Call
 * \{ */

static std::optional<wmOperatorStatus> bpy_op_fn_call_impl(const char *opname,
                                                           PyObject *kw,
                                                           const char *context_str,
                                                           bool is_undo)
{
  char opname_buf[OP_MAX_TYPENAME];
  wmOperatorType *ot;
  int error_val = 0;
  wmOperatorStatus retval = OPERATOR_CANCELLED;

  wm::OpCallContext context = wm::OpCallContext::ExecDefault;

  /* XXX TODO: work out a better solution for passing on context,
   * could make a tuple from self and pack the name and Context into it. */
  bContext *C = BPY_context_get();

  if (C == nullptr) {
    PyErr_SetString(PyExc_RuntimeError, "Context is None, cannot poll any operators");
    return std::nullopt;
  }

  ot = WM_operatortype_find(opname, true);

  if (ot == nullptr) {
    PyErr_Format(PyExc_AttributeError,
                 "Calling operator \"bpy.ops.%s\" error, "
                 "could not be found",
                 opname_as_py(opname, opname_buf));
    return std::nullopt;
  }

  if (!pyrna_write_check()) {
    PyErr_Format(PyExc_RuntimeError,
                 "Calling operator \"bpy.ops.%s\" error, "
                 "cannot modify blend data in this state (drawing/rendering)",
                 opname_as_py(opname, opname_buf));
    return std::nullopt;
  }

  if (context_str) {
    int context_int = int(context);

    if (RNA_enum_value_from_id(rna_enum_operator_context_items, context_str, &context_int) == 0) {
      char *enum_str = pyrna_enum_repr(rna_enum_operator_context_items);
      PyErr_Format(PyExc_TypeError,
                   "Calling operator \"bpy.ops.%s\" error, "
                   "expected a string enum in (%s)",
                   opname_as_py(opname, opname_buf),
                   enum_str);
      MEM_delete(enum_str);
      return std::nullopt;
    }
    /* Copy back to the properly typed enum. */
    context = wm::OpCallContext(context_int);
  }

  if (WM_operator_poll_context(C, ot, context) == false) {
    bool msg_free = false;
    const char *msg = CTX_wm_operator_poll_msg_get(C, &msg_free);
    PyErr_Format(PyExc_RuntimeError,
                 "Operator bpy.ops.%.200s.poll() %.200s",
                 opname_as_py(opname, opname_buf),
                 msg ? msg : "failed, context is incorrect");
    CTX_wm_operator_poll_msg_clear(C);
    if (msg_free) {
      MEM_delete(msg);
    }
    error_val = -1;
  }
  else {
    PointerRNA ptr = WM_operator_properties_create_ptr(ot);
    WM_operator_properties_sanitize(&ptr, false);

    if (kw && PyDict_Size(kw)) {
      error_val = pyrna_pydict_to_props(
          &ptr, kw, false, "Converting py args to operator properties:");
    }

    if (error_val == 0) {
      ReportList *reports;

      reports = MEM_new<ReportList>("wmOperatorReportList");

      /* Own so these don't move into global reports. */
      BKE_reports_init(reports, RPT_STORE | RPT_OP_HOLD | RPT_PRINT_HANDLED_BY_OWNER);

#ifdef BPY_RELEASE_GIL
      /* release GIL, since a thread could be started from an operator
       * that updates a driver */
      /* NOTE: I have not seen any examples of code that does this
       * so it may not be officially supported but seems to work ok. */
      {
        PyThreadState *ts = PyEval_SaveThread();
#endif

        retval = WM_operator_call_py(C, ot, context, &ptr, reports, is_undo);

#ifdef BPY_RELEASE_GIL
        /* regain GIL */
        PyEval_RestoreThread(ts);
      }
#endif

      error_val = BPy_reports_to_error(reports, PyExc_RuntimeError, false);

      /* operator output is nice to have in the terminal/console too */
      if (!reports->list.is_empty()) {
        /* Restore the print level as this is owned by the operator now. */
        eReportType level = eReportType(reports->printlevel);
        BKE_report_print_level_set(reports, CLG_quiet_get() ? RPT_WARNING : RPT_DEBUG);
        BPy_reports_write_stdout(reports, nullptr);
        BKE_report_print_level_set(reports, level);
      }

      BKE_reports_clear(reports);
      if ((reports->flag & RPT_FREE) == 0) {
        BKE_reports_free(reports);
        MEM_delete(reports);
      }
      else {
        /* The WM is now responsible for running the modal operator,
         * show reports in the info window. */
        reports->flag &= ~RPT_OP_HOLD;
      }
    }

    WM_operator_properties_free(&ptr);

#if 0
    /* if there is some way to know an operator takes args we should use this */
    {
      /* no props */
      if (kw != nullptr) {
        PyErr_Format(PyExc_AttributeError, "Operator \"%s\" does not take any args", opname);
        return std::nullopt;
      }

      WM_operator_name_call(C, opname, wm::OpCallContext::ExecDefault, nullptr, nullptr);
    }
#endif
  }

  if (error_val == -1) {
    return std::nullopt;
  }

  /* When calling `bpy.ops.wm.read_factory_settings()` `bpy.data's` main pointer
   * is freed by clear_globals(), further access will crash blender.
   * Setting context is not needed in this case, only calling because this
   * function corrects bpy.data (internal Main pointer) */
  BPY_modules_update();

  return retval;
}

static PyObject *bpy_op_fn_call(BPyOpFunction *self, PyObject *args, PyObject *kwargs)
{
  bContext *C = BPY_context_get();
  if (C == nullptr) [[unlikely]] {
    PyErr_SetString(PyExc_RuntimeError, "Context is None, cannot call an operator");
    return nullptr;
  }

  /* Validate keyword argument keys are strings, since Python's `tp_call`
   * does not enforce this (unlike regular Python function calls). */
  if (kwargs && !PyC_Dict_CheckKeysAreStrings(kwargs)) {
    PyErr_SetString(PyExc_TypeError, "keywords must be strings");
    return nullptr;
  }

  /* Store the window manager before operator execution to check if it changes. */
  wmWindowManager *wm = CTX_wm_manager(C);

  /* Parse the user's positional args (context string, undo boolean)
   * before forwarding to `bpy_op_fn_call_impl` which expects strict types. */
  const char *context_str;
  bool is_undo;
  if (!bpy_op_parse_args(args, &context_str, &is_undo)) {
    return nullptr;
  }

  /* Pre-call view-layer update.
   *
   * Run to account for any RNA values the user changes.
   * NOTE: We only update active view-layer, since that's what
   * operators are supposed to operate on. There might be some
   * corner cases when operator need a full scene update though. */
  /* MIXAR inspection begin */
  const Scene *render_scene = STREQ(self->idname, "RENDER_OT_render") ? CTX_data_scene(C) : nullptr;
  const bool inspection = render_scene && render_scene->runtime &&
                          render_scene->runtime->inspection_hidden;
  if (inspection) {
    if (!BLI_thread_is_main() || (wm && CTX_wm_interface_locked(C))) {
      return PyErr_Format(PyExc_RuntimeError, "Inspection requires an unlocked main thread");
    }
    Mixar_StallScope scope("inspection", "render_sync");
    /* Keep the sync part of bpy_op_view_layer_update. The pipeline copies all layers
     * without Main and strips their bases. A dirty copy would recreate bases after
     * base_orig assignment. The engine can also pull in other scenes on frame change. */
    if (!render_scene->master_collection || !BKE_main_view_layers_synced_ensure(CTX_data_main(C))) {
      return PyErr_Format(PyExc_RuntimeError, "Cannot synchronize inspection view layers");
    }
    /* Rig links invalidate both membership caches and each layer's base array.
     * Build them once, after the final link, without evaluating a viewport graph
     * that would write back to shared objects before the render mask applies. */
    for (const ViewLayer &layer : render_scene->view_layers) {
      layer.object_bases_array();
    }
    BKE_collection_object_cache_get(render_scene->master_collection);
    BKE_collection_object_cache_instanced_get(render_scene->master_collection);
    /* Publish only after the final rig sync. The private copy is single-use,
     * including on cancellation or failed dispatch. Its runtime dies with it. */
    render_scene->master_collection->runtime->inspection_frozen = true;
    for (const ViewLayer &layer : render_scene->view_layers) {
      layer.runtime->inspection_frozen = true;
    }
  }
  else {
    bpy_op_view_layer_update(C);
  }
  /* MIXAR inspection end */

  std::optional<wmOperatorStatus> result = bpy_op_fn_call_impl(
      self->idname, kwargs, context_str, is_undo);

  if (!result) {
    return nullptr;
  }

  /* Post-call: if operator finished and window manager unchanged, update view-layer again. */
  /* MIXAR inspection: synchronous renders also have no private viewport to update. */
  if (!inspection && (*result & OPERATOR_FINISHED) && CTX_wm_manager(C) == wm) {
    bpy_op_view_layer_update(C);
  }

  /* Return `retval` flag as a set. */
  return pyrna_enum_bitfield_as_set(rna_enum_operator_return_items, int(*result));
}

/** \} */

#include "bpy_operator_methods.inc"
