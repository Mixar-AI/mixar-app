/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** Ownership checks for key-map references given to the WM RNA API. Included by rna_wm_api.cc. */
#pragma once

#ifdef RNA_RUNTIME
#  include "BKE_global.hh"
#  include "BKE_main.hh"
#  include "BKE_report.hh"
#  include "BKE_wm_runtime.hh"
#  include "BLI_listbase.hh"
#  include "DNA_userdef_types.h"
#  include "DNA_windowmanager_types.h"

namespace blender {

/* A script keeps its key-map, key-map item and key configuration references for as long as it
 * likes, and only the reference used for a removal is invalidated. Every other reference to the
 * same data (a second add-on sharing a key-map, an item looked up twice) still points at freed
 * memory, and so does any reference into data a key configuration reload rebuilt.
 *
 * These checks therefore compare addresses only, against the lists the window manager and the
 * preferences own, and the caller reads a pointer only after it passed. A refusal is reported
 * with text that takes nothing from the refused pointer.
 *
 * Limit: an address can be handed out again. A reference to a freed key-map whose address a
 * newer key-map now occupies passes, and the call acts on the newer one (the same holds for
 * items). Addresses alone cannot tell the two apart. */

/* True when a window manager still lists `keyconf`. */
static bool rna_mixar_keyconfig_is_owned(const wmKeyConfig *keyconf)
{
  if (G_MAIN == nullptr) {
    return false;
  }
  for (const wmWindowManager &wm : G_MAIN->wm) {
    if (wm.runtime && BLI_findindex(&wm.runtime->keyconfigs, keyconf) != -1) {
      return true;
    }
  }
  return false;
}

/* True when a key configuration, or the preferences (which keep the user's changes as key-maps
 * of their own), still lists `km`. */
static bool rna_mixar_keymap_is_owned(const wmKeyMap *km)
{
  if (G_MAIN != nullptr) {
    for (const wmWindowManager &wm : G_MAIN->wm) {
      if (wm.runtime == nullptr) {
        continue;
      }
      for (const wmKeyConfig &keyconf : wm.runtime->keyconfigs) {
        if (BLI_findindex(&keyconf.keymaps, km) != -1) {
          return true;
        }
      }
    }
  }
  return BLI_findindex(&U.user_keymaps, km) != -1;
}

/* The key-map the last looked-up item was found in. Runs of calls nearly always stay in one
 * key-map, so trying it first spares them the walk over every item of every key-map. It is an
 * address like any other here: compared, and read only after `rna_mixar_keymap_is_owned`
 * accepts it again. */
static const wmKeyMap *rna_mixar_keymap_item_hint = nullptr;

/* True when `kmi` is an item of any owned key-map. `km_first` is searched before the rest
 * because an item usually belongs to the key-map of the call: it must already be proven owned,
 * or null. */
static bool rna_mixar_keymap_item_is_owned(const wmKeyMap *km_first, const wmKeyMapItem *kmi)
{
  if (km_first && BLI_findindex(&km_first->items, kmi) != -1) {
    return true;
  }
  const wmKeyMap *km_hint = rna_mixar_keymap_item_hint;
  if (km_hint && km_hint != km_first && rna_mixar_keymap_is_owned(km_hint) &&
      BLI_findindex(&km_hint->items, kmi) != -1)
  {
    return true;
  }
  if (G_MAIN != nullptr) {
    for (const wmWindowManager &wm : G_MAIN->wm) {
      if (wm.runtime == nullptr) {
        continue;
      }
      for (const wmKeyConfig &keyconf : wm.runtime->keyconfigs) {
        for (const wmKeyMap &km : keyconf.keymaps) {
          if (&km != km_first && BLI_findindex(&km.items, kmi) != -1) {
            rna_mixar_keymap_item_hint = &km;
            return true;
          }
        }
      }
    }
  }
  for (const wmKeyMap &km : U.user_keymaps) {
    if (&km != km_first && BLI_findindex(&km.items, kmi) != -1) {
      rna_mixar_keymap_item_hint = &km;
      return true;
    }
  }
  return false;
}

/* The `*_valid` wrappers report the refusal, so a call site is one test. */

static bool rna_mixar_keyconfig_valid(const wmKeyConfig *keyconf, ReportList *reports)
{
  if (rna_mixar_keyconfig_is_owned(keyconf)) [[likely]] {
    return true;
  }
  BKE_report(reports, RPT_ERROR, "KeyConfig has been removed, this reference is no longer valid");
  return false;
}

static bool rna_mixar_keymap_valid(const wmKeyMap *km, ReportList *reports)
{
  if (rna_mixar_keymap_is_owned(km)) [[likely]] {
    return true;
  }
  BKE_report(reports, RPT_ERROR, "KeyMap has been removed, this reference is no longer valid");
  return false;
}

static bool rna_mixar_keymap_item_valid(const wmKeyMap *km_first,
                                        const wmKeyMapItem *kmi,
                                        ReportList *reports)
{
  if (rna_mixar_keymap_item_is_owned(km_first, kmi)) [[likely]] {
    return true;
  }
  BKE_report(reports, RPT_ERROR, "KeyMapItem has been removed, this reference is no longer valid");
  return false;
}

}  // namespace blender
#endif
