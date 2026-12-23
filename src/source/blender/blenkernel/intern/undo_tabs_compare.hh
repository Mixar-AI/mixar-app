/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/* Private implementation of undo_tabs_partial.cc. */

#include "undo_tabs_chunks.hh"

namespace blender {

/** A DNA struct that is a datablock (its first member is ``ID id``): an embedded
 * one (a material's node tree, a scene's master collection) is written as its
 * owner's block and carries its own depsgraph tags. */
static bool struct_is_id(const int struct_index)
{
  static Map<int, bool> cache;
  return cache.lookup_or_add_cb(struct_index, [&]() {
    const SDNA *sdna = DNA_sdna_current_get();
    if (sdna == nullptr || struct_index <= 0 || struct_index >= sdna->structs.size()) {
      return false;
    }
    const SDNA_Struct *st = sdna->structs[struct_index];
    return st->members_num > 0 && sdna->types[st->members[0].type_index] == "ID" &&
           sdna->members[st->members[0].member_index] == "id";
  });
}

/** Socket flags the node tree update derives (linked, unavailable, the panel's
 * collapsed state) or the editor sets (selection): a material copied by a send
 * read as edited by whichever tab pushed after its first update. */
static void mask_derived_struct_bits(Vector<uint8_t> &bytes, const int struct_index, const int64_t nr)
{
  static const int socket_index = DNA_struct_find_index_without_alias(DNA_sdna_current_get(), "bNodeSocket");
  if (struct_index != socket_index || socket_index < 0) {
    return;
  }
  const uint32_t bits = SOCK_SELECT | SOCK_IS_LINKED | SOCK_UNAVAIL | SOCK_PANEL_COLLAPSED;
  for (int64_t e = 0; e < nr; e++) {
    const int64_t at = e * int64_t(sizeof(bNodeSocket)) + int64_t(offsetof(bNodeSocket, flag));
    if (at + int64_t(sizeof(bNodeSocket::flag)) > bytes.size()) {
      break;
    }
    for (int64_t k = 0; k < int64_t(sizeof(bNodeSocket::flag)); k++) {
      bytes[at + k] &= uint8_t(~(bits >> (8 * k)));
    }
  }
}

static void mask_id_tags(Vector<uint8_t> &bytes)
{
  const int64_t at = int64_t(offsetof(ID, recalc));
  const int64_t end = int64_t(offsetof(ID, recalc_after_undo_push) + sizeof(ID::recalc_after_undo_push));
  for (int64_t k = at; k < end && k < bytes.size(); k++) {
    bytes[k] = 0;
  }
}

/** Byte masks of the ID struct: what an undo write stamps that is no change of
 * the data. The ID's depsgraph tags (an image drawn in the viewport carries a
 * pending recalc, linking an object tags it); an Object's selection and visibility
 * synced from the view layers (base_flag, base_local_view_bits, the SELECT bit of
 * flag: selecting the object a tab links into another tab is not editing it); a
 * Mesh's automatic texture space (written back by the first evaluation). */
static void mask_id_struct(Vector<uint8_t> &bytes, const short id_code)
{
  auto clear = [&](const int64_t at, const int64_t size, const uint8_t bits) {
    for (int64_t k = at; k < at + size && k < bytes.size(); k++) {
      bytes[k] &= uint8_t(~bits);
    }
  };
  clear(int64_t(offsetof(ID, recalc)),
        int64_t(offsetof(ID, recalc_after_undo_push) + sizeof(ID::recalc_after_undo_push) -
                offsetof(ID, recalc)),
        0xFF);
  if (id_code == ID_OB) {
    clear(int64_t(offsetof(Object, base_flag)), int64_t(sizeof(Object::base_flag)), 0xFF);
    clear(int64_t(offsetof(Object, base_local_view_bits)), int64_t(sizeof(Object::base_local_view_bits)), 0xFF);
    /* SELECT is bit 0 of the little-endian short Object::flag. */
    clear(int64_t(offsetof(Object, flag)), 1, uint8_t(SELECT));
  }
  if (id_code == ID_ME) {
    clear(int64_t(offsetof(Mesh, texspace_location)),
          int64_t(offsetof(Mesh, texspace_flag) + sizeof(Mesh::texspace_flag) -
                  offsetof(Mesh, texspace_location)),
          0xFF);
  }
}

/** Two writes of one datablock hold the same data. Bytes are compared as written,
 * except pointers, which are compared by what they point at: an undo write keeps
 * live addresses, and a partial restore re-reads a tab's datablocks at new ones,
 * so the next push wrote every pointer to them (a light's preview, a material's
 * node tree, a mesh's material slots) differently with nothing changed. Read as
 * a change, it was credited to whichever tab pushed next and refused the other
 * tabs' undo of a shared datablock ("another tab changed it": the receiving tab
 * of a share could not take its link back, invariant test liveness seeds). The
 * DNA of each block gives its pointers; an untyped block of pointers is one whose
 * every word is null or a written address. Identical buffers (#BLO_memfile_merge
 * hands a freed step's buffers to the next one) are the common case. */
static bool id_chunks_equal(const Vector<const MemFileChunk *> *a,
                            const Vector<const MemFileChunk *> *b,
                            const ID *id,
                            const IdAddresses &ids_a,
                            const IdAddresses &ids_b,
                            const bool ignore_name = false)
{
  if (a == nullptr || b == nullptr) {
    return a == b;
  }
  if (a->size() == b->size()) {
    bool same = true;
    for (const int64_t i : a->index_range()) {
      if ((*a)[i]->buf != (*b)[i]->buf) {
        same = false;
        break;
      }
    }
    if (same) {
      return true;
    }
  }
  if (a->is_empty() || b->is_empty()) {
    return false;
  }
  /* A datablock gone from the live document has no ID: its name is read from the
   * write (both block header layouts tried, an ID code checked). */
  char name_buf[sizeof(ID::name)] = "";
  const char *id_name = id != nullptr ? id->name : nullptr;
  for (const int64_t h : {int64_t(32), int64_t(24)}) {
    const int64_t at = h + int64_t(offsetof(ID, name));
    if (id_name != nullptr || at + int64_t(sizeof(ID::name)) > int64_t((*b)[0]->size)) {
      continue;
    }
    const char *p = (*b)[0]->buf + at;
    if (p[0] >= 'A' && p[0] <= 'Z' && p[1] >= 'A' && p[1] <= 'Z' && memchr(p, 0, sizeof(ID::name))) {
      STRNCPY(name_buf, p);
      id_name = name_buf;
    }
  }
  if (id_name == nullptr) {
    return false;
  }
  const short id_code = GS(id_name);
  const IdStream sa(*a), sb(*b);
  const int64_t header = chunk_id_offset((*a)[0], id_name);
  if (header < 0 || header != chunk_id_offset((*b)[0], id_name)) {
    return false;
  }
  Vector<WrittenBlock> ba, bb;
  if (!parse_blocks(sa, header, ba) || !parse_blocks(sb, header, bb)) {
    return false;
  }
  /* A copy of an implicitly shared array is written by whichever datablock comes
   * second in the write: not this datablock's content (its pointer says which). */
  ba.remove_if([&](const WrittenBlock &blk) { return ids_a.is_shared(blk.old); });
  bb.remove_if([&](const WrittenBlock &blk) { return ids_b.is_shared(blk.old); });
  /* An object's material arrays (mat, matbits) follow its data's slot count when
   * another tab adds a material to the shared mesh: untyped blocks appearing or
   * going with nothing else of the object changed in its own blocks. Judged by
   * the depsgraph write-back gate below like other derived object data. */
  bool untyped_count_only = false;
  if (ba.size() != bb.size() && id_code == ID_OB) {
    Vector<WrittenBlock> ta = ba, tb = bb;
    ta.remove_if([](const WrittenBlock &blk) { return blk.sdna == 0; });
    tb.remove_if([](const WrittenBlock &blk) { return blk.sdna == 0; });
    if (ta.size() == tb.size()) {
      untyped_count_only = true;
      ba = std::move(ta);
      bb = std::move(tb);
    }
  }
  if (ba.size() != bb.size()) {
    if (CLOG_CHECK(&LOG, CLG_LEVEL_DEBUG)) {
      const SDNA *sdna = DNA_sdna_current_get();
      for (int64_t i = 0; i < std::max(ba.size(), bb.size()); i++) {
        if (i >= ba.size() || i >= bb.size() || ba[i].len != bb[i].len || ba[i].sdna != bb[i].sdna) {
          auto desc = [&](const Vector<WrittenBlock> &v) {
            return i < v.size() ? std::string(v[i].sdna > 0 ?
                                                  DNA_struct_identifier(const_cast<SDNA *>(sdna), v[i].sdna) :
                                                  "raw") +
                                      "[" + std::to_string(v[i].len) + "]" :
                                  std::string("-");
          };
          CLOG_DEBUG(&LOG,
                     "%s changed: block %d: %s vs %s (%d vs %d blocks)",
                     id_name,
                     int(i),
                     desc(ba).c_str(),
                     desc(bb).c_str(),
                     int(ba.size()),
                     int(bb.size()));
          break;
        }
      }
    }
    return false;
  }
  const OwnBlocks own_a = own_blocks(ba), own_b = own_blocks(bb);
  const bool written_back_by_eval = ELEM(id_code, ID_OB, ID_ME, ID_CU_LEGACY, ID_MB);
  const int64_t first_chunk = int64_t((*b)[0]->size);
  /* The furthest stream offset of a difference: the depsgraph write-back gate
   * below only covers the first chunk, as it always has. */
  int64_t last_diff = -1;
  Vector<uint8_t> da, db;
  for (const int64_t i : ba.index_range()) {
    const WrittenBlock &x = ba[i], &y = bb[i];
    if (x.code != y.code || x.sdna != y.sdna || x.len != y.len || x.nr != y.nr) {
      CLOG_DEBUG(&LOG, "%s changed: block %d header", id_name, int(i));
      return false;
    }
    da.resize(x.len);
    db.resize(y.len);
    sa.read(x.data_at, da.data(), x.len);
    sb.read(y.data_at, db.data(), y.len);
    const PtrLayout *layout = x.sdna > 0 ? &ptr_layout(x.sdna) : nullptr;
    if (layout != nullptr && layout->valid && layout->size > 0 && x.len == x.nr * layout->size) {
      for (int64_t e = 0; e < x.nr; e++) {
        for (const int64_t p : layout->pointers) {
          const int64_t at = e * layout->size + p;
          if (at + 8 > x.len) {
            continue;
          }
          uint64_t va, vb;
          memcpy(&va, da.data() + at, 8);
          memcpy(&vb, db.data() + at, 8);
          if (va != vb && !(ptr_target(va, own_a, ids_a) == ptr_target(vb, own_b, ids_b)) &&
              !shared_arrays_equal(va, ids_a, vb, ids_b))
          {
            CLOG_DEBUG(&LOG,
                       "%s changed: block %d (%s.%s) pointer: kind %d vs %d",
                       id_name,
                       int(i),
                       std::string(DNA_struct_identifier(const_cast<SDNA *>(DNA_sdna_current_get()), x.sdna)).c_str(),
                       std::string(dna_member_at(x.sdna, at % layout->size)).c_str(),
                       int(ptr_target(va, own_a, ids_a).kind),
                       int(ptr_target(vb, own_b, ids_b).kind));
            return false;
          }
          memset(da.data() + at, 0, 8);
          memset(db.data() + at, 0, 8);
        }
      }
    }
    else if (x.sdna == 0 && da != db && raw_is_pointer_array(da, own_a, ids_a) &&
             raw_is_pointer_array(db, own_b, ids_b))
    {
      for (int64_t at = 0; at < x.len; at += 8) {
        uint64_t va, vb;
        memcpy(&va, da.data() + at, 8);
        memcpy(&vb, db.data() + at, 8);
        if (!(ptr_target(va, own_a, ids_a) == ptr_target(vb, own_b, ids_b))) {
          CLOG_DEBUG(&LOG, "%s changed: pointer array block %d", id_name, int(i));
          return false;
        }
      }
      continue;
    }
    if (i == 0) {
      mask_id_struct(da, id_code);
      mask_id_struct(db, id_code);
      if (ignore_name && x.len >= int64_t(offsetof(ID, name) + sizeof(ID::name))) {
        memset(da.data() + offsetof(ID, name), 0, sizeof(ID::name));
        memset(db.data() + offsetof(ID, name), 0, sizeof(ID::name));
      }
    }
    else if (x.sdna > 0 && struct_is_id(x.sdna)) {
      mask_id_tags(da);
      mask_id_tags(db);
    }
    if (x.sdna > 0) {
      mask_derived_struct_bits(da, x.sdna, x.nr);
      mask_derived_struct_bits(db, x.sdna, x.nr);
    }
    if (da != db) {
      for (int64_t k = 0; k < x.len; k++) {
        if (da[k] != db[k]) {
          last_diff = x.data_at + k;
          CLOG_DEBUG(&LOG,
                     "%s changed: block %d (%s.%s) differs at byte %lld",
                     id_name,
                     int(i),
                     std::string(x.sdna > 0 ? DNA_struct_identifier(const_cast<SDNA *>(DNA_sdna_current_get()), x.sdna) :
                                             StringRef("raw")).c_str(),
                     (layout != nullptr && layout->valid && layout->size > 0) ?
                         std::string(dna_member_at(x.sdna, k % layout->size)).c_str() :
                         "",
                     (long long)k);
          if (!written_back_by_eval || last_diff >= first_chunk) {
            return false;
          }
          break;
        }
      }
    }
  }
  if (untyped_count_only && last_diff < 0) {
    last_diff = 0; /* the arrays differed: let the gate judge */
  }
  if (last_diff < 0) {
    return true;
  }
  /* Bytes differ. A change made by an operator, RNA or an edit-mode flush tags the
   * ID, and the newer step records those tags (recalc_up_to_undo_push); data
   * the depsgraph writes back into the original on evaluation (a mesh's
   * automatic texture space, caches after the struct) tags nothing. No tag in
   * the newer step: derived, not a change of the data (the Engine Mode GUI
   * pass, 2026-10-02: a link step read as editing the linked object's mesh).
   * Only for the types evaluation writes back into (objects, geometry with an
   * automatic texture space): an RNA edit of an image does not tag it, and
   * would read as no change at all. */
  if (!written_back_by_eval || last_diff >= first_chunk) {
    return false;
  }
  uint32_t tagged = 0;
  const int64_t tag_at = header + int64_t(offsetof(ID, recalc_up_to_undo_push));
  if (tag_at + int64_t(sizeof(tagged)) <= int64_t((*b)[0]->size)) {
    memcpy(&tagged, (*b)[0]->buf + tag_at, sizeof(tagged));
  }
  /* Tags that are no change of the data: selection, base flags (linking an
   * object into another tab sets these), editor redraws, copy-to-evaluated
   * syncs, frame and audio updates. */
  const uint32_t noise = ID_RECALC_SELECT | ID_RECALC_BASE_FLAGS | ID_RECALC_EDITORS |
                         ID_RECALC_SYNC_TO_EVAL | ID_RECALC_FRAME_CHANGE | ID_RECALC_AUDIO_FPS |
                         ID_RECALC_AUDIO_VOLUME | ID_RECALC_AUDIO_MUTE | ID_RECALC_AUDIO_LISTENER |
                         ID_RECALC_AUDIO;
  return (tagged & ~noise) == 0;
}

}  // namespace blender
