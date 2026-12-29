/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include "BLI_assert.hh"

#include "BKE_layer.hh"

namespace blender::bke {

/* Acquire one level of Main's resync counter on the first mutation. Finish before
 * reading bases, including on early return. Remapping also invalidates base hashes. */
class CollectionSyncBatch {
  Main *main_ = nullptr;
  bool remap_ = false;

 public:
  CollectionSyncBatch() = default;
  CollectionSyncBatch(const CollectionSyncBatch &) = delete;
  CollectionSyncBatch &operator=(const CollectionSyncBatch &) = delete;

  void begin(Main &main)
  {
    if (!main_) {
      BKE_layer_collection_resync_forbid(main);
      main_ = &main;
    }
    BLI_assert(main_ == &main);
  }

  void mark_remap()
  {
    BLI_assert(main_);
    remap_ = true;
  }

  void finish()
  {
    if (!main_) {
      return;
    }
    Main *main = main_;
    main_ = nullptr;
    BKE_layer_collection_resync_allow(*main);
    if (remap_) {
      remap_ = false;
      BKE_main_collection_sync_remap(main);
    }
    else {
      BKE_main_collection_sync(main);
    }
  }

  ~CollectionSyncBatch()
  {
    finish();
  }
};

}  // namespace blender::bke
