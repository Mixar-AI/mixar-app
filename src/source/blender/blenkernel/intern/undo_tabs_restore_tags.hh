/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/* A foreign memfile push consumes the directional tags of every tab.
 * Supply the affected components independently of those tags, including
 * when a script made the change without any tag. Never manufacture a
 * source reload, a time change or a particle reset. */
unsigned int BKE_undo_tabs_restore_flags(const ID &id)
{
  const unsigned int base = ID_RECALC_SYNC_TO_EVAL | ID_RECALC_PARAMETERS;
  switch (id.id_type()) {
    case ID_OB:
      return base | ID_RECALC_GEOMETRY | ID_RECALC_TRANSFORM | ID_RECALC_SHADING |
             ID_RECALC_BASE_FLAGS;
    case ID_ME:
      return base | ID_RECALC_GEOMETRY | ID_RECALC_SHADING;
    case ID_GR:
    case ID_CU_LEGACY:
    case ID_CV:
    case ID_LT:
    case ID_MB:
    case ID_PT:
    case ID_VO:
    case ID_GP:
      return base | ID_RECALC_GEOMETRY;
    case ID_NT:
      return base | ID_RECALC_SHADING | ID_RECALC_NTREE_OUTPUT;
    case ID_MA:
    case ID_LA:
    case ID_WO:
    case ID_TE:
      return base | ID_RECALC_SHADING;
    case ID_AC:
      return base | ID_RECALC_ANIMATION;
    default:
      return base;
  }
}

/* Key has no geometry component. Tag its owning geometry, which
 * propagates to every object using that data, even for a silent edit. */
void BKE_undo_tabs_tag_key_owner(Main *main, ID &id)
{
  if (ID *owner = id_cast<Key *>(&id)->from) {
    DEG_id_tag_update_ex(main, owner, ID_RECALC_GEOMETRY | ID_RECALC_SYNC_TO_EVAL);
  }
}
