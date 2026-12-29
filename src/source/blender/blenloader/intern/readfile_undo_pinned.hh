/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once
#include "undo_pinned_data.hh"

namespace blender {
#include "BLO_undo_capture_limits.hh"

static bool mesh_pin(const UndoRunReader &cursor, const BHead &head)
{
  const auto *store = cursor.undo.memfile->shared_storage;
  const uint64_t key = uint64_t(head.old);
  if (undo_pinned::matches(store, key, head.len))
    return true;
  if (!store || !cursor.mesh_body)
    return false;
  const size_t charge = store->size_by_address_id.lookup_default(key, 0);
  return undo_encode::face_sentinel<Mesh>(static_cast<const char *>(cursor.mesh_body),
                                          sizeof(Mesh), key, head.len, charge) &&
         undo_pinned::matches(store, key, charge);
}

#include "readfile_undo_payload.hh"

static bool skip_pinned_mesh_data(FileData *fd, const BHead &head)
{
  return skip_mesh_payload(UndoRunReader::get(fd->file), head);
}
}  // namespace blender
