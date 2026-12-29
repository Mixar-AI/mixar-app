/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

namespace undo_tabs {

/* A refusal by a different owner must not force an idle light through
 * direct-link. Require the same complete value proof as an in-place walk.
 * Embedded recalc words still belong to the ordinary reader. */
static bool reader_preview(UndoTabReuse &reuse,
                           ID &id,
                           const UndoTabReuse::Runs &runs,
                           size_t size,
                           bNodeTree *tree,
                           UndoTreeRecalc *tags,
                           bool projected = false)
{
  if (id.id_type() != ID_LA || size != sizeof(Light) || !reuse.ready ||
      (!reuse.aligned && !reuse.membership) || (tree && !tags))
  {
    return false;
  }
  const char *body = id_start(*runs.source, id, size);
  if (!body || !id_start(*runs.target, id, size)) {
    return false;
  }
  const bool direct = projected || reuse.projected.contains(id.session_uid);
  Bindings::DirectKeys keys(bindings, direct ? id.session_uid : 0);
  ValuePlan plan;
  if (!plan.stage(id, runs, body - runs.source->buf, nullptr, true) || plan.preview_writes != 1 ||
      plan.writes.size() != 1 || (tree && plan.trees.size() != 1))
  {
    return false;
  }
  if (tree) {
    const auto &entry = plan.trees.front();
    *tags = {&tree->id, entry.target_recalc, entry.target_tags};
  }
  auto &write = plan.writes.front();
  reuse.previews.push_back({id.session_uid, &id, write.dst, std::move(write.data)});
  return true;
}

static void publish_previews(UndoTabReuse &reuse, const Set<uint32_t> &reread)
{
  for (const auto &item : reuse.previews) {
    if (reread.contains(item.uid)) {
      continue;
    }
    PreviewImage *preview = BKE_previewimg_id_get(item.owner);
    if (preview && reinterpret_cast<char *>(preview->changed_timestamp) == item.dst &&
        !((preview->flag[0] | preview->flag[1]) & PRV_RENDERING))
    {
      memcpy(preview->changed_timestamp, item.bytes.data(), sizeof(preview->changed_timestamp));
    }
  }
  reuse.previews.clear();
}

}  // namespace undo_tabs
