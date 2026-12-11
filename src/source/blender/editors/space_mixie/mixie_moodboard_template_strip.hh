/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** Scrollable node-template strip shared by both Moodboard canvas hosts.
 *
 * Every available template is laid out in one row. The row scrolls
 * horizontally (wheel, trackpad, or the arrow buttons at either end); the
 * button cut by an edge fades into the canvas so more content reads as
 * reachable. Scroll state is per host region and runtime-only. */

#include "DNA_vec_types.h"

namespace blender {
struct ARegion;
struct ScrArea;
struct wmEvent;
struct wmKeyConfig;
struct wmOperatorType;
struct wmWindow;
struct wmWindowManager;
}  // namespace blender

namespace blender::ui {
struct Block;
}

namespace blender::ed::mixie {

/** Which arrow buttons the strip shows this frame, in region pixels. */
struct MoodboardTemplateStripArrows {
  bool prev = false;
  bool next = false;
  rcti prev_rect = {};
  rcti next_rect = {};
};

/** The horizontal offset the next strip layout starts from. */
float moodboard_template_strip_scroll(const ARegion *region);

/**
 * Called once the template block's layout is resolved (laid out at
 * `strip.xmin - scroll`). Clamps the scroll to the content, shifts the block
 * when the clamp moved it, records button edges for arrow paging and clips the
 * block to the part of `strip` the arrows leave free.
 */
MoodboardTemplateStripArrows moodboard_template_strip_resolve(ARegion *region,
                                                              ui::Block *block,
                                                              const rcti &strip,
                                                              const rctf &bounds);

/** Paint the edge fades over the cut-off buttons (after the block draws). */
void moodboard_template_strip_draw_fades(const ARegion *region);

/** Handler for wheel and trackpad scrolling, ahead of canvas zoom/pan. */
void moodboard_template_strip_handlers_add(wmWindowManager *wm, ARegion *region);
void moodboard_template_strip_keymap(wmKeyConfig *keyconf);

void MIXIE_OT_moodboard_template_scroll(wmOperatorType *ot);

}  // namespace blender::ed::mixie
