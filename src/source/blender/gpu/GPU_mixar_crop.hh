/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include "GPU_framebuffer.hh"

namespace blender {
/** Copy a bottom-left-origin color rectangle the size of the destination, without scaling. */
bool GPU_mixar_color_crop(gpu::FrameBuffer *src, gpu::FrameBuffer *dst, int x, int y);
}
