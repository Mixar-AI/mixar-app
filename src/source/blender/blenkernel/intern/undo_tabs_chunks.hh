/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/* Private implementation of undo_tabs_partial.cc. */

#include "undo_tabs_stream.hh"

namespace blender {

/** The chunks of each watched datablock in one memfile, in write order. */
using IdChunks = Map<uint32_t, Vector<const MemFileChunk *>>;

static IdChunks memfile_id_chunks(const MemFile *memfile, const Set<uint32_t> &uids)
{
  IdChunks out;
  if (memfile == nullptr) {
    return out;
  }
  for (const MemFileChunk &chunk : memfile->chunks) {
    if (uids.contains(chunk.id_session_uid)) {
      out.lookup_or_add_default(chunk.id_session_uid).append(&chunk);
    }
  }
  return out;
}

/** Where the ID struct starts in an ID's first chunk: after its block header,
 * #LargeBHead8 (32 bytes) or the legacy #SmallBHead8 (24) depending on a
 * preference. Told apart by finding the datablock's name where the ID struct
 * keeps it, else a name of its type there: a step written under another name
 * (renamed since, or given a ``.00N`` suffix when a walk read it back while
 * another datablock held its name) is the same datablock. Matching only the
 * live name read every such pair of steps as a change, credited to whichever
 * tab pushed (the invariant test's liveness seed 23594: a tab could not take
 * back its own link of an object another tab had sent, deleted and restored).
 * -1 when neither header fits. */
static int64_t chunk_id_offset(const MemFileChunk *chunk, const char *id_name)
{
  for (const int64_t header : {int64_t(32), int64_t(24)}) {
    const int64_t at = header + int64_t(offsetof(ID, name));
    if (at + int64_t(sizeof(ID::name)) <= int64_t(chunk->size) &&
        STREQLEN(chunk->buf + at, id_name, sizeof(ID::name)))
    {
      return header;
    }
  }
  for (const int64_t header : {int64_t(32), int64_t(24)}) {
    const int64_t at = header + int64_t(offsetof(ID, name));
    if (at + int64_t(sizeof(ID::name)) > int64_t(chunk->size)) {
      continue;
    }
    const char *p = chunk->buf + at;
    if (p[0] == id_name[0] && p[1] == id_name[1] && p[2] != '\0' &&
        memchr(p, 0, sizeof(ID::name)) != nullptr)
    {
      return header;
    }
  }
  return -1;
}

/** The name an ID's first chunk was written with ("" when it cannot be found). */
static std::string chunk_id_name(const MemFileChunk *chunk, const char *id_name)
{
  const int64_t header = chunk_id_offset(chunk, id_name);
  if (header < 0) {
    return "";
  }
  return std::string(chunk->buf + header + offsetof(ID, name));
}

/** ID struct addresses in one memfile, to the datablock's session_uid: what an ID
 * pointer written into another datablock points at. An undo write keeps live
 * addresses, so the first block of each datablock's chunks carries its own. */
struct IdAddresses {
  const MemFile *memfile;
  const MemFileSharedStorage *shared;
  mutable Map<uint64_t, uint32_t> ids;
  mutable bool indexed = false;

  explicit IdAddresses(const MemFile *file)
      : memfile(file), shared(file ? file->shared_storage : nullptr)
  {
  }

  const uint32_t *lookup_ptr(const uint64_t address) const
  {
    /* Identical buffers never need a pointer lookup. Defer this full index to
     * the first structural comparison, and only for the current window. */
    if (!indexed && memfile) {
      indexed = true;
      uint32_t prev = 0;
      for (const MemFileChunk &chunk : memfile->chunks) {
        if (chunk.id_session_uid != 0 && chunk.id_session_uid != prev && chunk.size >= 16) {
          uint64_t old;
          memcpy(&old, chunk.buf + 8, sizeof(old)); /* LargeBHead8 and SmallBHead8 */
          ids.add(old, chunk.id_session_uid);
        }
        prev = chunk.id_session_uid;
      }
    }
    return ids.lookup_ptr(address);
  }
  bool is_shared(const uint64_t address) const
  {
    return shared != nullptr && shared->sharing_info_by_address_id.contains(address);
  }
};

/** Where a DNA struct keeps its pointers (nested structs and arrays flattened). */
struct PtrLayout {
  bool valid = false;
  int64_t size = 0;
  Vector<int64_t> pointers;
};

static void ptr_layout_build(const SDNA *sdna, const int struct_index, PtrLayout &out, const int depth)
{
  const SDNA_Struct *st = sdna->structs[struct_index];
  int64_t offset = 0;
  for (int m = 0; m < st->members_num; m++) {
    const short type = st->members[m].type_index;
    const short member = st->members[m].member_index;
    const StringRef name = sdna->members[member];
    const int64_t count = sdna->members_array_num[member];
    if (name[0] == '*' || (name[0] == '(' && name[1] == '*')) {
      for (int64_t k = 0; k < count; k++) {
        out.pointers.append(offset + k * sdna->pointer_size);
      }
      offset += count * sdna->pointer_size;
      continue;
    }
    const int64_t type_size = sdna->types_size[type];
    const int sub = DNA_struct_find_index_without_alias(sdna, sdna->types[type]);
    if (sub >= 0 && depth < 32) {
      PtrLayout inner;
      ptr_layout_build(sdna, sub, inner, depth + 1);
      for (int64_t k = 0; k < count; k++) {
        for (const int64_t p : inner.pointers) {
          out.pointers.append(offset + k * type_size + p);
        }
      }
    }
    offset += count * type_size;
  }
  out.size = offset;
  out.valid = offset == DNA_struct_size(sdna, struct_index);
}

/** The top-level member of a DNA struct at a byte offset (for the debug log). */
static StringRef dna_member_at(const int struct_index, const int64_t offset)
{
  const SDNA *sdna = DNA_sdna_current_get();
  if (sdna == nullptr || struct_index <= 0 || struct_index >= sdna->structs.size()) {
    return "?";
  }
  const SDNA_Struct *st = sdna->structs[struct_index];
  int64_t at = 0;
  for (int m = 0; m < st->members_num; m++) {
    const int64_t size = DNA_struct_member_size(sdna, st->members[m].type_index, st->members[m].member_index);
    if (offset < at + size) {
      return sdna->members[st->members[m].member_index];
    }
    at += size;
  }
  return "?";
}

static const PtrLayout &ptr_layout(const int struct_index)
{
  static Map<int, PtrLayout> cache;
  return cache.lookup_or_add_cb(struct_index, [&]() {
    PtrLayout layout;
    const SDNA *sdna = DNA_sdna_current_get();
    if (sdna != nullptr && struct_index > 0 && struct_index < sdna->structs.size()) {
      ptr_layout_build(sdna, struct_index, layout, 0);
    }
    return layout;
  });
}

/** What a written pointer points at, comparable across two writes of the same
 * datablock: a datablock (by session_uid), a place in this datablock's own blocks
 * (block ordinal + offset), a stable generated address, or null. */
struct PtrTarget {
  enum Kind : uint8_t { Null, Generated, Own, Id, Shared } kind = Null;
  uint64_t a = 0;
  int64_t b = 0;
  bool operator==(const PtrTarget &o) const
  {
    return kind == o.kind && a == o.a && b == o.b;
  }
};

struct OwnBlocks {
  Vector<std::pair<uint64_t, int64_t>> by_old; /* (address, block ordinal), sorted */
  const Vector<WrittenBlock> *blocks = nullptr;
};

static OwnBlocks own_blocks(const Vector<WrittenBlock> &blocks)
{
  OwnBlocks own;
  own.blocks = &blocks;
  for (const int64_t i : blocks.index_range()) {
    own.by_old.append({blocks[i].old, i});
  }
  std::sort(own.by_old.begin(), own.by_old.end());
  return own;
}

static PtrTarget ptr_target(const uint64_t v, const OwnBlocks &own, const IdAddresses &ids)
{
  constexpr uint64_t generated = uint64_t(1) << 63;
  if (v == 0) {
    return {PtrTarget::Null};
  }
  if (v & generated) {
    return {PtrTarget::Generated, v};
  }
  /* Implicitly shared data: immutable while a memfile holds it, so one address
   * is one content in both writes, whichever datablock's stream carries a copy. */
  if (ids.is_shared(v)) {
    return {PtrTarget::Shared, v};
  }
  /* A pointer to nothing written here (runtime data, an empty array, another
   * datablock's internals) is read back as null: the same data as a null. */
  auto it = std::upper_bound(own.by_old.begin(),
                             own.by_old.end(),
                             std::pair<uint64_t, int64_t>{v, INT64_MAX});
  if (it != own.by_old.begin()) {
    --it;
    const WrittenBlock &blk = (*own.blocks)[it->second];
    if (v < it->first + uint64_t(std::max<int64_t>(blk.len, 1))) {
      return {PtrTarget::Own, uint64_t(it->second), int64_t(v - it->first)};
    }
  }
  if (const uint32_t *uid = ids.lookup_ptr(v)) {
    return {PtrTarget::Id, *uid};
  }
  return {PtrTarget::Null};
}

/** Two implicitly shared arrays (one per memfile) with the same bytes. Each
 * memfile holds a user of its array, so neither changes while compared. */
static bool shared_arrays_equal(const uint64_t va, const IdAddresses &ids_a, const uint64_t vb, const IdAddresses &ids_b)
{
  if (!ids_a.is_shared(va) || !ids_b.is_shared(vb)) {
    return false;
  }
  const size_t *na = ids_a.shared->size_by_address_id.lookup_ptr(va);
  const size_t *nb = ids_b.shared->size_by_address_id.lookup_ptr(vb);
  if (na == nullptr || nb == nullptr || *na != *nb) {
    return false;
  }
  const void *da = ids_a.shared->sharing_info_by_address_id.lookup(va).data;
  const void *db = ids_b.shared->sharing_info_by_address_id.lookup(vb).data;
  return da != nullptr && db != nullptr && memcmp(da, db, *na) == 0;
}

/** A raw block of pointers (BlendWriter::write_pointer_array writes them untyped):
 * every word null or a written block's address. Float or index data never is. */
static bool raw_is_pointer_array(const Vector<uint8_t> &data, const OwnBlocks &own, const IdAddresses &ids)
{
  if (data.is_empty() || data.size() % 8 != 0) {
    return false;
  }
  for (int64_t at = 0; at < data.size(); at += 8) {
    uint64_t v;
    memcpy(&v, data.data() + at, 8);
    if (v != 0 && !ELEM(ptr_target(v, own, ids).kind, PtrTarget::Own, PtrTarget::Id)) {
      return false;
    }
  }
  return true;
}

}  // namespace blender
