/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-3.0-or-later */

#pragma once

namespace blender {
struct PointerRNA;
struct rctf;
struct rcti;
}

namespace blender::ed::mixie {

/** Internal graph geometry shared by cache construction and pointer hit tests. */
bool moodboard_graph_string_prop_equals(PointerRNA *ptr, const char *name, const char *value);
bool moodboard_graph_media_rect(PointerRNA *item, rctf *r_rect);
/** Axis-aligned bounds of the four visible selection corners, in canvas units. */
rctf moodboard_rotated_bounds(const rctf &tile, float rotation_deg);
/** Canvas bounds for the screen-aligned title, rename field and media actions. */
rctf moodboard_media_header_bounds(PointerRNA *media, const rctf &tile);
/** Reserve room for a legible filename and all actions after projection to pixels. */
void moodboard_fit_media_header(rcti &projected, bool has_result_views);

}  // namespace blender::ed::mixie
