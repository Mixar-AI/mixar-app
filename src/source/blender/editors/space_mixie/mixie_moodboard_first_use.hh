/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

namespace blender {
struct ARegion;
struct bContext;
struct Scene;
namespace ed::mixie {
/** The empty-board guide and first-card framing share the same content test. */
bool moodboard_has_non_action_content(Scene *scene);
void moodboard_first_use_draw(const bContext *C, ARegion *region);
}  // namespace ed::mixie
}  // namespace blender
