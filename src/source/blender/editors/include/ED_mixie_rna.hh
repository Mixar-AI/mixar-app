/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include "BKE_global.hh"
#include "BKE_main.hh"
#include "BLI_listbase.hh"
#include "BLI_map.hh"
#include "RNA_access.hh"

namespace blender::mixie_rna {

inline Scene *current(Scene *scene)
{
  return G_MAIN && scene && BLI_findindex(&G_MAIN->scenes, scene) >= 0 ? scene : nullptr;
}

inline wmWindowManager *current(wmWindowManager *wm)
{
  return G_MAIN && wm && BLI_findindex(&G_MAIN->wm, wm) >= 0 ? wm : nullptr;
}

/* Main-thread UI readers only. Indexed lookup includes private PropertyGroups which
 * name lookup and filtered iteration omit. Cache positions, never trust a cached
 * address: unregister can shift indices even if the registry size stays constant. */
inline bool registered(const StructRNA *target)
{
  PointerRNA root = RNA_blender_rna_pointer_create();
  PropertyRNA *types = RNA_struct_find_property(&root, "structs");
  if (!target || !types || RNA_property_type(types) != PROP_COLLECTION) {
    return false;
  }
  const int count = RNA_property_collection_length(&root, types);
  auto at = [&](int index) -> const void * {
    PointerRNA entry;
    return index >= 0 && index < count &&
                   RNA_property_collection_lookup_int(&root, types, index, &entry) ?
               entry.data : nullptr;
  };

  static Map<const void *, int> positions;
  if (at(positions.lookup_default(target, -1)) == target) {
    return true;
  }
  /* Rescan on every miss. The registry is a flat array, so this is cheap, and no
   * count or address can prove it unchanged: a script reload can restore both. */
  positions.clear();
  for (int i = 0; i < count; i++) {
    if (const void *type = at(i)) {
      positions.add_new(type, i);
    }
  }
  return positions.contains(target);
}

inline PropertyRNA *property(PointerRNA *owner, const char *name, PropertyType expected)
{
  if (!owner->data || !owner->type) {
    return nullptr;
  }
  PropertyRNA *prop = RNA_struct_find_property(owner, name);
  if (!prop || RNA_property_type(prop) != expected) {
    return nullptr;
  }
  if ((expected == PROP_COLLECTION || expected == PROP_POINTER) &&
      !registered(RNA_property_pointer_type(owner, prop)))
  {
    return nullptr;
  }
  return prop;
}

}  // namespace blender::mixie_rna
