/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include "BLO_undo_capture_limits.hh"

/* Included inside blender, after PartialState. No evidence from a failed
 * reader, an editor preload, a linked owner or a mode transition. */
struct RestoredRuns {
  Vector<ID *> candidates;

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
    if (candidates.is_empty()) {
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

/* The ordinary reader has already combined pending and directional flags,
 * pose exceptions and sync. Only adjacent steps of one scene have no
 * intervening push which could consume a different tab's component tags. */
UndoRereadTags BKE_undo_tabs_reread_tags(const ID &id)
{
  const auto &reuse = g_partial.reuse;
  if (!reuse.dictionary || reuse.mode_blocked || reuse.unpushed.contains(id.session_uid)) {
    return UndoRereadTags::Components;
  }
  if (id.id_type() == ID_ME && id.recalc == ID_RECALC_SYNC_TO_EVAL &&
      reuse.clean_meshes.contains(id.session_uid))
  {
    g_partial.mesh_caches.restore(id);
    return UndoRereadTags::IdenticalMesh;
  }
  return reuse.adjacent ? UndoRereadTags::Directional : UndoRereadTags::Components;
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

Span<ID *> BKE_undo_tabs_batch_ids(Span<ID *> &dense)
{
  if (!g_partial.reuse.ready || !g_partial.live_owners || !g_partial.step_owners ||
      g_partial.live_owners->single_scene != g_partial.tab ||
      g_partial.step_owners->single_scene != g_partial.tab || !g_partial.restore.is_empty() ||
      !g_partial.keep.is_empty())
  {
    return {};
  }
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
  g_partial.reuse.reused = 0;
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
