/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include "BLO_undo_capture_limits.hh"

/* Included inside blender, after PartialState. No evidence from a failed
 * reader, an editor preload, a linked owner or a mode transition. */
struct RestoredRuns {
  Vector<ID *> candidates, dependencies;

  const bool capture = g_partial.decoded && !g_partial.reread.is_empty() &&
                       !BKE_undo_tabs_reference_reader() && g_partial.reuse.dictionary &&
                       g_partial.reuse.to && !g_partial.reuse.mode_blocked &&
                       g_partial.live_owners->single_scene == g_partial.tab &&
                       g_partial.step_owners->single_scene == g_partial.tab &&
                       g_partial.reread.size() <= 2048 && G_MAIN &&
                       (G_MAIN->libraries.is_empty() || g_partial.reuse.libraries_verified);

  void note(ID *id)
  {
    if (capture && !ID_IS_LINKED(id) && !id->override_library &&
        !ID_IS_OVERRIDE_LIBRARY_VIRTUAL(id) &&
        (id->id_type() == ID_ME ||
         (id->id_type() == ID_OB && id_cast<Object *>(id)->mode == OB_MODE_OBJECT)))
    {
      candidates.append(id);
    }
    else if (capture && g_partial.reuse.adjacent && !ID_IS_LINKED(id) &&
             !id->override_library && !ID_IS_OVERRIDE_LIBRARY_VIRTUAL(id) &&
             ELEM(id->id_type(), ID_NT, ID_CU_LEGACY, ID_KE))
    {
      dependencies.append(id);
    }
  }

  void finish(const UndoStep &step)
  {
    if (UndoProfile::enabled()) {
      std::fprintf(stderr,
                   "UNDO_PROFILE reused=%d reread=%lld reason=%s",
                   g_partial.reuse.reused,
                   static_cast<long long>(g_partial.reread.size()),
                   step.mixar_declined ? step.mixar_declined : "in place");
      for (const auto item : g_partial.counts.items()) {
        std::fprintf(stderr, " %.2s=%d", reinterpret_cast<const char *>(&item.key), item.value);
      }
      std::fprintf(stderr, "\n");
      std::fprintf(stderr, "UNDO_PROFILE directional_swaps=%lld equal_objects=%lld\n",
                   static_cast<long long>(g_partial.reuse.layer_swaps.size()),
                   static_cast<long long>(g_partial.reuse.equal_objects.size()));
      std::fprintf(stderr, "UNDO_PROFILE history_index_hit=%d\n",
                   int(g_partial.reuse.history_index_hit));
      std::fprintf(stderr, "UNDO_PROFILE history_identical=%d kept_groups=%d\n",
                   g_partial.reuse.identical_replays, g_partial.reuse.kept_groups);
      const auto &stats = g_partial.reuse.replay;
      std::fprintf(stderr,
                   "UNDO_PROFILE retained_sync=%d replay_objects=%d sync_parameters=%d "
                   "saved_pending=%d live_mask=%u replay_mask=%u after_push=%u adjacent=%d\n",
                   g_partial.reuse.retained_sync, stats.objects, stats.pairs, stats.saved,
                   stats.live, stats.requested, stats.after_push, int(g_partial.reuse.adjacent));
    }
    /* The reader removes a newly read library with no linked IDs. Record
     * that outcome only for this immutable destination, never a pathname. */
    if (g_partial.decoded && !step.mixar_last_translation && g_partial.reuse.empty_library && G_MAIN &&
        G_MAIN->libraries.is_empty())
    {
      undo_tabs::bindings.dropped_library = step.mixar_serial;
    }
    const auto &reuse = g_partial.reuse;
    if (reuse.observe) {
      if (!g_partial.decoded || step.mixar_last_translation || !G_MAIN ||
          !G_MAIN->scenes.is_single() || G_MAIN->scenes.first()->id.session_uid != g_partial.tab ||
          !g_partial.reread.contains(g_partial.tab))
      {
        return;
      }
      /* One independently owned Scene run, even after a large read. */
      candidates = {};
      candidates.append(&G_MAIN->scenes.first()->id);
    }
    if (candidates.is_empty() && dependencies.is_empty()) {
      return;
    }
    UndoProfile timer;
    struct OwnedFile : MemFile {
      OwnedFile() : MemFile{} {}
      ~OwnedFile()
      {
        BLO_memfile_free(this);
      }
    };
    /* An oversized mesh batch must not discard a small group witness.
     * A re-read geometry tree can otherwise rebuild every modifier interface. */
    if (!reuse.observe && !dependencies.is_empty()) {
      auto extra = std::make_shared<OwnedFile>();
      if (BLO_undo_capture_restored(dependencies, extra.get())) {
        undo_tabs::bindings.merge(extra, dependencies.size());
      }
    }
    if (candidates.is_empty()) {
      return;
    }
    auto file = std::make_shared<OwnedFile>();
    undo_encode::CaptureLimit limit(reuse.observe ? reuse.scene_capacity : 0);
    if (BLO_undo_capture_restored(candidates, file.get())) {
      if (reuse.observe) {
        undo_tabs::bindings.preserve = {reuse.source_serial, step.mixar_serial, file};
      }
      else {
        undo_tabs::bindings.merge(file, candidates.size());
      }
    }
    timer.mark("capture_restored");
  }
};

/* Recorded flags can omit silent edits even when another component was tagged.
 * Only a proved equal live run can rely on the reader's directional flags. */
UndoRereadTags BKE_undo_tabs_reread_tags(ID &id)
{
  const auto &reuse = g_partial.reuse;
  if (id.id_type() == ID_OB && !reuse.mode_blocked) {
    if (const unsigned *extra = reuse.layer_swaps.lookup_ptr(id.session_uid)) {
      id.recalc |= *extra;
      return UndoRereadTags::Directional;
    }
  }
  if (!reuse.equal_ids.contains(id.session_uid)) {
    return UndoRereadTags::Components;
  }
  if (id.id_type() == ID_ME && id.recalc == ID_RECALC_SYNC_TO_EVAL &&
      reuse.clean_meshes.contains(id.session_uid))
  {
    g_partial.mesh_caches.restore(id);
    return UndoRereadTags::IdenticalMesh;
  }
  return UndoRereadTags::Directional;
}

void undo_tabs_forget_reader_output()
{
  /* The next undo may return to exactly this reader output. Keep only
   * integer DATA keys for that destination. No post-read bytes or pins
   * are evidence across a push. */
  undo_tabs::bindings.after = {};
  undo_tabs::bindings.preserve = {};
}

void BKE_undo_tabs_partial_record(const ID &id)
{
  if (g_partial.active && !g_partial.whole && g_partial.reread.add(id.session_uid)) {
    /* Only committed swaps/removals invalidate a surviving capture.
     * A failed batch plan can still use it in the regular reader. */
    auto &after = undo_tabs::bindings.after;
    if (after.contains(id.session_uid)) {
      after.remove(id.session_uid);
    }
    g_partial.counts.lookup_or_add(id.id_type(), 0)++;
    if (UndoProfile::enabled() && std::getenv("MIXAR_UNDO_TRACE_IDS")) {
      std::fprintf(stderr, "UNDO_READ %u %s\n", id.session_uid, id.name);
    }
  }
}

bool BKE_undo_tabs_read_uid(const uint32_t uid)
{
  return g_partial.active && !g_partial.whole && g_partial.reread.contains(uid);
}

static void undo_tabs_record_counts(UndoStep &step)
{
  step.mixar_last_reread = int(g_partial.reread.size());
  step.mixar_read_type_count = 0;
  for (const auto item : g_partial.counts.items()) {
    if (step.mixar_read_type_count < int(ARRAY_SIZE(step.mixar_read_types))) {
      step.mixar_read_types[step.mixar_read_type_count++] = {item.key, item.value};
    }
  }
}

ViewLayer *BKE_undo_tabs_batch_layer()
{
  return g_partial.reuse.batch_layer;
}

Span<ID *> BKE_undo_tabs_batch_ids(Span<ID *> &dense, Scene *&active)
{
  const auto &reuse = g_partial.reuse;
  if (reuse.color_changed || reuse.mode_blocked || !reuse.ready || !g_partial.live_owners ||
      !g_partial.step_owners)
  {
    return {};
  }
  if (reuse.multi) {
    if (!reuse.batch_scene || (!reuse.membership && g_partial.step_owners != g_partial.live_owners)) {
      return {};
    }
  }
  else if (g_partial.live_owners->single_scene != g_partial.tab ||
           g_partial.step_owners->single_scene != g_partial.tab ||
           !g_partial.restore.is_empty() || !g_partial.keep.is_empty())
  {
    return {};
  }
  active = reuse.batch_scene;
  const auto &ids = g_partial.reuse.batch_dense;
  dense = Span<ID *>(ids.data(), int64_t(ids.size()));
  return g_partial.reuse.batch;
}

bool BKE_undo_tabs_batch_absent(const uint32_t uid)
{
  /* Aligned walks have equal owned populations by construction. Only
   * membership walks can retire an owner. Reuse the proof's target index. */
  const auto &index = g_partial.reuse.membership;
  return index && !index->b.find(uid);
}

void BKE_undo_tabs_batch_cancel()
{
  if (!g_partial.reuse.mode_reload.is_empty()) {
    g_partial.reuse.mode_blocked = true;
  }
  g_partial.reuse.previews.clear();
  g_partial.reuse.equal_objects = {};
  g_partial.reuse.layer_swaps = {};
  if (g_partial.reuse.membership) {
    g_partial.reuse.equal_ids = {};
  }
  g_partial.reuse.identical_replays = g_partial.reuse.kept_groups = 0;
  g_partial.reuse.replay = {};
  g_partial.reuse.reused = g_partial.reuse.retained_sync = 0;
  undo_tabs::bindings.pending = {};
}

void BKE_undo_tabs_batch_restored(ID &id)
{
  g_partial.published.append(&id);
}

void BKE_undo_tabs_walk_restored_note(const UndoStep *source)
{
  if (!g_partial.active || source == nullptr || !STREQ(source->type->identifier, "GLOBAL_UNDO")) {
    return;
  }
  if (g_partial.whole) {
    g_walk_restored.all = {source->mixar_serial, UNDO_TAB_DOCUMENT};
    g_walk_restored.ids.clear();
    g_walk_restored.name_bytes = 0;
    return;
  }
  RestoredRuns restored;
  Map<uint32_t, std::string> names;
  if (source->mixar_live_batch) {
    for (ID *id : g_partial.published) {
      names.add(id->session_uid, id->name);
      restored.note(id);
    }
  }
  else if (G_MAIN != nullptr && !g_partial.reread.is_empty()) {
    ID *id;
    FOREACH_MAIN_ID_BEGIN (G_MAIN, id) {
      if (g_partial.reread.contains(id->session_uid)) {
        names.add(id->session_uid, id->name);
        restored.note(id);
      }
    }
    FOREACH_MAIN_ID_END;
  }
  restored.finish(*source);
  for (const uint32_t uid : g_partial.reread) {
    g_walk_restored.record(
        uid, {source->mixar_serial, g_partial.tab, names.lookup_default(uid, "")});
  }
}
