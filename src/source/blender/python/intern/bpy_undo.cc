/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include <Python.h>

#include "BKE_lib_id.hh"
#include "BKE_undo_profile.hh"
#include "BPY_undo.hh"
#include "DNA_ID.h"

namespace blender {

/* Operators invoked from Python release the GIL. A cached RNA wrapper
 * normally reacquires and drops it for every owner. Keep the nested
 * Ensure/Release pairs local to one acquisition, outside the ID swaps.
 * No deferred decrefs or stale wrapper pointers cross publication. */
void BPY_undo_release_views(Span<ID *> owners)
{
  UndoProfile timer;
  const PyGILState_STATE state = PyGILState_Ensure();
  timer.mark("swap_python_wait");
  for (ID *owner : owners) {
    BKE_libblock_free_data_py(owner);
    owner->py_instance = nullptr;
  }
  PyGILState_Release(state);
  timer.mark("swap_python_release");
}

}  // namespace blender
