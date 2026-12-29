/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

namespace undo_encode {

/* Only the serial probe has the complete dictionary. A missing worker
 * reference or a page anchor alone cannot prove absence. */
static void note_probe_owner(const WriteData &wd, const ID &id)
{
  Probe *probe = live_probe;
  if (!probe || probe->out != wd.mem.written_memfile) {
    return;
  }
  probe->absent_uid = 0;
  const MemFileChunk *ref = wd.mem.reference_current_chunk;
  if ((ref && ref->id_session_uid == id.session_uid) || !wd.mem.reference_memfile ||
      wd.mem.reference_memfile->pages || id.lib || !ELEM(id.id_type(), ID_OB, ID_ME) ||
      wd.mem.id_session_uid_mapping.contains(id.session_uid))
  {
    return;
  }
  if (checking) {
    /* Audit the index against the complete list, then keep the bytes for
     * the unmodified serial stream and directional-bit comparisons. */
    if (!probe->owners_indexed) {
      for (const MemFileChunk &chunk : wd.mem.reference_memfile->chunks) {
        probe->audit_owners.add(chunk.id_session_uid, true);
      }
      probe->owners_indexed = true;
    }
    if (probe->audit_owners.contains(id.session_uid)) {
      std::fprintf(stderr, "UNDO_REMOVAL result=mismatch uid=%u\n", id.session_uid);
      std::abort();
    }
  }
  else {
    probe->absent_uid = id.session_uid;
  }
}

/* A live-only run is used solely to bind the owner to its UID and
 * address. It never supplies DATA to a reader. A later surviving owner
 * still has to prove its own complete run, including shared arrays. */
static bool owner_only(const WriteData &wd)
{
  Probe *probe = live_probe;
  if (!probe || !probe->absent_uid || probe->out != wd.mem.written_memfile ||
      probe->absent_uid != wd.mem.current_id_session_uid)
    return false;
  ++probe->skipped_owners;
  return true;
}

}  // namespace undo_encode
