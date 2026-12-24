/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

/* Included inside blender::undo_tabs. */
/* mesh_blend_read_data clears AUTO_EVALUATED. The active graph writes
 * it back to the original after the post-read capture. Only skip that
 * one bit, with AUTO enabled on both sides. Bounds and manual mode still
 * compare byte for byte, as do all blocks following the mesh. */
static bool same_reader_output(const MemFileChunk &post,
                               const MemFileChunk &live,
                               const ID &id,
                               size_t size)
{
  if (id.id_type() != ID_ME) {
    return same_except_tags(post, live, id, size);
  }
  const char *x = id_start(post, id, size), *y = id_start(live, id, size);
  if (!x || !y || post.size != live.size || x - post.buf != y - live.buf) {
    return false;
  }
  constexpr size_t flag = offsetof(Mesh, texspace_flag);
  const size_t h = size_t(x - post.buf);
  const int delta = x[flag] ^ y[flag];
  return (!delta || (delta == ME_TEXSPACE_FLAG_AUTO_EVALUATED &&
                     (x[flag] & ME_TEXSPACE_FLAG_AUTO))) &&
         !memcmp(post.buf, live.buf, h + recalc_begin) &&
         !memcmp(x + recalc_end, y + recalc_end, flag - recalc_end) &&
         !memcmp(x + flag + 1, y + flag + 1, post.size - h - flag - 1);
}

/* Induction over consecutive successful walks. The source step is the
 * last destination (checked by serial in partial_begin). Compare its run
 * to this destination, and the independently pinned reader output to the
 * raw live run. Both include all DATA. A resurrected owner's file address
 * need not equal its live address, but each pair must agree internally. */
static void compare_restored(UndoTabReuse &reuse, Main *main = nullptr)
{
  if (bindings.after.is_empty() || reuse.changed.is_empty()) {
    return;
  }
  Cursor previous;
  if (!previous.build(reuse.dictionary->chunks.first(), reuse.walk.entries.size() * 2)) {
    return;
  }
  /* The aligned delta can omit foreign links. Require the complete
   * previous suffix against the same fresh encode, including packed pins
   * and the source partition. Keep its recalc plan separate. */
  const MemFileChunk *suffix = nullptr;
  if (main && library_target(*main, *reuse.dictionary, suffix)) {
    return;
  }
  if (reuse.libraries_verified) {
    UndoTabReuse prior;
    prior.to = reuse.dictionary;
    prior.live_map = reuse.source_map;
    prior.walk.linked_ids = reuse.walk.linked_ids;
    if (!suffix || check_libraries(*main, prior, *reuse.from, suffix)) {
      return;
    }
  }
  bool stable = true;
  if (reuse.membership) {
    const auto &dest = reuse.membership->b;
    stable = !reuse.membership->rebound && previous.compatible(dest, true);
  }
  else {
    auto check = [&](uint32_t, const MemFileChunk *a, const MemFileChunk *b) {
      if (a->size < 16 || b->size < 16 || memcmp(a->buf + 8, b->buf + 8, 8)) {
        stable = false;
      }
    };
    auto owned = [&](uint32_t uid) {
      return uid && BKE_undo_owner_map_lookup(reuse.live_map, uid) == bindings.scene;
    };
    if (!reuse.aligned || !collect_delta(reuse.dictionary->chunks.first(),
                                         reuse.to->chunks.first(), check, owned) || !stable)
    {
      return;
    }
  }
  for (const auto [uid, id] : reuse.walk.entries) {
    const auto *pair = reuse.changed.lookup_ptr(uid);
    if (!pair) {
      continue;
    }
    const auto *saved = previous.find(uid);
    const auto *entry = bindings.after.lookup_ptr(uid);
    if (!saved || !entry || ID_IS_LINKED(id) || id->override_library ||
        ID_IS_OVERRIDE_LIBRARY_VIRTUAL(id) ||
        BKE_undo_owner_map_lookup(reuse.live_map, uid) != bindings.scene ||
        BKE_undo_owner_map_lookup(reuse.source_map, uid) != bindings.scene ||
        BKE_undo_owner_map_lookup(g_partial.step_owners, uid) != bindings.scene)
    {
      continue;
    }
    const auto *post = entry->post;
    /* Direct link allocates private Scene DATA. The preserve callback
     * then swaps live tool settings back, so the reader's allocation map
     * alone cannot describe the resulting Sculpt paint data. Require two
     * complete equal pairs before bypassing that callback. Never carry this
     * proof across membership changes or a Scene edit. */
    if (id->id_type() == ID_SCE) {
      if (reuse.libraries_verified && !reuse.membership && uid == bindings.scene &&
          same_except_tags(*saved, *pair->target, *id, sizeof(Scene)) &&
          same_tail({saved, pair->target}) &&
          same_except_tags(*post, *pair->source, *id, sizeof(Scene)) &&
          same_tail({post, pair->source}))
      {
        reuse.witnessed.add(uid);
      }
      continue;
    }
    if (id->id_type() != ID_OB && id->id_type() != ID_ME) {
      continue;
    }
    /* A carried pin may predate a channel-only restore. Even if both
     * pairs match, the live channels must equal the destination or be
     * explicitly restored. A silent edit can put them back at the pin. */
    bool channels_equal = true;
    if (id->id_type() == ID_OB) {
      const char *live = id_start(*pair->source, *id, sizeof(Object));
      const char *dest = id_start(*pair->target, *id, sizeof(Object), Cursor::address(saved));
      if (!live || !dest) {
        continue;
      }
      for (const Field f : channels) {
        if (memcmp(live + f.offset, dest + f.offset, f.size)) {
          channels_equal = false;
          break;
        }
      }
    }
    /* A move after a reader swap has two different modifier list heads.
     * Prove the entire stack within each address space. The only payload
     * the publisher may then copy across the pairs is the transform. */
    if (!reuse.membership && id->id_type() == ID_OB && !id->override_library) {
      Object &ob = *reinterpret_cast<Object *>(id);
      Translation saved_move, live_move;
      auto only_channels = [&](const MemFileChunk *a, const MemFileChunk *b, Translation &move) {
        return prove_translation(*a, *b, ob, move) && !move.selection && !move.rename &&
               !move.rays && !move.visibility && same_tail({a, b});
      };
      if (only_channels(saved, pair->target, saved_move) &&
          only_channels(post, pair->source, live_move) &&
          (!channels_equal || saved_move.transform || live_move.transform))
      {
        reuse.relocated_moves.add(uid);
        continue;
      }
    }
    const size_t size = id->id_type() == ID_OB ? sizeof(Object) : sizeof(Mesh);
    if (channels_equal &&
        same_except_tags(*saved, *pair->target, *id, size, Cursor::address(saved)) &&
        same_tail({saved, pair->target}) &&
        same_reader_output(*post, *pair->source, *id, size) && same_tail({post, pair->source}))
    {
      /* A collision requires an independent proof of each outgoing slot. */
      if (stable) {
        reuse.witnessed.add(uid);
      }
      else {
        reuse.leaf_only.add(uid);
      }
    }
  }
  if (!stable && reuse.membership && !reuse.leaf_only.is_empty()) {
    reuse.membership->previous = std::make_unique<Cursor>(std::move(previous));
  }
}
