/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

namespace undo_encode {

/* Called only inside an audited range. Without property roots the only DATA
 * emitted by this callback are the two slot arrays. No generated addresses
 * or shared pins participate. Compare their contents even on untagged IDs. */
static bool reuse_object(const WriteData &wd, ID &id, Result &out, const bool probe)
{
  const MemFileChunk *ref = out.reference;
  if (!ref || id.id_type() != ID_OB || id.properties || id.system_properties ||
      !SYSTEM_SUPPORTS_WRITING_FILE_VERSION_1 ||
      USER_DEVELOPER_TOOL_TEST(&U, write_legacy_blend_file_format) ||
      ref->size >= wd.buffer.max_size || ref->size > wd.buffer.chunk_size ||
      (ref->next && static_cast<const MemFileChunk *>(ref->next)->id_session_uid == id.session_uid))
  {
    return false;
  }
  UndoSample object_sample(UndoSample::ObjectCompare);
  size_t offset = 0;
  auto block = [&](int code, int sdna, const void *address, const void *data, size_t size) {
    if (!address || !size) {
      return true;
    }
    BHead header{};
    header.code = code;
    header.SDNAnr = sdna;
    header.old = address;
    header.nr = 1;
    header.len = int64_t(size);
    if (ref->size - offset < sizeof(header) + size ||
        memcmp(ref->buf + offset, &header, sizeof(header)) ||
        memcmp(ref->buf + offset + sizeof(header), data, size))
    {
      return false;
    }
    offset += sizeof(header) + size;
    return true;
  };
  BLO_Write_IDBuffer buffer{id, false, false};
  Object &ob = id_cast<Object &>(*buffer.get());
  if (!probe) {
    ob.id.recalc_up_to_undo_push = ob.id.recalc_after_undo_push;
    ob.id.recalc_after_undo_push = 0;
  }
  BlendWriter::sanitize_id(ob.id, true);
  ob.mode &= ~OB_MODE_EDIT;
  ob.runtime = nullptr;
  if (ob.totcol < 0 ||
      !block(ID_OB, dna::sdna_struct_id_get<Object>(), &id, &ob, sizeof(ob)) ||
      !block(BLO_CODE_DATA, 0, ob.mat, ob.mat, sizeof(void *) * ob.totcol) ||
      !block(BLO_CODE_DATA, 0, ob.matbits, ob.matbits, ob.totcol) || offset != ref->size)
  {
    return false;
  }
  if (!out.direct) {
    UndoSample allocate(UndoSample::Allocate);
    auto *chunk = MEM_new<MemFileChunk>(__func__, *ref);
    chunk->prev = chunk->next = nullptr;
    chunk->is_identical = chunk->is_identical_future = true;
    BLI_addtail(&out.file.chunks, chunk);
    out.file.size = sizeof(*chunk);
  }
  out.equal = out.valid = true;
  return true;
}

}  // namespace undo_encode
