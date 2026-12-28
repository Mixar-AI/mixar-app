/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/* Private implementation of undo_tabs_partial.cc. */

#include "undo_tabs_compare.hh"

namespace blender {

/** What tab walks re-read since the last memfile push, and from which step: the
 * live document holds that step's version of each. The next push's memfile
 * differs from the previous one by the walks' restores too, which are no change
 * of the pushing tab (the invariant test's liveness seeds: a tab's undo of its
 * own move of a shared object read as the next pushing tab moving it, and that
 * tab's undo of a later link was refused). */
struct WalkSource {
  uint64_t serial = 0;
  /** The tab whose walk it was (#UNDO_TAB_DOCUMENT for a whole-document walk). */
  uint32_t tab = UNDO_TAB_DOCUMENT;
  /** The name the datablock had once read back: the reader gives it a ``.00N``
   * suffix when another datablock holds its name by then. That rename is the
   * walk's, not a change of the tab that pushes next. */
  std::string name;
};

struct WalkRestored {
  /** A whole-document walk re-read everything from this step. */
  WalkSource all;
  Map<uint32_t, WalkSource> ids;
  /** Taken at the push: the data of objects in Edit Mode then. Every push flushes
   * every edit mesh, so their difference is the editing tab's, whoever pushed. */
  Set<uint32_t> in_edit;
  /* The undo writer strips edit mode. Keep the original sparse mode
   * inventory independently of the shared ownership projection. */
  Map<uint32_t, uint32_t> modes;
  /* Sparse results of the existing shared-ID comparison. If A changes a
   * shared ID, B snapshots it and A branches, the new difference at B is
   * still A's. No memfile or ID pointer survives the comparison. */
  Map<uint32_t, uint32_t> authors;
  size_t name_bytes = 0;

  void record(uint32_t uid, WalkSource source)
  {
    WalkSource &slot = ids.lookup_or_add_default(uid);
    name_bytes -= undo_name_bytes(slot.name);
    slot = std::move(source);
    name_bytes += undo_name_bytes(slot.name);
  }
};

static WalkRestored &walk_info_ensure(const UndoStep *step)
{
  if (!step->mixar_walk_restored) {
    const_cast<UndoStep *>(step)->mixar_walk_restored = MEM_new<WalkRestored>(__func__);
  }
  return *static_cast<WalkRestored *>(step->mixar_walk_restored);
}

static UndoTabsMemfileGetFn g_memfile_get = nullptr;

bool BKE_undo_tabs_can_open(const UndoStep *step, std::string *reason)
{
  if (!step || step->type != BKE_UNDOSYS_TYPE_MEMFILE) {
    return true;
  }
  if (g_memfile_get && BLO_undo_can_open(g_memfile_get(step))) {
    return true;
  }
  if (reason) {
    *reason = RPT_("could not open the undo step");
  }
  return false;
}

/* With partial restore armed, global references (e.g. a Text) survive
 * independently of the file. For restored local IDs require the same UID
 * and name before touching Main. A replacement by name is not the edit owner. */
bool BKE_undo_tabs_preload_has_refs(const UndoStep *step, Span<ID *> refs, std::string *reason)
{
  auto missing = [&]() {
    if (reason) {
      *reason = RPT_("a datablock that step edited no longer exists");
    }
    return false;
  };
  Map<uint32_t, ID *> wanted;
  for (ID *id : refs) {
    if (!id) {
      return missing();
    }
    if (ID_IS_LINKED(id)) {
      continue;
    }
    const uint32_t uid = id->session_uid;
    /* Before unapplying a delta check owned IDs and edit objects. Once
     * armed, use the reader's final shared/global decisions. */
    if (BKE_undo_tabs_partial_active()) {
      if (BKE_undo_tabs_partial_decide(uid, true) != UndoPartialDecision::Restore) {
        continue;
      }
    }
    else if (id->id_type() != ID_OB &&
             BKE_undo_owner_map_lookup(step->mixar_owners, uid) == UNDO_TAB_DOCUMENT)
    {
      continue;
    }
    wanted.add(uid, id);
  }
  if (wanted.is_empty()) {
    return true;
  }
  /* Only the first chunk of a wanted UID matters. Never index DATA. */
  if (const MemFile *file = g_memfile_get ? g_memfile_get(step) : nullptr) {
    for (const MemFileChunk &chunk : file->chunks) {
      if (ID *id = wanted.lookup_default(chunk.id_session_uid, nullptr)) {
        if (!chunk.buf || chunk_id_name(&chunk, id->name) != id->name) {
          return missing();
        }
        wanted.remove(chunk.id_session_uid);
        if (wanted.is_empty()) {
          return true;
        }
      }
    }
  }
  return missing();
}

static bool step_is_memfile(const UndoStep *us)
{
  return us != nullptr && us->type != nullptr && STREQ(us->type->identifier, "GLOBAL_UNDO");
}

static int step_index(const UndoStack *ustack, const UndoStep *us)
{
  return us != nullptr ? BLI_findindex(&ustack->steps, us) : -1;
}

/* Adjacent steps and the source of a walk. Index only watched UIDs, and
 * release all chunk pointers before leaving validation. Heap storage keeps
 * references stable while looking up the second member of a pair. */
struct StepIndex {
  const UndoStep *step;
  IdChunks chunks;
  IdAddresses ids;

  StepIndex(const UndoStep *us, const MemFile *file, const Set<uint32_t> &uids)
      : step(us), chunks(memfile_id_chunks(file, uids)), ids(file)
  {
  }
};

class ComparisonWindow {
  const Set<uint32_t> &uids_;
  std::unique_ptr<StepIndex> recent_[3];

 public:
  explicit ComparisonWindow(const Set<uint32_t> &uids) : uids_(uids) {}

  const StepIndex &get(const UndoStep *us)
  {
    int i = 0;
    while (i < 3 && recent_[i] && recent_[i]->step != us) {
      i++;
    }
    if (i == 3 || !recent_[i]) {
      i = std::min(i, 2);
      recent_[i] = std::make_unique<StepIndex>(us, g_memfile_get(us), uids_);
    }
    for (; i > 0; i--) {
      recent_[i].swap(recent_[i - 1]);
    }
    return *recent_[0];
  }
};

struct EqKey {
  const UndoStep *a;
  const UndoStep *b;
  uint32_t uid;
  uint64_t hash() const
  {
    return get_default_hash(a, b, uid);
  }
  friend bool operator==(const EqKey &x, const EqKey &y)
  {
    return x.a == y.a && x.b == y.b && x.uid == y.uid;
  }
};

/* Cache expensive semantic comparisons across preflight and decode. */
static Map<EqKey, bool> g_eq_cache;

static void forget_comparisons(const UndoStep *step)
{
  if (!g_eq_cache.is_empty()) {
    g_eq_cache.remove_if([&](auto item) { return item.key.a == step || item.key.b == step; });
    if (g_eq_cache.is_empty()) {
      /* Release the guarded slot array before allocator shutdown. */
      g_eq_cache.clear();
    }
  }
}

static bool steps_id_equal(ComparisonWindow &window,
                           const UndoStep *a,
                           const UndoStep *b,
                           const uint32_t uid,
                           const ID *id)
{
  const EqKey key{a, b, uid};
  if (const bool *hit = g_eq_cache.lookup_ptr(key)) {
    return *hit;
  }
  const StepIndex &ia = window.get(a);
  const StepIndex &ib = window.get(b);
  const bool equal = id_chunks_equal(ia.chunks.lookup_ptr(uid), ib.chunks.lookup_ptr(uid), id, ia.ids, ib.ids);
  g_eq_cache.add(key, equal);
  return equal;
}

/** The datablock differs from the step a walk read it from only by the name the
 * reader gave it (#WalkSource::name), and still has that name: no change since
 * the walk. */
static bool renamed_by_read(ComparisonWindow &window,
                            const WalkSource &walked,
                            const UndoStep *source,
                            const UndoStep *us,
                            const uint32_t uid,
                            const ID *id)
{
  if (walked.name.empty()) {
    return false;
  }
  const StepIndex &iw = window.get(source);
  const StepIndex &iu = window.get(us);
  const Vector<const MemFileChunk *> *cw = iw.chunks.lookup_ptr(uid);
  const Vector<const MemFileChunk *> *cu = iu.chunks.lookup_ptr(uid);
  if (cw == nullptr || cu == nullptr || cw->is_empty() || cu->is_empty()) {
    return false;
  }
  const char *code = walked.name.c_str();
  if (chunk_id_name((*cu)[0], code) != walked.name || chunk_id_name((*cw)[0], code) == walked.name) {
    return false;
  }
  return id_chunks_equal(cw, cu, id, iw.ids, iu.ids, true);
}

struct IdChange {
  int index;
  uint32_t author;
  /** A walk's restore (credited at the next push): the undoing itself, never a
   * change that walk has taken back. */
  bool by_walk = false;
  bool operator==(const IdChange &) const = default;
};
using IdChanges = Map<uint32_t, Vector<IdChange>>;

/** The change history of ``watched`` across the whole stack. A memfile change is
 * credited to the authors of surviving edits since the preceding memfile. */
static IdChanges collect_id_changes(const UndoStack *ustack, const Map<uint32_t, ID *> &watched)
{
  IdChanges out;
  Set<uint32_t> uids;
  for (const auto item : watched.items()) {
    uids.add(item.key);
  }
  ComparisonWindow window(uids);
  Map<uint64_t, const UndoStep *> sources;
  for (const UndoStep &step : ustack->steps) {
    if (step.mixar_serial && step_is_memfile(&step)) {
      sources.add_new(step.mixar_serial, &step);
    }
  }
  const UndoStep *prev_step = nullptr;
  bool have_prev = false;
  auto walk_source = [&](const UndoStep *step, const uint32_t uid) -> WalkSource {
    const WalkRestored *wr = static_cast<const WalkRestored *>(step->mixar_walk_restored);
    if (wr == nullptr || g_memfile_get == nullptr) {
      return {};
    }
    const WalkSource *found = wr->ids.lookup_ptr(uid);
    return found ? *found : wr->all;
  };
  /* Datablocks a mode step named since the previous memfile, and its authors. */
  Map<uint32_t, Vector<uint32_t>> mode_authors;
  /* The author of the latest mode step that named each datablock. */
  Map<uint32_t, uint32_t> last_mode_author;
  /* A mode step names the OBJECT it edits (edit mesh, sculpt), but the change is
   * to its data, and it reaches no memfile until the next push of any tab flushes
   * the edit: an object's name stands for its watched data too. */
  Map<std::string, Vector<uint32_t>> by_name;
  for (const auto item : watched.items()) {
    if (item.value != nullptr) {
      by_name.lookup_or_add_default(item.value->name).append(item.key);
    }
  }
  if (G_MAIN != nullptr) {
    for (const Object &ob : G_MAIN->objects) {
      const ID *data = static_cast<const ID *>(ob.data);
      if (data != nullptr && watched.contains(data->session_uid)) {
        by_name.lookup_or_add_default(ob.id.name).append_non_duplicates(data->session_uid);
      }
    }
  }
  struct RefMatch {
    const Map<std::string, Vector<uint32_t>> *by_name;
    Vector<uint32_t> found;
  };
  int index = -1;
  for (const UndoStep *us = ustack->steps.first_as<const UndoStep>(); us; us = us->next) {
    index++;
    const MemFile *memfile = (step_is_memfile(us) && g_memfile_get != nullptr) ? g_memfile_get(us) :
                                                                                  nullptr;
    if (memfile == nullptr) {
      if (us->type != nullptr && us->type->step_foreach_ID_ref != nullptr) {
        /* A mode step (a stroke, an edit-mesh step) names what it changes; matched
         * by name, as the walk resolves its references. */
        RefMatch match{&by_name, {}};
        us->type->step_foreach_ID_ref(
            const_cast<UndoStep *>(us),
            [](void *user_data, UndoRefID *id_ref) {
              RefMatch *m = static_cast<RefMatch *>(user_data);
              if (const Vector<uint32_t> *uids = m->by_name->lookup_ptr(id_ref->name)) {
                for (const uint32_t uid : *uids) {
                  m->found.append_non_duplicates(uid);
                }
              }
            },
            &match);
        for (const uint32_t uid : match.found) {
          walk_info_ensure(us).authors.add(uid, us->mixar_author_uid);
          out.lookup_or_add_default(uid).append({index, us->mixar_author_uid});
          mode_authors.lookup_or_add_default(uid).append_non_duplicates(us->mixar_author_uid);
          last_mode_author.add_overwrite(uid, us->mixar_author_uid);
        }
      }
      continue;
    }
    if (have_prev) {
      for (const uint32_t uid : uids) {
        /* Re-read by a walk since the previous push: what the push changed is its
         * difference from the step the walk read it from. */
        const WalkSource walked = walk_source(us, uid);
        bool changed;
        const ID *id = watched.lookup(uid);
        if (const UndoStep *source = sources.lookup_default(walked.serial, nullptr)) {
          changed = !steps_id_equal(window, source, us, uid, id) &&
                    !renamed_by_read(window, walked, source, us, uid, id);
          /* The walk's own change (it re-read another version than the previous
           * memfile held) is the walking tab's: a tab's undo that took back its
           * own recolour of a shared material is a change to that material. */
          if (!steps_id_equal(window, prev_step, source, uid, id)) {
            out.lookup_or_add_default(uid).append({index, walked.tab, true});
          }
        }
        else {
          changed = !steps_id_equal(window, prev_step, us, uid, id);
        }
        if (changed) {
          /* A datablock a mode step named since the previous memfile: this memfile
           * is where that edit landed (any tab's push flushes every edit mesh), so
           * it is the mode steps' authors' change, not the pushing tab's. A share
           * pushed while the other tab had the mesh in Edit Mode read as the
           * receiving tab editing it, and refused its undo of the link. */
          const Vector<uint32_t> *by_mode = mode_authors.lookup_ptr(uid);
          /* In Edit Mode at the push: the flush of the editing tab's edit mesh. */
          const WalkRestored *info = static_cast<const WalkRestored *>(us->mixar_walk_restored);
          const uint32_t *editor = (info != nullptr && info->in_edit.contains(uid)) ?
                                       last_mode_author.lookup_ptr(uid) :
                                       nullptr;
          /* Anything else is this memfile step's own change: a mode step in
           * between is credited through what it names, never with every
           * datablock that changed by the next push (a tab's edit-mesh step read
           * as moving another tab's shared object, and refused its undo). */
          const bool flushed = info != nullptr && info->in_edit.contains(uid);
          if (by_mode != nullptr) {
            for (const uint32_t author : *by_mode) {
              out.lookup_or_add_default(uid).append({index, author});
            }
          }
          /* The pushing tab's own change too, unless it is the flush of an edit mesh
           * (a mode step naming an object does not make the object's delete by the
           * next push another tab's). */
          if (by_mode == nullptr || !flushed) {
            const uint32_t author = walk_info_ensure(us).authors.lookup_or_add(
                uid, editor ? *editor : us->mixar_author_uid);
            out.lookup_or_add_default(uid).append({index, author});
          }
        }
      }
    }
    prev_step = us;
    have_prev = true;
    mode_authors.clear();
  }
  return out;
}

enum class SharedFate { Keep, Restore, Refuse };

/**
 * A walk takes back only the pressing tab's own actions, wherever they landed.
 * ``lo`` is the older of the walk's target and the tab's cursor:
 *
 * - this tab did not change it after ``lo``: KEEP it exactly as it is, whatever
 *   the other tabs did to it (keeping never touches their work);
 * - this tab changed it, and another tab changed it after ``lo`` too or has an
 *   older change to it undone since (its cursor is behind that change): REFUSE,
 *   the two cannot be told apart in one memfile;
 * - only this tab changed it: RESTORE it with the tab. For removals the
 *   memfile validator must also prove safety against the complete restore set.
 */
static SharedFate shared_fate(const UndoStack *ustack,
                              const uint32_t tab_uid,
                              const int lo,
                              const Vector<IdChange> *changes,
                              const char **r_why,
                              const bool removing = false)
{
  if (changes == nullptr) {
    return SharedFate::Keep;
  }
  const int active = step_index(ustack, ustack->step_active);
  bool by_tab = false;
  const char *foreign = nullptr;
  for (const IdChange &c : *changes) {
    if (c.author == tab_uid) {
      by_tab |= c.index > lo;
      continue;
    }
    if (c.index > lo) {
      foreign = RPT_("another tab changed it since that step");
      continue;
    }
    const UndoStep *cursor = (c.author != UNDO_TAB_DOCUMENT) ?
                                 BKE_undosys_tab_cursor(const_cast<UndoStack *>(ustack), c.author) :
                                 nullptr;
    if (!c.by_walk && (c.index > active || (cursor != nullptr && c.index > step_index(ustack, cursor)))) {
      foreign = RPT_("another tab has taken back its own change to it");
    }
    else if (removing && !c.by_walk && !foreign) {
      /* A deletion also consumes edits older than the cursor. Only a
       * single author can retire a shared ID, even on redo. */
      foreign = RPT_("this tab made it after that step and another tab uses it now");
    }
  }
  /* Keeping it exactly as it is never touches another tab's work, whatever the
   * other tabs did to it: only a restore (this tab changed it) can conflict. */
  if (!by_tab) {
    return SharedFate::Keep;
  }
  if (foreign != nullptr) {
    *r_why = foreign;
    if (CLOG_CHECK(&LOG, CLG_LEVEL_DEBUG)) {
      std::string list;
      for (const IdChange &c : *changes) {
        list += " " + std::to_string(c.index) + ":" + std::to_string(c.author);
      }
      CLOG_DEBUG(&LOG, "refuse for tab %u (lo %d, active %d): changes%s", tab_uid, lo, active, list.c_str());
    }
    return SharedFate::Refuse;
  }
  return SharedFate::Restore;
}

}  // namespace blender
