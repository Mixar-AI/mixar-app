/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

/* Compare in the live address space. Both BHeads must name the same owner.
 * Pair DATA by writer position and exact layout, including nested allocations.
 * Only typed slots and declared arrays may use this map. Leave every value
 * difference and every directional tag for its ordinary consumer. */
static bool project_owned(ID &id,
                          const UndoTabReuse::Runs &runs,
                          size_t size,
                          size_t scene_ids,
                          UndoTabReuse::Projection &out,
                          const MemFile *target = nullptr)
{
  const char *a = id_start(*runs.source, id, size), *b = id_start(*runs.target, id, size);
  if (!a || !b || a - runs.source->buf != b - runs.target->buf) {
    return false;
  }
  const int h = int(a - runs.source->buf);
  DataPairs ids;
  Vector<UndoWalkIDs::Recalc> tags;
  MoveComparison projection(ids, tags, id);
  auto refuse = [&](const char *why) {
    const char *profile = std::getenv("MIXAR_UNDO_PROFILE");
    if (profile && STREQ(profile, "1") &&
        (ID_IS_LINKED(&id) || id.id_type() == ID_SCE || std::getenv("MIXAR_UNDO_TRACE_IDS")))
    {
      std::fprintf(stderr, "UNDO_PROFILE owned_declined type=%.2s uid=%u stage=%s\n",
                   id.name, id.session_uid, why);
      if (projection.failed >= 0) {
        projection.report_refusal();
      }
    }
    return false;
  };
  if (!projection.load({runs.target, runs.source}, h, scene_ids,
                       id.id_type() == ID_ME ? target : nullptr, true) ||
      !struct_is_id(projection.blocks[0].sdna))
  {
    return refuse("block layout");
  }
  for (const auto &block : projection.blocks) {
    if (block.data_at != h && struct_is_id(block.sdna)) {
      projection.embedded.add(block.old);
    }
  }
  if (!projection.visit([&](const WrittenBlock &block, int64_t at) {
        return projection.prepare(block, at, true);
      }))
  {
    return refuse("typed slot");
  }
  if (!projection.compare_arrays()) {
    return refuse("array");
  }
  if (id.id_type() == ID_IM && (!target || !projection.image_source(*target, b))) {
    return false;
  }
  memcpy(projection.x.data() + h + recalc_begin, b + recalc_begin, recalc_end - recalc_begin);
  out.live = std::move(projection.y);
  out.saved = std::move(projection.x);
  return true;
}

/* The suffix has no scalar publisher. Compare the entire logical stream,
 * independent of chunk boundaries, before accepting a private relocation. */
static bool same_library_body(ID &id,
                              const UndoTabReuse::Runs &runs,
                              size_t size,
                              const MemFile *target = nullptr)
{
  if (same_except_tags(*runs.source, *runs.target, id, size) && same_tail(runs)) {
    return true;
  }
  UndoTabReuse::Projection scratch;
  const bool mapped = project_owned(id, runs, size, 0, scratch, target);
  if (mapped) {
    const auto pair = scratch.pair(id.session_uid);
    if (same_except_tags(*pair.source, *pair.target, id, size)) {
      return true;
    }
  }
  const char *profile = std::getenv("MIXAR_UNDO_PROFILE");
  if (profile && STREQ(profile, "1")) {
    std::fprintf(stderr, "UNDO_PROFILE library_declined type=%.2s uid=%u proof=%s\n",
                 id.name, id.session_uid, mapped ? "payload" : "layout_or_pointer");
  }
  return false;
}

static void project_owners(UndoTabReuse &reuse)
{
  if (!reuse.aligned || reuse.membership || reuse.changed.is_empty()) {
    return;
  }
  for (const auto [uid, id] : reuse.walk.candidates()) {
    auto *pair = reuse.changed.lookup_ptr(uid);
    if (!pair || reuse.witnessed.contains(uid) || reuse.leaf_only.contains(uid) ||
        reuse.relocated_moves.contains(uid) || ID_IS_LINKED(id) || id->session_uid != uid)
    {
      continue;
    }
    const auto *info = BKE_idtype_get_info_from_idcode(id->id_type());
    if (!info) {
      continue;
    }
    const size_t n = id->id_type() == ID_SCE ? reuse.walk.entries.size() : 0;
    const size_t size = info->struct_size;
    const auto &a = *pair->source, &b = *pair->target;
    const char *body = id_start(a, *id, size);
    if (!body) {
      continue;
    }
    /* Object channels live in the root. An identical tail has no
     * allocations to pair. Empty node arrays can differ in the tree itself. */
    const size_t end = size_t(body - a.buf) + size;
    if ((id->id_type() == ID_OB && b.buf && a.size == b.size &&
         !memcmp(a.buf + end, b.buf + end, a.size - end) && same_tail(*pair)) ||
        (same_except_tags(a, b, *id, size) && same_tail(*pair)))
    {
      continue;
    }
    auto out = std::make_unique<UndoTabReuse::Projection>();
    if (!project_owned(*id, *pair, size, n, *out, reuse.to)) {
      continue;
    }
    /* Eliminate complete equality before charging scratch. A single
     * differing recalc word still requires the directional publisher. */
    if (out->live == out->saved) {
      reuse.changed.remove(uid);
      continue;
    }
    /* Limit scratch retained across owners, including both flat streams. */
    const size_t bytes = out->live.size() + out->saved.size();
    if (reuse.projected_bytes + bytes > 2 * undo_encode::run_limit(reuse.walk.entries.size())) {
      continue;
    }
    reuse.projected_bytes += bytes;
    reuse.projected.add(uid);
    *pair = out->pair(uid);
    reuse.projections.push_back(std::move(out));
  }
  const char *profile = std::getenv("MIXAR_UNDO_PROFILE");
  if (profile && STREQ(profile, "1")) {
    std::fprintf(stderr, "UNDO_PROFILE projected_owners=%zu scratch_bytes=%zu\n",
                 size_t(reuse.projected.size()), reuse.projected_bytes);
  }
}
