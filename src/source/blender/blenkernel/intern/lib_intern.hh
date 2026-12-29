/* SPDX-FileCopyrightText: 2018 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bke
 */

#pragma once

#include "BKE_id_insert_batch.hh"

#include "BLI_set.hh"
#include "BKE_lib_remap.hh"

namespace blender {

extern BKE_library_free_notifier_reference_cb free_notifier_reference_cb;

extern BKE_library_remap_editor_id_reference_cb remap_editor_id_reference_cb;

struct ID;
struct Main;

/**
 * Ensure new (copied) ID is fully made local.
 */
void lib_id_copy_ensure_local(Main *bmain, const ID *old_id, ID *new_id, const int flags);

/* Keep append's name allocation and expansion ordered, coalescing only the
 * idempotent undo and evaluation tags on users before remapping. */
struct AppendLocalizeBatch : IDInsertBatch {
  Set<ID *> localized;
};
void lib_id_make_local_for_append(Main *bmain, ID *id, int flags, AppendLocalizeBatch &batch);
void lib_id_tag_localized_users(Main *bmain, Set<ID *> &localized);

}  // namespace blender
