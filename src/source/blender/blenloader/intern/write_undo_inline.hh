/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/* Native probe overloads. These nested records are emitted directly by
 * object_blend_write and BKE_animdata_blend_write. They borrow no cache,
 * call no simulation writer and require no cleanup of the live owner. */
namespace write_ranges {

static bool inline_animation(AnimData *adt)
{
  return !adt || (adt->drivers.is_empty() && adt->overrides.is_empty() &&
                  adt->nla_tracks.is_empty());
}

static bool inline_stack(const ListBaseT<ModifierData> &stack)
{
  for (const ModifierData &md : stack) {
    if (md.system_properties ||
        !ELEM(md.type, eModifierType_Subsurf, eModifierType_Mirror, eModifierType_Bevel,
              eModifierType_Solidify, eModifierType_Array, eModifierType_Triangulate,
              eModifierType_WeightedNormal, eModifierType_Decimate, eModifierType_Weld,
              eModifierType_Armature))
    {
      return false;
    }
    const ModifierTypeInfo *info = BKE_modifier_get_info(md.type);
    if (!info || info->blend_write) {
      return false;
    }
  }
  return true;
}

}  // namespace write_ranges
