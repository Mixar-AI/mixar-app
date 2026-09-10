/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** Standalone native stage-1 tests. See docs/parallel-bpy-native-tests.md.
 * These exercise cooperative resource ownership, not Blender or Python safety. */
#include "mixar_task_access_test_support.hh"

int main()
{
  blender::mixar::parallel::tests::test_lifecycle();
  blender::mixar::parallel::tests::test_concurrency();
  return 0;
}
