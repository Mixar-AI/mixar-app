/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once
/* Private staged reader only. The normal reader retains a BHeadN and a
 * second writable allocation for each DATA block. The batch never seeks
 * back into the DATA list. Read straight into the same native allocation
 * and leave reconstruction, pins and unsupported headers to read_struct. */
static void read_batch_data(UndoRunReader &reader, FileData *fd, const char *name, int type)
{
  if (fd->flags & FD_FLAGS_SWITCH_ENDIAN)
    return;
  while (reader.chunk) {
    const uint32_t uid = reader.chunk->id_session_uid;
    UndoRunReader next = reader;
    auto header = BLO_readfile_read_bhead(&next.undo.reader, fd->blender_header.bhead_type());
    if (!header || header->code != BLO_CODE_DATA || header->len <= 0 || !header->old ||
        header->SDNAnr < 0 || header->SDNAnr >= fd->filesdna->structs.size() ||
        fd->compflags[header->SDNAnr] != SDNA_CMP_EQUAL ||
        fd->datamap->map.contains(header->old))
      return;
    /* The pinned block has no map entry. Continue reading subsequent
     * native blocks without materializing a BHeadN at this boundary. */
    if (reader.reading_mesh && !header->SDNAnr && header->len >= 128 * 1024) {
      if (next.chunk && next.chunk->id_session_uid == uid && skip_mesh_payload(&next, *header)) {
        reader = next;
        continue;
      }
      if (mesh_pin(reader, *header))
        return;
    }
    if (!next.contains_data(uid, header->len))
      return;
    if (header->SDNAnr) {
      const int64_t stride = DNA_struct_size(fd->filesdna.get(), header->SDNAnr);
      if (stride <= 0 || header->nr <= 0 || header->nr > INT_MAX ||
          header->nr > header->len / stride)
        return;
    }
    const char *label = get_alloc_name(fd, &*header, name, type);
    void *data = read_native_block(fd->filesdna.get(), header->SDNAnr, nullptr, header->len, label);
    if (!data)
      return;
    const UndoRunReader before = next;
    if (UndoRunReader::read(&next.undo.reader, data, header->len) != header->len) {
      MEM_delete_void(data);
      return;
    }
    if (reader.verify_headers &&
        !before.contains_data(uid, header->len, static_cast<const char *>(data)))
    {
      std::fprintf(stderr, "UNDO_BATCH_DATA result=mismatch uid=%u\n", uid);
      std::abort();
    }
    oldnewmap_insert(fd->datamap, header->old, data, 0, header->len);
    reader = next;
    ++reader.direct_blocks;
    reader.direct_bytes += header->len;
  }
}
