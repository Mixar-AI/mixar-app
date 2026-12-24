/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include "BLI_mixar_draw_retain.hh"

namespace blender {
struct DrawEngine;
namespace workbench {
bool retain_has_surfaces(DrawEngine &engine);
void retain_refresh(DrawEngine &engine);
}  // namespace workbench
namespace draw::overlay {
void retain_refresh(DrawEngine &engine);
}
}  // namespace blender
