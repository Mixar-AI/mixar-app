/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/* Included after the live reader. The caller has proved ownership and
 * every outgoing ID link. Directional sync from an earlier visibility
 * write is redundant only when the complete Object still matches. Keep
 * the current pending flags and publish the new undo boundary as usual. */
int BKE_undo_tabs_retained_recalc(const ID &id, const int flags)
{
  const auto &reuse = g_partial.reuse;
  auto &stats = g_partial.reuse.replay;
  /* The ordinary identical-ID reader does not replay a saved recalc
   * word from an older press. Retain pending work and the pose exception.
   * The caller checked the live body and links. Selection is published
   * separately by the batch, with its own sync. */
  if (reuse.ready && reuse.adjacent && reuse.membership && !reuse.mode_blocked &&
      !id.override_library && !id.recalc_after_undo_push &&
      reuse.history_identical.contains(id.session_uid) &&
      (id.id_type() == ID_ME || id.id_type() == ID_KE || id.id_type() == ID_CU_LEGACY ||
       id.id_type() == ID_NT || (id.id_type() == ID_OB && !id_cast<const Object &>(id).pose &&
                                !id_cast<const Object &>(id).mode)))
  {
    ++g_partial.reuse.identical_replays;
    return int(id.recalc);
  }
  const unsigned extra = unsigned(flags) & ~id.recalc;
  /* RNA_property_update adds PARAMETERS to the hide callback's SYNC.
   * A standalone parameter request has no such witness. */
  const bool paired = (reuse.membership || reuse.aligned) && (extra & ID_RECALC_SYNC_TO_EVAL) &&
                      (extra & ID_RECALC_PARAMETERS);
  const unsigned local = ID_RECALC_SYNC_TO_EVAL | ID_RECALC_BASE_FLAGS |
                         (paired ? unsigned(ID_RECALC_PARAMETERS) : 0u);
  if (id.id_type() == ID_OB && extra) {
    ++stats.objects;
    stats.live |= id.recalc;
    stats.requested |= extra;
    stats.after_push |= id.recalc_after_undo_push;
    stats.pairs += paired;
  }
  if (!reuse.ready || !reuse.adjacent || id.id_type() != ID_OB ||
      reuse.mode_blocked || id.recalc_after_undo_push || id.override_library ||
      !extra || (extra & ~local) ||
      id_cast<const Object &>(id).mode != OB_MODE_OBJECT)
  {
    return flags;
  }
  UndoTabReuse::Runs runs{};
  if (reuse.membership) {
    const auto &index = *reuse.membership;
    runs = {index.a.find(id.session_uid), index.b.find(id.session_uid)};
  }
  else if (reuse.aligned && !reuse.projected.contains(id.session_uid)) {
    if (const auto *delta = reuse.changed.lookup_ptr(id.session_uid)) {
      runs = *delta;
    }
  }
  const auto *a = runs.source, *b = runs.target;
  if (!a || !b || (!reuse.equal_objects.contains(id.session_uid) &&
                   (!undo_tabs::same_except_tags(*a, *b, id, sizeof(Object)) ||
                    !undo_tabs::same_tail({a, b}))))
  {
    return flags;
  }
  undo_tabs::EvaluationTags target;
  const uint64_t key = reuse.equal_objects.contains(id.session_uid) ?
                           undo_tabs::Cursor::address(b) : 0;
  const char *body = undo_tabs::id_start(*b, id, sizeof(Object), key);
  if (!body) {
    return flags;
  }
  target.read(body);
  /* A visibility change can be pushed before its last sync is flushed.
   * On an indexed walk the saved sync is redundant only when it is also
   * part of that push, the entire live run agrees and no live work is lost.
   * Scene base flags still pass the independent evaluated-output test. */
  if (target.target_recalc &&
      (!reuse.membership || (target.target_recalc & ~target.target_tags) ||
       (target.target_recalc & ~local)))
  {
    return flags;
  }
  stats.saved += target.target_recalc != 0;
  ++g_partial.reuse.retained_sync;
  return int(id.recalc);
}
