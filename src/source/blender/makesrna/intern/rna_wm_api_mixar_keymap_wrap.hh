/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** Checked overloads of the key-map RNA functions that upstream defines without a report list.
 * Included by rna_wm_api.cc, after the functions they wrap. */
#pragma once

#ifdef RNA_RUNTIME
#  include "rna_wm_api_mixar_keymap.hh"

namespace blender {

/* A refusal needs a report list, and these functions have none upstream. The overlay may only
 * add to upstream's file, so each gets an overload that takes the list: the RNA definition sets
 * `FUNC_USE_REPORTS` next to it, which makes the generated call pass the list and so reach the
 * overload. It checks the references, then runs upstream's function unchanged. */

static bool rna_KeyMapItem_compare(wmKeyMapItem *k1, ReportList *reports, wmKeyMapItem *k2)
{
  if (!rna_mixar_keymap_item_valid(nullptr, k1, reports) ||
      !rna_mixar_keymap_item_valid(nullptr, k2, reports))
  {
    return false;
  }
  return rna_KeyMapItem_compare(k1, k2);
}

static void rna_KeyMapItem_to_string(wmKeyMapItem *kmi,
                                     ReportList *reports,
                                     bool compact,
                                     char *result)
{
  if (!rna_mixar_keymap_item_valid(nullptr, kmi, reports)) {
    result[0] = '\0';
    return;
  }
  rna_KeyMapItem_to_string(kmi, compact, result);
}

static wmKeyMap *rna_keymap_active(wmKeyMap *km, bContext *C, ReportList *reports)
{
  if (!rna_mixar_keymap_valid(km, reports)) {
    return nullptr;
  }
  return rna_keymap_active(km, C);
}

static void rna_keymap_restore_to_default(wmKeyMap *km, bContext *C, ReportList *reports)
{
  if (!rna_mixar_keymap_valid(km, reports)) {
    return;
  }
  rna_keymap_restore_to_default(km, C);
}

static void rna_keymap_restore_item_to_default(wmKeyMap *km,
                                               bContext *C,
                                               ReportList *reports,
                                               wmKeyMapItem *kmi)
{
  if (!rna_mixar_keymap_valid(km, reports) || !rna_mixar_keymap_item_valid(km, kmi, reports)) {
    return;
  }
  rna_keymap_restore_item_to_default(km, C, kmi);
}

/* `KeyMapItems.from_id` is bound to the window manager's function itself, so the overload has
 * to carry its name. */
static wmKeyMapItem *WM_keymap_item_find_id(wmKeyMap *km, ReportList *reports, int id)
{
  if (!rna_mixar_keymap_valid(km, reports)) {
    return nullptr;
  }
  return WM_keymap_item_find_id(km, id);
}

static PointerRNA rna_KeyMap_item_find_from_operator(ID *id,
                                                     wmKeyMap *km,
                                                     ReportList *reports,
                                                     const char *idname,
                                                     PointerRNA *properties,
                                                     int include_mask,
                                                     int exclude_mask)
{
  if (!rna_mixar_keymap_valid(km, reports)) {
    return {};
  }
  return rna_KeyMap_item_find_from_operator(
      id, km, idname, properties, include_mask, exclude_mask);
}

static PointerRNA rna_KeyMap_item_match_event(
    ID *id, wmKeyMap *km, bContext *C, ReportList *reports, wmEvent *event)
{
  if (!rna_mixar_keymap_valid(km, reports)) {
    return {};
  }
  return rna_KeyMap_item_match_event(id, km, C, event);
}

static wmKeyMap *rna_KeyMaps_find(
    wmKeyConfig *keyconf, ReportList *reports, const char *idname, int spaceid, int regionid)
{
  if (!rna_mixar_keyconfig_valid(keyconf, reports)) {
    return nullptr;
  }
  return rna_KeyMaps_find(keyconf, idname, spaceid, regionid);
}

static wmKeyMap *rna_KeyMaps_find_match(wmKeyConfig *keyconf,
                                        ReportList *reports,
                                        wmKeyMap *km_match)
{
  if (!rna_mixar_keyconfig_valid(keyconf, reports) || !rna_mixar_keymap_valid(km_match, reports)) {
    return nullptr;
  }
  return rna_KeyMaps_find_match(keyconf, km_match);
}

static void rna_KeyMaps_clear(wmKeyConfig *keyconfig, ReportList *reports)
{
  if (!rna_mixar_keyconfig_valid(keyconfig, reports)) {
    return;
  }
  rna_KeyMaps_clear(keyconfig);
}

}  // namespace blender
#endif
