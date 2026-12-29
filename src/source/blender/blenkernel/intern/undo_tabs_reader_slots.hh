/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/* Included inside namespace blender with the current partial restore state. */
/* The material array is private DATA. Its elements, including null slots,
 * are ID keys. Read the array named by the owner, never follow a saved
 * pointer. Check every slot against this stream's UID index independently. */
static bool undo_tabs_mesh_slots(const Mesh &mesh,
                                 const IdStream &stream,
                                 int64_t h,
                                 const char *body,
                                 const undo_tabs::Cursor &index,
                                 WrittenBlock &array)
{
  decltype(Mesh::totcol) count;
  uint64_t key;
  memcpy(&count, body + offsetof(Mesh, totcol), sizeof(count));
  memcpy(&key, body + offsetof(Mesh, mat), sizeof(key));
  if (!key || count <= 0 || count != mesh.totcol || !mesh.mat) {
    return false;
  }
  WrittenBlock block{};
  bool found = false;
  for (int64_t at = h + sizeof(Mesh); at < stream.size; at = block.data_at + block.len) {
    if (!read_block(stream, h, at, block)) {
      return false;
    }
    if (block.old != key) {
      continue;
    }
    if (found || block.code != BLO_CODE_DATA || block.sdna || block.nr != 1 ||
        block.len != int64_t(count) * 8)
    {
      return false;
    }
    found = true;
    array = block;
    for (int i = 0; i < count; ++i) {
      const auto *ref = mesh.mat[i] ? index.find(mesh.mat[i]->id.session_uid) : nullptr;
      uint64_t value;
      if ((mesh.mat[i] && !ref) || !stream.read(block.data_at + int64_t(i) * 8, &value, 8) ||
          value != (ref ? undo_tabs::Cursor::address(ref) : 0))
      {
        return false;
      }
    }
  }
  return found;
}

/* Even without a pin, each material slot can be proved by UID. Exclude
 * only the two allocation keys and the individually verified slots from
 * the full comparison. Preserve the entire raw header and private tail. */
static bool undo_tabs_same_slots(const Mesh &mesh,
                                 const UndoTabReuse::Membership &index,
                                 const MemFileChunk &a,
                                 const MemFileChunk &b,
                                 int64_t h,
                                 bool witnessed)
{
  using namespace undo_tabs;
  const auto ac = run_chunks(&a), bc = run_chunks(&b);
  const IdStream x(ac), y(bc);
  WrittenBlock left{}, right{};
  if (!undo_tabs_mesh_slots(mesh, x, h, a.buf + h, index.a, left) ||
      !undo_tabs_mesh_slots(mesh, y, h, b.buf + h, index.b, right))
  {
    return false;
  }
  if (witnessed) {
    return true;
  }
  uint64_t key;
  memcpy(&key, a.buf + h + offsetof(Mesh, mat), sizeof(key));
  if (key != uint64_t(mesh.mat) &&
      !bindings.matches(mesh.id.session_uid, key, uint64_t(mesh.mat)))
  {
    return false;
  }
  const int64_t mat = h + offsetof(Mesh, mat);
  const int64_t array_key = left.data_at - h + 8;
  const int64_t end = left.data_at + left.len;
  return x.size == y.size && left.data_at == right.data_at &&
         ValuePlan::equal(x, y, 0, 8) &&
         ValuePlan::equal(x, y, 16, h + recalc_begin - 16) &&
         ValuePlan::equal(x, y, h + recalc_end, mat - h - recalc_end) &&
         ValuePlan::equal(x, y, mat + 8, array_key - mat - 8) &&
         ValuePlan::equal(x, y, array_key + 8, h - 16) &&
         ValuePlan::equal(x, y, end, x.size - end);
}
