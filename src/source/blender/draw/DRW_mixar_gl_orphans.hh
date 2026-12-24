/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

namespace blender {
struct GPUContext;

/* Called by WM under its main context lock, only for GL. */
void DRW_mixar_gl_drain_idle(bool (*pending)(GPUContext *));
}  // namespace blender
