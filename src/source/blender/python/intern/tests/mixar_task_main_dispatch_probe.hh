/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once
#include "BLI_mixar_native_access.hh"
bool BPY_task_main_dispatch_probe(blender::mixar::parallel::NativeHandle owner,
                                  uint64_t epoch);
