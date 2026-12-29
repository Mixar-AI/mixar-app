/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

namespace blender {
struct GPUContext;

/* OpenGL backend only. A null query checks all owners without taking a lock. */
bool GPU_mixar_gl_buffers_pending(GPUContext *context = nullptr);
void GPU_mixar_gl_buffers_drain();
}  // namespace blender
