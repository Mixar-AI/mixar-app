/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-3.0-or-later */

#include <Python.h>
#import <Foundation/Foundation.h>

namespace blender {

PyObject *bpy_mixar_agent_activity(PyObject * /*self*/, PyObject *callback)
{
  /* The synchronous block keeps the GIL and thread context. Foundation ends the
   * activity even when the callback returns nullptr with a Python exception. */
  __block PyObject *result = nullptr;
  [[NSProcessInfo processInfo]
      performActivityWithOptions:NSActivityUserInitiatedAllowingIdleSystemSleep
                          reason:@"Mixar agent script"
                      usingBlock:^{
                        result = PyObject_CallNoArgs(callback);
                      }];
  return result;
}

}  // namespace blender
