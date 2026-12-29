/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

/* Record equality before the reader can discard the live comparison.
 * An aligned delta omits only complete matching runs of owned IDs.
 * A changed run must also match its private data and links. */
static void undo_tabs_note_equal_runs(UndoTabReuse &reuse, const bool sparse = false)
{
  using namespace undo_tabs;
  if (!reuse.ready || !reuse.aligned || reuse.membership || !reuse.adjacent) {
    return;
  }
  DataPairs ids;
  for (const auto [uid, id] : sparse ? reuse.walk.candidates() : reuse.walk.entries) {
    if (sparse && !reuse.changed.contains(uid)) {
      continue;
    }
    if (sparse) {
      reuse.checked_runs.add(uid);
    }
    if (id->recalc_after_undo_push || id->override_library || ID_IS_OVERRIDE_LIBRARY_VIRTUAL(id) ||
        BKE_undo_owner_map_lookup(reuse.live_map, uid) != g_partial.tab)
    {
      continue;
    }
    const bool mesh = id->id_type() == ID_ME;
    EvaluationTags tags{};
    if (const auto *runs = reuse.changed.lookup_ptr(uid)) {
      const auto &a = *runs->source, &b = *runs->target;
      if (mesh || id->id_type() == ID_OB) {
        const size_t size = mesh ? sizeof(Mesh) : sizeof(Object);
        const char *live = id_start(a, *id, size), *body = id_start(b, *id, size);
        if (!live || !body || live - a.buf != body - b.buf) {
          continue;
        }
        tags.read(body);
        Vector<UndoWalkIDs::Recalc> embedded;
        MoveComparison check(ids, embedded, *id);
        if (!check.matches(*runs, int(body - b.buf), 0, mesh ? reuse.to : nullptr) ||
            check.transform || check.selection || !embedded.is_empty())
        {
          continue;
        }
      }
      else {
        const auto *info = BKE_idtype_get_info_from_idcode(id->id_type());
        if (!info || !same_except_tags(a, b, *id, size_t(info->struct_size)) || !same_tail(*runs)) {
          continue;
        }
      }
    }
    reuse.equal_ids.add(uid);
    /* A mesh swap may drop synthetic sync only with no real requests on either side. */
    if (mesh && !id->recalc && !id->recalc_up_to_undo_push && !tags.target_tags &&
        !tags.target_recalc)
    {
      reuse.clean_meshes.add(uid);
    }
  }
}

/* Only the reader consumes these sets. Check changed DATA before any
 * canonicalization. For a successful value patch no other witnesses are
 * needed. A refusal must finish before releasing the live walk. */
static void undo_tabs_prepare_reader_tags(UndoTabReuse &reuse)
{
  const char *policy = std::getenv("MIXAR_UNDO_DEFER_TAGS");
  if (!reuse.adjacent || !reuse.aligned || reuse.membership || reuse.move_only ||
      reuse.walk.entries.size() < 256 || reuse.changed.size() > 128 ||
      (policy && STREQ(policy, "0")))
  {
    undo_tabs_note_equal_runs(reuse);
    return;
  }
  reuse.deferred_equal = true;
  undo_tabs_note_equal_runs(reuse, true);
  const char *verify = std::getenv("MIXAR_UNDO_VERIFY");
  if (verify && STREQ(verify, "1")) {
    undo_tabs_finish_reader_tags(reuse, g_partial.tab);
    Set<uint32_t> equal = std::move(reuse.equal_ids);
    Set<uint32_t> clean = std::move(reuse.clean_meshes);
    reuse.equal_ids = {};
    reuse.clean_meshes = {};
    undo_tabs_note_equal_runs(reuse);
    std::fprintf(stderr, "UNDO_READER_TAGS result=%s\n",
                 equal == reuse.equal_ids && clean == reuse.clean_meshes ? "ok" : "mismatch");
  }
}
