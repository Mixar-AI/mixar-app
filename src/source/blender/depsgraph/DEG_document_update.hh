/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

namespace blender {
struct Depsgraph;
struct Main;
struct ID;

/* Query during depsgraph_update_post, before the graph clears its recalc flags. */
bool DEG_document_updated(const Depsgraph *graph);
void DEG_document_id_removed(Main *bmain, const ID &id);
}  // namespace blender
