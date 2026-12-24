/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/* Included by undo_tabs_partial.cc inside namespace blender. */
namespace undo_tabs {
#include "undo_tabs_derived.hh"
#include "undo_tabs_libraries.hh"

/* write_file_handle flushes immediately after FileGlobal. REND contains
 * render queue hints, not undo data. BHead.old here is a stack address. */
static bool global_block(const MemFile &file, FileGlobal &value)
{
  const auto chunks = run_chunks(file.chunks.first());
  if (chunks.is_empty() || chunks[0]->id_session_uid) {
    return false;
  }
  const IdStream prefix(chunks);
  for (int h : {32, 24}) {
    WrittenBlock b{};
    if (read_block(prefix, h, prefix.size - int64_t(sizeof(value)) - h, b) &&
        b.code == BLO_CODE_GLOB && b.nr == 1 && b.len == sizeof(value))
    {
      return prefix.read(b.data_at, &value, sizeof(value));
    }
  }
  return false;
}

static const char *check_globals(const MemFile &live, const MemFile &target)
{
  FileGlobal a{}, b{};
  if (!global_block(live, a) || !global_block(target, b)) {
    return "missing FileGlobal";
  }
  if (!STREQ(a.colorspace_scene_linear_name, b.colorspace_scene_linear_name) ||
      memcmp(a.colorspace_scene_linear_to_xyz,
             b.colorspace_scene_linear_to_xyz,
             sizeof(a.colorspace_scene_linear_to_xyz)))
  {
    return "working color space";
  }
  /* The reader retains the window manager, screen, path and runtime flags.
   * Never bypass the reader if it might switch scenes or layers. */
  if (a.globalf != b.globalf || a.fileflags != b.fileflags || a.curscene != b.curscene ||
      (a.cur_view_layer != b.cur_view_layer &&
       !bindings.scene_key(uint64_t(b.cur_view_layer), a.cur_view_layer)))
  {
    return "FileGlobal";
  }
  /* The native file ends with the constant DNA1 payload and ENDB. Unlike
   * the prefix these have stable addresses. Reject unknown trailing data. */
  const MemFileChunk *x = live.chunks.last(), *y = target.chunks.last();
  if (!x || !y || x->id_session_uid || y->id_session_uid) {
    return "missing schema";
  }
  while (x && y && !x->id_session_uid && !y->id_session_uid) {
    if (!x->buf || !y->buf || x->size != y->size ||
        (x->buf != y->buf && memcmp(x->buf, y->buf, x->size)))
    {
      return "memfile schema";
    }
    x = static_cast<const MemFileChunk *>(x->prev);
    y = static_cast<const MemFileChunk *>(y->prev);
  }
  return x && y && x->id_session_uid && y->id_session_uid ? nullptr : "schema boundary";
}

/* Compare complete runs even when the restored subset pinned an array
 * that a full run writes inline. Require paired allocation keys witnessed
 * by both streams and the reader map or the typed private string field.
 * Never modify borrowed buffers. */
static void canonicalize_data(const UndoTabReuse::Runs &runs, int h)
{
  const auto a = run_chunks(runs.source), b = run_chunks(runs.target);
  const IdStream live(a), target(b);
  if (live.size != target.size) {
    return;
  }
  const uint32_t uid = runs.source->id_session_uid;
  Map<uint64_t, uint64_t> keys;
  Set<uint64_t> destinations;
  Vector<WrittenBlock> blocks;
  if (!parse_blocks(live, h, blocks)) {
    return;
  }
  /* Attribute names and brush references can be copied outside direct
   * link. Pair a specific owning field with exactly one allocation header.
   * The payload, including every byte of both identifiers, still compares. */
  struct PrivateKey {
    uint64_t saved;
    int64_t field;
    int type;
  };
  Map<uint64_t, PrivateKey> private_keys;
  Set<uint64_t> brush_keys;
  Vector<int64_t> tokens;
  const int weak = dna::sdna_struct_id_get<AssetWeakReference>();
  auto pair_field = [&](int64_t at, int type, bool optional = true) {
    uint64_t x, y;
    return live.read(at, &x, 8) && target.read(at, &y, 8) &&
           (type != weak || !x || brush_keys.add(x)) &&
           ((x == y && (x || optional)) || (x && y && private_keys.add(x, PrivateKey{y, at, type})));
  };
  for (const WrittenBlock &block : blocks) {
    WrittenBlock old{};
    if (!read_block(target, h, block.data_at - h, old) || block.code != old.code ||
        block.sdna != old.sdna || block.nr != old.nr || block.len != old.len)
    {
      return;
    }
    /* Keep the outer BHead intact. For relocated owners the indexed
     * reader checks both keys and every outgoing ID independently. */
    if (block.data_at == h && (block.code == ID_ME || block.code == ID_OB)) {
      continue;
    }
    if (blocks[0].code == ID_ME && block.code == BLO_CODE_DATA &&
        block.sdna == dna::sdna_struct_id_get<blender::Attribute>() && block.nr > 0 &&
        block.len % sizeof(blender::Attribute) == 0 &&
        block.len / int64_t(sizeof(blender::Attribute)) == block.nr)
    {
      for (int64_t i = 0; i < block.nr; ++i) {
        const int64_t at = block.data_at + i * sizeof(blender::Attribute) +
                           offsetof(blender::Attribute, name);
        if (!pair_field(at, 0, false)) {
          return;
        }
      }
    }
    if (blocks[0].code == ID_SCE && block.code == BLO_CODE_DATA && block.nr == 1) {
      /* Tool refresh can replace both weak references after undo. Neither
       * the active Brush nor the Palette or gravity Object is a DATA key. */
      if (block.sdna == dna::sdna_struct_id_get<Sculpt>() && block.len == sizeof(Sculpt)) {
        const int64_t paint = block.data_at + offsetof(Sculpt, paint);
        if (!pair_field(paint + offsetof(Paint, brush_asset_reference), weak) ||
            !pair_field(paint + offsetof(Paint, tool_brush_bindings) +
                            offsetof(ToolSystemBrushBindings, main_brush_asset_reference),
                        weak))
        {
          return;
        }
      }
      if (block.sdna == dna::sdna_struct_id_get<NamedBrushAssetReference>() &&
          block.len == sizeof(NamedBrushAssetReference) &&
          !pair_field(block.data_at + offsetof(NamedBrushAssetReference, brush_asset_reference),
                      weak))
      {
        return;
      }
      if (block.sdna == weak && block.len == sizeof(AssetWeakReference) &&
          brush_keys.contains(block.old))
      {
        if (!pair_field(block.data_at + offsetof(AssetWeakReference, asset_library_identifier), 0) ||
            !pair_field(block.data_at + offsetof(AssetWeakReference, relative_asset_identifier), 0))
        {
          return;
        }
      }
    }
    if (const PrivateKey *key = private_keys.lookup_ptr(block.old)) {
      if (block.code != BLO_CODE_DATA || block.sdna != key->type || block.nr != 1 ||
          !block.len || (key->type == weak && block.len != sizeof(AssetWeakReference)) ||
          old.old != key->saved || !destinations.add(old.old))
      {
        return;
      }
      tokens.append(key->field);
      tokens.append(block.data_at - h + 8);
      continue;
    }
    if (block.old != old.old && (block.code != BLO_CODE_DATA || struct_is_id(block.sdna) ||
                                 !bindings.matches(uid, old.old, block.old) ||
                                 !keys.add(block.old, old.old) || !destinations.add(old.old)))
    {
      return;
    }
  }
  if (tokens.size() != 2 * private_keys.size()) {
    return;
  }
  /* A tool refresh can recycle one weak reference for another. Only
   * allow cycles among field-specific pairs. A general pointer mapping
   * must never overlap any other key, including an unchanged allocation. */
  for (const WrittenBlock &block : blocks) {
    if (destinations.contains(block.old) &&
        (blocks[0].code != ID_SCE || !private_keys.contains(block.old) ||
         !private_keys.contains(private_keys.lookup_ptr(block.old)->saved)))
    {
      return;
    }
  }
  /* Project the two streams onto the same value for reader-discarded fields.
   * Only the disposable live copy may be edited, never a borrowed chunk.
   * With the target as dictionary, borrowed slices already compare equal. */
  auto mask = [&](int64_t pos, int bytes, uint8_t bits) {
    while (bytes > 0) {
      const auto i = std::upper_bound(live.starts.begin(), live.starts.end(), pos) -
                     live.starts.begin() - 1;
      const MemFileChunk &c = *a[i];
      const size_t off = size_t(pos - live.starts[i]);
      const size_t n = std::min<size_t>(bytes, c.size - off);
      if (!c.is_identical) {
        char *dst = const_cast<char *>(c.buf) + off;
        if (bits == 0xff) {
          target.read(pos, dst, n);
        }
        else {
          uint8_t value;
          if (target.read(pos, &value, 1)) {
            *dst = char((uint8_t(*dst) & ~bits) | (value & bits));
          }
        }
      }
      bytes -= int(n);
      pos += n;
    }
  };
  for (const int64_t at : tokens) {
    mask(at, 8, 0xff);
  }
  if (!blocks.is_empty() && blocks[0].code == ID_ME && blocks[0].len == sizeof(Mesh)) {
    const int64_t flag = h + offsetof(Mesh, texspace_flag);
    char x, y;
    if (live.read(flag, &x, 1) && target.read(flag, &y, 1) &&
        (x & y & ME_TEXSPACE_FLAG_AUTO))
    {
      mask(flag, 1, ME_TEXSPACE_FLAG_AUTO_EVALUATED);
    }
  }
  auto replace = [&](int64_t pos) {
    uint64_t ptr;
    if (!live.read(pos, &ptr, 8)) {
      return;
    }
    const auto *key = keys.lookup_ptr(ptr);
    uint64_t expected;
    if (!key || !target.read(pos, &expected, 8) || expected != *key) {
      return;
    }
    const auto i = std::upper_bound(live.starts.begin(), live.starts.end(), pos) -
                   live.starts.begin() - 1;
    const MemFileChunk &c = *a[i];
    const size_t off = size_t(pos - live.starts[i]);
    if (!c.is_identical && off + 8 <= c.size) {
      memcpy(const_cast<char *>(c.buf) + off, key, 8);
    }
  };
  const SDNA &dna = *DNA_sdna_current_get();
  for (const auto &block : blocks) {
    if (!keys.is_empty() && block.code == BLO_CODE_DATA) {
      replace(block.data_at - h + 8);
    }
    if (block.sdna <= 0 || block.sdna >= dna.structs.size() || block.nr <= 0) {
      continue;
    }
    const int64_t stride = dna.types_size[dna.structs[block.sdna]->type_index];
    if (stride && block.len / stride == block.nr && block.len % stride == 0) {
      for (const DerivedField field : derived_fields(dna, block.sdna)) {
        for (int64_t i = 0; i < block.nr; ++i) {
          mask(block.data_at + i * stride + field.offset, field.size, field.bits);
        }
      }
      if (keys.is_empty()) {
        continue;
      }
      for (int offset : pointer_offsets(block.sdna)) {
        for (int64_t i = 0; i < block.nr; ++i) {
          replace(block.data_at + i * stride + offset);
        }
      }
    }
  }
}
#include "undo_tabs_witness.hh"
}  // namespace undo_tabs

bool BKE_undo_tabs_reference_reader()
{
  const char *env = std::getenv("MIXAR_UNDO_REFERENCE");
  return env && STREQ(env, "1");
}

void BKE_undo_tabs_verify_live(Main *main)
{
  auto &reuse = g_partial.reuse;
  if (!reuse.dictionary) {
    return;
  }
  if (BKE_undo_tabs_reference_reader()) {
    reuse.declined = "reference reader";
    return;
  }
  /* Object mode and linked placeholders are lossy writer projections.
   * Do not enter the encoder on a pending edit mesh in ANY tab. */
  if (reuse.walk.mode) {
    reuse.mode_blocked = true;
    reuse.declined = "mode step";
    return;
  }
  const MemFileChunk *libraries = nullptr;
  if (const char *reason = undo_tabs::library_target(*main, *reuse.to, libraries)) {
    reuse.declined = reason;
    return;
  }
  MemFile &probe = g_partial.probe;
  if (!BLO_undo_capture_live(
          main, reuse.to, &probe, g_partial.headers, reuse.walk.writer_ids, reuse.walk.linked_ids))
  {
    reuse.declined = "live encode failed";
    return;
  }
  if (const char *reason = undo_tabs::check_globals(probe, *reuse.to)) {
    reuse.declined = reason;
    return;
  }
  if (const char *reason = undo_tabs::check_libraries(*main, reuse, probe, libraries)) {
    reuse.declined = reason;
    return;
  }
  reuse.libraries_verified = libraries != nullptr;
  /* QA inventory exercises every owned reader callback, retaining the
   * real cursor and relocation recording needed on the following walk. */
  const char *reread = std::getenv("MIXAR_UNDO_REREAD_ALL");
  if (reread && STREQ(reread, "1")) {
    reuse.declined = "inventory reader";
    return;
  }
  reuse.compare_live(probe, g_partial.tab);
  if (reuse.ready) {
    /* Recalc-only differences in library runs have already been proved.
     * Keep their address keys in the indexes, never patch a placeholder. */
    if (libraries) {
      for (auto *c = libraries; c && c->id_session_uid; c = undo_tabs::Cursor::next(c)) {
        if (reuse.changed.contains(c->id_session_uid)) {
          reuse.changed.remove(c->id_session_uid);
        }
      }
    }
    /* Apply the same reader-derived projection to mismatched indexed
     * runs as to aligned runs. Never mutate shared history buffers. */
    if (reuse.membership) {
      const auto &index = *reuse.membership;
      /* Reuse the comparison walk as the native reader's live UID index.
       * No UID hashing for the common prefix. Absent UIDs still have to
       * pass removal and foreign-reference checks in the batch plan. */
      reuse.start_batch_index();
      for (const auto [uid, id] : reuse.walk.entries) {
        reuse.index_live(uid, id);
        if (index.a.matches(*id) && index.b.find(uid) &&
            (index.b.matches(*id) || id->id_type() == ID_ME || id->id_type() == ID_OB) &&
            !index.a.equal_run(index.b, uid))
        {
          reuse.changed.add(uid, {index.a.find(uid), index.b.find(uid)});
        }
      }
    }
    undo_tabs::compare_restored(reuse, main);
    Vector<uint32_t> equal;
    for (const auto &pair : reuse.changed.values()) {
      int code;
      if (pair.source->size < 32 || reuse.witnessed.contains(pair.source->id_session_uid) ||
          reuse.leaf_only.contains(pair.source->id_session_uid) ||
          reuse.relocated_moves.contains(pair.source->id_session_uid))
      {
        continue;
      }
      memcpy(&code, pair.source->buf, 4);
      if (const IDTypeInfo *type = BKE_idtype_get_info_from_idcode(short(code))) {
        uint64_t len;
        memcpy(&len, pair.source->buf + 16, 8);
        undo_tabs::canonicalize_data(pair, len == size_t(type->struct_size) ? 32 : 24);
        /* Eliminate cache-only differences for both consumers. This is
         * exact, including recalc, ID flags and the entire private tail. */
        if (code != ID_SCE && pair.source->size == pair.target->size &&
            !memcmp(pair.source->buf, pair.target->buf, pair.source->size) &&
            undo_tabs::same_tail(pair))
        {
          equal.append(pair.source->id_session_uid);
        }
      }
    }
    for (uint32_t uid : equal) {
      reuse.changed.remove(uid);
    }
  }
}
