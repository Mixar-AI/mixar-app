/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bke
 *
 * Mixar per-tab undo: the partial-restore state the reader consults (arm,
 * validate, decide per datablock, end), the mode-step ownership check, and
 * the harness view of the stack as JSON (``BKE_undo_tabs.hh``).
 */
#define DNA_DEPRECATED_ALLOW
#include <algorithm>
#include <cstdio>
#include <cstddef>
#include <cstdlib>
#include <cstring>
#include <memory>
#include <string>
#include <unordered_map>
#include <vector>

#include <fmt/format.h>

#include "CLG_log.h"

#include "BLI_listbase.hh"
#include "BLI_utildefines.hh"
#include "BLI_hash.hh"
#include "BLI_map.hh"
#include "BLI_string.hh"
#include "BLI_string_utf8.hh"
#include "BLI_time.hh"
#include "BLI_assert.hh"
#include "BLI_set.hh"
#include "BLI_vector.hh"

#include "BLO_undofile.hh"

#include "BLT_translation.hh"

#include "DNA_ID.h"
#include "DNA_fileglobal_types.h"
#include "BLO_core_bhead.hh"
#include "DNA_action_types.h"
#include "DNA_anim_types.h"
#include "DNA_asset_types.h"
#include "DNA_attribute_types.h"
#include "DNA_camera_types.h"
#include "DNA_collection_types.h"
#include "DNA_constraint_types.h"
#include "DNA_key_types.h"
#include "DNA_curveprofile_types.h"
#include "DNA_light_types.h"
#include "DNA_material_types.h"
#include "DNA_modifier_types.h"
#include "DNA_sdna_type_ids.hh"
#include "DNA_world_types.h"
#include "DNA_genfile.h"
#include "DNA_image_types.h"
#include "DNA_layer_types.h"
#include "DNA_sdna_types.h"
#include "DNA_sdna_pointers.hh"
#include "DNA_mesh_types.h"
#include "DNA_node_types.h"
#include "DNA_object_types.h"
#include "DNA_object_force_types.h"
#include "DNA_pointcache_types.h"
#include "DNA_packedFile_types.h"
#include "DNA_scene_types.h"
#include "DNA_sequence_types.h"
#include "DNA_windowmanager_types.h"

#include "BKE_anim_data.hh"
#include "BKE_attribute_storage.hh"
#include "BKE_mesh.h"
#include "BKE_collection.hh"
#include "BKE_context.hh"
#include "BKE_global.hh"
#include "BKE_idprop.hh"
#include "BKE_idtype.hh"
#include "BKE_layer.hh"
#include "BKE_lib_id.hh"
#include "BKE_lib_query.hh"
#include "BKE_main.hh"
#include "BKE_modifier.hh"
#include "BKE_main_invariants.hh"
#include "BKE_node_tree_update.hh"
#include "BKE_node.hh"
#include "BKE_object.hh"
#include "BKE_scene.hh"
#include "BKE_undo_system.hh"
#include "DEG_depsgraph_selection.hh"
#include "BKE_undo_profile.hh"
#include "BKE_undo_tabs.hh"
#include "BKE_wm_runtime.hh"

#include "DEG_depsgraph.hh"
#include "DEG_depsgraph_build.hh"
#include "DEG_depsgraph_query.hh"

#include "MEM_guardedalloc.h"

#include "undo_tabs_intern.hh"
#include "undo_tabs_reuse.hh"
#include "undo_tabs_mesh_caches.hh"
#include "undo_tabs_topology.hh"

namespace blender {

static CLG_LogRef LOG = {"undo.tabs"};

}  // namespace blender

#include "undo_tabs_validate.hh"
namespace blender::undo_tabs {
/* Copy only integer offsets. Do not retain SDNA strings or guarded allocations
 * across DNA shutdown. Includes nested structures and arrays of pointers. */
static const std::vector<int> &pointer_offsets(const int type, bool id_links = false)
{
  static const auto tables = [] {
    const SDNA *sdna = DNA_sdna_current_get();
    std::vector<std::vector<int>> result(2 * sdna->structs.size());
    const dna::pointers::PointersInDNA layout(*sdna);
    for (int index = 0; index < sdna->structs.size(); ++index) {
      auto &offsets = result[index];
      for (const auto &p : layout.get_for_struct(index).pointers) {
        /* A Material ** points at owned DATA, a Material * at an ID.
         * Never admit the latter through a DATA binding. */
        if (!p.name.startswith("**")) {
          const int to = DNA_struct_find_index_without_alias(sdna, p.member_type_name);
          if (p.member_type_name == "ID" ||
              (to >= 0 && sdna->structs[to]->members_num &&
               sdna->types[sdna->structs[to]->members[0].type_index] == "ID"))
          {
            result[index + sdna->structs.size()].push_back(int(p.offset));
            continue;
          }
        }
        offsets.push_back(int(p.offset));
      }
    }
    return result;
  }();
  return tables[type + (id_links ? tables.size() / 2 : 0)];
}
}  // namespace blender::undo_tabs
#include "undo_tabs_translation.hh"
#include "undo_tabs_selection.hh"
#include "undo_tabs_render.hh"
#include "undo_tabs_values.hh"

namespace blender {

/* -------------------------------------------------------------------- */
/** \name Partial restore state (M2)
 * \{ */

struct PartialState {
  bool active = false;
  bool decoded = false;
  UndoTabReuse reuse;
  undo_tabs::MeshCacheHolds mesh_caches;
  MemFile probe{};
  Vector<MemFileChunk> headers;
  /** M4: a whole-document restore, every ID re-read. */
  bool whole = false;
  uint32_t tab = UNDO_TAB_DOCUMENT;
  const UndoOwnerMap *step_owners = nullptr;
  UndoOwnerMap *live_owners = nullptr;
  /** Shared datablocks nobody changed since the step: kept as they are live. */
  Set<uint32_t> keep;
  /** Shared datablocks only this tab changed since the step: restored (the author
   * takes back its own change, which the other tab sees, as sharing means). */
  Set<uint32_t> restore;
  /** What the reader re-read in this restore (decided Restore). */
  Set<uint32_t> reread;
  Map<short, int> counts;
  Vector<ID *> published;
  Set<short> kept_types;
};

static PartialState g_partial;

static WalkRestored g_walk_restored;
#include "undo_tabs_restored.hh"

void BKE_undo_tabs_walk_restored_free(UndoStep *us)
{
  if (us != nullptr && us->mixar_walk_restored != nullptr) {
    WalkRestored *info = static_cast<WalkRestored *>(us->mixar_walk_restored);
    if (us->mixar_abandoned && !info->authors.is_empty()) {
      UndoStep *next = us->next;
      while (next && !step_is_memfile(next)) {
        next = next->next;
      }
      /* Newest first. Preserve the successor's own authorship and any more
       * recent change already folded into it. Never grow the replacement's
       * records with its own tab's discarded edits. */
      if (next && next->mixar_tab_uid != us->mixar_tab_uid) {
        auto &authors = walk_info_ensure(next).authors;
        for (const auto item : info->authors.items()) {
          authors.add(item.key, item.value);
        }
      }
    }
    MEM_delete(info);
    us->mixar_walk_restored = nullptr;
  }
}

void BKE_undo_tabs_walk_restored_take(UndoStep *us, Set<uint32_t> &&in_edit)
{
  BKE_undo_tabs_walk_restored_free(us);
  g_walk_restored.in_edit = std::move(in_edit);
  if (g_walk_restored.all.serial != 0 || !g_walk_restored.ids.is_empty() ||
      !g_walk_restored.in_edit.is_empty())
  {
    us->mixar_walk_restored = MEM_new<WalkRestored>(__func__, std::move(g_walk_restored));
  }
  g_walk_restored = WalkRestored{};
}

void BKE_undo_tabs_walk_restored_forget()
{
  g_walk_restored = WalkRestored{};
}

#include "undo_tabs_page_probe.hh"

void BKE_undo_tabs_step_caches_forget(const UndoStep *step)
{
  if (!step) {
    return;
  }
  forget_comparisons(step);
  if (undo_tabs::bindings.serial == step->mixar_serial) {
    undo_tabs::bindings = {};
  }
}

bool BKE_undo_tabs_partial_check(Main *bmain,
                                 const UndoStack *ustack,
                                 const uint32_t tab_uid,
                                 const UndoStep *target,
                                 std::string *r_reason)
{
  /* Recompute live ownership after handlers, even on this shortcut. */
  if (target && target->mixar_owners && target->mixar_owners->single_scene == tab_uid &&
      bmain && bmain->scenes.is_single() && bmain->scenes.first()->id.session_uid == tab_uid &&
      !BKE_undo_tab_scene_is_lane(bmain->scenes.first()))
  {
    const UndoStep *later = target->next;
    while (later && (!later->mixar_owners || later->mixar_owners->shared_by.is_empty())) {
      later = later->next;
    }
    if (!later) {
      return true;
    }
  }
  UndoOwnerMap *live = BKE_undo_owner_map_build(bmain, nullptr);
  const bool ok = partial_validate(bmain, ustack, tab_uid, target, live, nullptr, nullptr, r_reason);
  BKE_undo_owner_map_free(live);
  return ok;
}

bool BKE_undo_tabs_partial_begin(Main *bmain,
                                 const UndoStack *ustack,
                                 const uint32_t tab_uid,
                                 const UndoStep *target,
                                 std::string *r_reason,
                                 const bool allow_reuse)
{
  BLI_assert(!g_partial.active);
  UndoProfile phase;
  UndoWalkIDs walk;
  UndoOwnerMap *live = BKE_undo_owner_map_build(bmain, nullptr, nullptr, allow_reuse ? &walk : nullptr);
  Set<uint32_t> keep, restore;
  const UndoOwnerMap *partition = nullptr;
  if (!partial_validate(bmain, ustack, tab_uid, target, live, &keep, &restore, r_reason, &partition)) {
    BKE_undo_owner_map_free(live);
    return false;
  }
  phase.mark("validate_owners");
  auto &bindings = undo_tabs::bindings;
  const bool returning = ustack->mixar_reuse_tab == UNDO_TAB_DOCUMENT &&
                         bindings.after.is_empty() && bindings.serial == target->mixar_serial;
  if (!allow_reuse || !ustack->mixar_reuse_source || bindings.scene != tab_uid ||
      (!returning && (ustack->mixar_reuse_tab != tab_uid ||
                      bindings.serial != ustack->mixar_reuse_source->mixar_serial))) {
    bindings = {};
  }
  g_partial.active = true;
  g_partial.tab = tab_uid;
  g_partial.step_owners = partition;
  g_partial.live_owners = live;
  if (allow_reuse && !bmain->is_memfile_undo_flush_needed && !bmain->use_memfile_full_barrier) {
    g_partial.reuse.declined = ustack->mixar_reuse_source ? "live topology" : "no source";
    const UndoStep *source = ustack->mixar_reuse_source;
    if (source && (source->mixar_owners == live || undo_tabs_live_matches(live) ||
                   (live->single_scene == tab_uid && source->mixar_owners &&
                    source->mixar_owners->single_scene == tab_uid))) {
      g_partial.reuse.walk = std::move(walk);
      auto get = probe_getter(source, target, partition, live, tab_uid, bmain);
      g_partial.reuse.prepare(*ustack, target, live, tab_uid, get, partition);
    }
  }
  else {
    g_partial.reuse.declined = allow_reuse ? "flush or barrier" : "preload";
  }
  phase.mark("index_delta");
  g_partial.keep = std::move(keep);
  g_partial.restore = std::move(restore);
  CLOG_DEBUG(&LOG, "partial restore armed for tab %u", tab_uid);
  return true;
}

bool BKE_undo_tabs_ids_owned(Main *bmain,
                             const uint32_t tab_uid,
                             const Span<ID *> ids,
                             std::string *r_reason,
                             const UndoStack *ustack,
                             const UndoStep *target)
{
  const bool single = bmain && bmain->scenes.is_single() &&
                      bmain->scenes.first()->id.session_uid == tab_uid &&
                      !BKE_undo_tab_scene_is_lane(bmain->scenes.first());
  UndoOwnerMap *live = single ? nullptr : BKE_undo_owner_map_build(bmain, nullptr);
  Vector<ID *> shared;
  if (live && !live->shared_by.is_empty()) {
    for (ID *id : ids) {
      if (id && live->shared_by.contains(id->session_uid)) {
        shared.append(id);
      }
    }
  }
  const Set<uint32_t> shared_ok = BKE_undo_tabs_shared_ok(ustack, tab_uid, target, shared);
  bool ok = true;
  for (ID *id : ids) {
    if (id == nullptr) {
      if (r_reason) {
        *r_reason = RPT_("a datablock that step edited no longer exists");
      }
      ok = false;
      break;
    }
    const uint32_t owner = (GS(id->name) == ID_SCE) ?
                               BKE_undo_tab_uid_for_scene(bmain, reinterpret_cast<Scene *>(id)) :
                               BKE_undo_owner_map_lookup(live, id->session_uid);
    /* The tab's own, or global (no tab reaches it): a Text in the editor, a
     * Brush. Another tab's, or shared, is refused. */
    if (owner == UNDO_TAB_SHARED && shared_ok.contains(id->session_uid)) {
      continue; /* shared, and no other tab touched it since this tab's cursor */
    }
    if (owner != tab_uid && owner != UNDO_TAB_DOCUMENT) {
      if (r_reason) {
        *r_reason = fmt::format(fmt::runtime(owner == UNDO_TAB_SHARED ?
                                                 RPT_("'{name}' is shared between tabs") :
                                                 RPT_("'{name}' belongs to another tab")),
                                fmt::arg("name", id->name + 2));
      }
      ok = false;
      break;
    }
  }
  BKE_undo_owner_map_free(live);
  return ok;
}

Set<uint32_t> BKE_undo_tabs_shared_ok(const UndoStack *ustack,
                                      const uint32_t tab_uid,
                                      const UndoStep *target,
                                      const Span<ID *> ids)
{
  Set<uint32_t> ok;
  if (ustack == nullptr || target == nullptr || ids.is_empty()) {
    return ok;
  }
  Map<uint32_t, ID *> watched;
  for (ID *id : ids) {
    if (id != nullptr) {
      watched.add(id->session_uid, id);
    }
  }
  const IdChanges changes = collect_id_changes(ustack, watched);
  const int lo = std::min(step_index(ustack, target),
                          step_index(ustack, BKE_undosys_tab_cursor(const_cast<UndoStack *>(ustack), tab_uid)));
  for (const auto item : watched.items()) {
    const char *why = "";
    if (shared_fate(ustack, tab_uid, lo, changes.lookup_ptr(item.key), false, &why) != SharedFate::Refuse) {
      ok.add(item.key);
    }
  }
  return ok;
}

void BKE_undo_tabs_whole_document_begin()
{
  BLI_assert(!g_partial.active);
  g_partial = PartialState{};
  g_partial.active = true;
  g_partial.whole = true;
  CLOG_DEBUG(&LOG, "whole-document restore armed: every ID re-read");
}

void BKE_undo_tabs_partial_end()
{
  const MemFile &probe = g_partial.probe;
  if (probe.probe_arena || probe.chunks.first() || probe.shared_storage) {
    UndoProfile profile;
    BLO_undo_release_live(&g_partial.probe, g_partial.headers);
    profile.mark("live_release");
  }
  if (g_partial.live_owners != nullptr) {
    BKE_undo_owner_map_free(g_partial.live_owners);
  }
  g_partial = PartialState{};
}

bool BKE_undo_tabs_partial_active()
{
  return g_partial.active;
}

uint32_t BKE_undo_tabs_partial_tab()
{
  return g_partial.active ? g_partial.tab : UNDO_TAB_DOCUMENT;
}

UndoPartialDecision BKE_undo_tabs_partial_decide(const uint32_t session_uid, const bool has_live)
{
  if (!g_partial.active || g_partial.whole) {
    return UndoPartialDecision::Restore;
  }
  /* A shared datablock only this tab changed since the step: the tab's to restore. */
  if (g_partial.restore.contains(session_uid)) {
    return UndoPartialDecision::Restore;
  }
  /* A shared datablock nobody changed since the step: exactly as it is live. */
  if (g_partial.keep.contains(session_uid)) {
    return has_live ? UndoPartialDecision::Keep : UndoPartialDecision::Skip;
  }
  const uint32_t at_step = BKE_undo_owner_map_lookup(g_partial.step_owners, session_uid);
  const uint32_t now = g_partial.live_owners == g_partial.step_owners ?
                           at_step :
                           BKE_undo_owner_map_lookup(g_partial.live_owners, session_uid);
  /* The tab's own datablock, at the step or now: the normal undo paths. */
  if (at_step == g_partial.tab || now == g_partial.tab) {
    return UndoPartialDecision::Restore;
  }
  /* Everything else stays exactly as it is now; what is not live anymore is
   * not brought back on this tab's behalf (a worker lane among them). */
  return has_live ? UndoPartialDecision::Keep : UndoPartialDecision::Skip;
}

void BKE_undo_tabs_partial_note_kept(const short type)
{
  g_partial.kept_types.add(type);
}

bool BKE_undo_tabs_partial_has_kept(const short type)
{
  return g_partial.kept_types.contains(type);
}

#include "undo_tabs_reader.hh"
#include "undo_tabs_proof.hh"

void BKE_undo_tabs_partial_disable_reuse()
{
  g_partial.reuse.dictionary = nullptr;
  g_partial.reuse.ready = false;
  g_partial.reuse.declined = "mode step";
}

void BKE_undo_tabs_partial_decoded(UndoStep *step, const bool success)
{
  if (g_partial.active && !g_partial.whole) {
    undo_tabs::bindings.finish_reader(success, g_partial.reread);
    undo_tabs::bindings.scene = g_partial.tab;
    undo_tabs::bindings.serial = success ? step->mixar_serial : 0;
    g_partial.decoded = success;
    step->mixar_last_reused = g_partial.reuse.reused;
    undo_tabs_record_counts(*step);
  }
}

bool BKE_undo_tabs_partial_source_valid()
{
  return g_partial.decoded && (g_partial.live_owners == g_partial.step_owners ||
                               (g_partial.live_owners->single_scene == g_partial.tab &&
                                g_partial.step_owners->single_scene == g_partial.tab));
}

/** \} */
}  // namespace blender

#include "undo_tabs_history.hh"
#include "undo_tabs_transform.hh"
