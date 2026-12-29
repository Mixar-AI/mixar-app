/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/* Only during direct linking of a native Mesh. blo_read_shared_impl
 * resolves a pinned key before the DATA map. The inline duplicate has no
 * consumer. Never skip the headers used to decide identical-ID reuse. */
static bool skip_mesh_payload(UndoRunReader *cursor, const BHead &head)
{
  if (head.code != BLO_CODE_DATA || head.SDNAnr || head.nr != 1 || head.len < 128 * 1024) {
    return false;
  }
  if (!cursor || !cursor->reading_mesh || cursor->pos || !cursor->direct_headers ||
      !mesh_pin(*cursor, head) ||
      !undo_pinned::covers(cursor->chunk, head.len, 0,
                           cursor->verify_headers ? static_cast<const char *>(head.old) : nullptr))
  {
    return false;
  }
  for (int64_t left = head.len; left > 0; cursor->next()) {
    left -= int64_t(cursor->chunk->size);
  }
  cursor->undo.reader.offset += head.len;
  cursor->pinned_bytes += head.len;
  return true;
}
