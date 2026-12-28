/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/* Included inside UndoTabReuse. */
  /* The live writer and topology walk have established membership and
   * enumerated every difference. Only the changed runs need field proofs.
   * Preserve Main order for property, selection and structure planning. */
  void narrow(uint32_t tab, int owned)
  {
    const char *policy = std::getenv("MIXAR_UNDO_SPARSE_PLAN");
    if (!adjacent || !aligned || membership || move_only ||
        (!walk.linked_ids.is_empty() && (!libraries_verified || library_ids.is_empty())) ||
        walk.offsets.empty() || changed.is_empty() || changed.size() > 128 ||
        live_map->single_scene != tab || live_map->shared || owned < int(changed.size()) ||
        (policy && !std::strcmp(policy, "0")))
    {
      return;
    }
    /* The library comparison has already removed all placeholders.
     * The sparse count covers the same local population as the dense walk. */
    for (ID *id : library_ids) {
      owned -= BKE_undo_owner_map_lookup(live_map, id->session_uid) == tab;
    }
    if (owned < int(changed.size())) {
      return;
    }
    std::vector<uint32_t> indices;
    for (const auto item : changed.items()) {
      const uint32_t uid = item.key;
      if (uid >= walk.offsets.size()) {
        return;
      }
      const uint32_t i = walk.offsets[uid];
      if (i >= walk.entries.size() || walk.entries[i].uid != uid ||
          BKE_undo_owner_map_lookup(live_map, uid) != tab)
      {
        return;
      }
      indices.push_back(i);
    }
    std::sort(indices.begin(), indices.end());
    const char *verify = std::getenv("MIXAR_UNDO_VERIFY");
    if (verify && !std::strcmp(verify, "1")) {
      std::vector<uint32_t> reference;
      int count = 0;
      for (size_t i = 0; i < walk.entries.size(); ++i) {
        const uint32_t uid = walk.entries[i].uid;
        if (BKE_undo_owner_map_lookup(live_map, uid) == tab) {
          ++count;
          if (changed.contains(uid)) {
            reference.push_back(uint32_t(i));
          }
        }
      }
      const bool ok = reference == indices && count == owned;
      std::fprintf(stderr, "UNDO_SPARSE_PLAN result=%s\n", ok ? "ok" : "mismatch");
      if (!ok) {
        return;
      }
    }
    for (uint32_t i : indices) {
      walk.delta.push_back(walk.entries[i]);
    }
    walk.untouched = owned - int(indices.size());
  }

