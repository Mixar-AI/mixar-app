/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include "DNA_ID.h"

namespace blender {

/* Blender can copy the Scene to evaluate a selection. A copy by itself is ambiguous,
 * and BASE_FLAGS alone also covers hide and local view. Never mask a parameter,
 * hierarchy or frame change, even if it was flushed together with a click. */
constexpr bool mixar_selection_only(const unsigned int flags, const bool scene)
{
  constexpr unsigned int selection = ID_RECALC_SELECT | ID_RECALC_BASE_FLAGS;
  if (scene) {
    return (flags & ID_RECALC_SELECT) != 0 && (flags & ~(selection | ID_RECALC_SYNC_TO_EVAL)) == 0;
  }
  return (flags & selection) != 0 && (flags & ~selection) == 0;
}

}  // namespace blender
