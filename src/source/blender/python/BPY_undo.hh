/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include "BLI_span.hh"

namespace blender {
struct ID;

/* Release cached Python views of committed undo replacements together. */
void BPY_undo_release_views(Span<ID *> owners);
}  // namespace blender
