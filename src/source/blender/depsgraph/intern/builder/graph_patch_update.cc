/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "graph_patch.hh"
#include "graph_patch_callback.hh"

#include <algorithm>
#include <cstdlib>
#include <string_view>
#include <utility>

#include "BKE_global.hh"
#include "BLI_threads.hh"
#include "BLI_mixar_graph_stats.hh"

#include "BKE_layer.hh"
#include "BKE_main.hh"
#include "BKE_scene.hh"
#include "BKE_undo_profile.hh"
#include "BLI_time.hh"
#include "DNA_ID.h"
#include "DNA_layer_types.h"
#include "DNA_anim_types.h"
#include "DNA_object_types.h"
#include "DNA_sequence_types.h"

#include "DNA_scene_types.h"
#include "DNA_windowmanager_types.h"
#include "WM_stall_monitor.hh"

#include "intern/depsgraph.hh"
#include "intern/node/deg_node_id.hh"
#include "intern/node/deg_node_time.hh"
#include "pipeline_view_layer.h"

namespace blender::deg::patch {
namespace {

bool enabled(const char *key)
{
  const char *value = std::getenv(key);
  return value && STREQ(value, "1");
}

/* Preserve UTF-8 and escape whitespace so the trace stays one record per line. */
std::string field(const std::string &name)
{
  std::string result;
  for (unsigned char c : name) {
    if (c <= 32 || c == '%') {
      constexpr char digits[] = "0123456789ABCDEF";
      result += '%';
      result += digits[c >> 4];
      result += digits[c & 15];
    }
    else
      result += char(c);
  }
  return result.empty() ? "-" : result;
}

/* Only read originals from the just rebuilt graph. A deleted watch address is
 * a lookup key. A signature collision can only prolong a refusal. */
uint64_t signature(Depsgraph &g, const ID *key)
{
  IDNode *node = key ? g.find_id_node(key) : nullptr;
  if (!node)
    return 0;
  uint64_t bits = node->id_orig_session_uid;
  auto mix = [&](uint64_t value) { bits = bits * 1099511628211ULL + value; };
  for (IDProperty *properties : {node->id_orig->properties, node->id_orig->system_properties}) {
    mix(uintptr_t(properties));
    if (properties)
      mix(properties->len);
  }
  mix(node->components.size());
  mix(node->has_base);
  mix(node->is_visible_on_build);
  mix(node->is_collection_fully_expanded);
  mix(g.has_animated_visibility);
  if (node->id_type == ID_OB) {
    const Object &ob = *id_cast<Object *>(node->id_orig);
    mix(ob.mode);
    mix(uintptr_t(ob.parent));
    mix(uintptr_t(ob.data));
    mix(uintptr_t(ob.instance_collection));
    mix(BLI_listbase_count(&ob.modifiers));
    mix(BLI_listbase_count(&ob.constraints));
    mix(uintptr_t(ob.adt ? ob.adt->action : nullptr));
  }
  return bits;
}

const char *unsupported(Depsgraph &graph, Snapshot &s)
{
  Scene &scene = *graph.scene;
  Main &main = *graph.bmain;
  if (scene.set)
    return "set_scene";
  /* New scenes own an empty editor. The probe builds its audio and evaluation nodes with the
   * stock builders, and without strips they depend on nothing outside the scene. */
  if (scene.ed && !scene.ed->seqbase.is_empty())
    return "sequencer";
  auto extra_root = [&](const void *id, const char *reason) {
    s.culprit = static_cast<const ID *>(id)->name;
    return reason;
  };
  if (main.cachefiles.first())
    return extra_root(main.cachefiles.first(), "cache_file");
  if (main.masks.first())
    return extra_root(main.masks.first(), "mask");
  if (main.movieclips.first())
    return extra_root(main.movieclips.first(), "movie_clip");

  return nullptr;
}

}  // namespace

bool update(Depsgraph &g)
{
  const bool oracle = enabled("MIXAR_DEG_VERIFY");
  /* A replay can enable verification after the factory graph was built.
   * Unwitnessed retained operations will fail closed on the first comparison. */
  record_callbacks() = oracle;
  const bool trace = oracle || enabled("MIXAR_DEG_TRACE");
  const double start = BLI_time_now_seconds();
  const char *context = nullptr;
  if (!BLI_thread_is_main())
    context = "worker";
  else if (g.mode != DAG_EVAL_VIEWPORT || g.is_render_pipeline_depsgraph)
    context = "render";
  else if (!g.is_active)
    context = "inactive";
  else if (g.is_evaluating)
    context = "evaluating";
  else if (!g.use_visibility_optimization)
    context = "visibility_mode";
  else if (BKE_scene_get_depsgraph(g.scene, g.view_layer) !=
           reinterpret_cast<blender::Depsgraph *>(&g))
    context = "foreign";
  if (context) {
    if (g.mode == DAG_EVAL_VIEWPORT && graph_stats::watches(g)) {
      graph_stats::full(context);
    }
    if (!trace)
      return false;
    const std::string owner = BLI_thread_is_main() ? field(g.scene->id.name) : "-";
    if (BLI_thread_is_main()) {
      ViewLayerBuilderPipeline builder(reinterpret_cast<blender::Depsgraph *>(&g));
      builder.build();
    }
    fprintf(stderr,
            "MIXAR_DEG result=full reason=%s id=%s detail=- added=0 removed=0 "
            "limit=none capture_ms=0 patch_ms=0 total_ms=%.3f\n",
            context,
            owner.c_str(),
            (BLI_time_now_seconds() - start) * 1000);
    return BLI_thread_is_main();
  }
  Mixar_StallScope scope("depsgraph", "viewport relations");
  const bool force = enabled("MIXAR_DEG_FORCE_FULL") || G.debug_value == 799;
  if (!g.patch_history)
    g.patch_history = std::make_unique<History>();
  History &history = *g.patch_history;
  auto next = std::move(g.patch_spare);
  if (!next)
    next = std::make_unique<Snapshot>();
  next->culprit.clear();
  next->mismatch = "-";
  next->audit_wait_ms = next->cow_ms = next->build_ms = 0;
  next->checked_copies = 0;
  next->restore_ms = next->retire_ms = next->finalize_ms = next->residual_ms = 0;
  const char *seed_reason = nullptr;
  Plan plan;
  const char *reason = force ? "forced" : unsupported(g, *next);
  const bool eligible = !reason;
  bool cached = false, keep = false, captured = false;
  double capture_ms = 0, compare_ms = 0, full_ms = 0, budget_ms = 0;
  int64_t probe_ids = 0;
  double shared_ms = 0;
  if (eligible) {
    /* Both paths require a synchronized layer. Exclude only this shared work. */
    const double sync = BLI_time_now_seconds();
    BKE_view_layer_synced_ensure(*g.bmain, g.scene, g.view_layer);
    shared_ms = (BLI_time_now_seconds() - sync) * 1000;
  }
  const double work_start = start + shared_ms * 0.001;
  bool attempted = false;
  double before_full_ms = 0, seed_ms = 0;
  int64_t captured_ids = 0;
  unsigned opaque_inputs = 0, first_modifier = 0;
  auto note_owner = [&](const Row &row) {
    opaque_inputs = row.opaque_inputs;
    first_modifier = row.first_modifier;
  };
  const bool reader = g.time_source && g.time_source->layer.reader;
  const bool previous = bool(g.patch_snapshot);
  const bool initial = !history.window.opened;
  const char *policy = "none";
  auto attempt = [&]() -> const char * {
    attempted = true;
    budget_ms = history.window.allowance(history.limit.full_ms, previous, oracle, policy);
    /* Reader work has an independent break-even limit. Earlier unrelated
     * rebuilds cannot starve it or prevent attaching a fresh baseline. */
    if (!oracle && (reader || (!previous && initial))) {
      /* A cold seed includes attachment to a fully built graph. The
       * comparison-only budget would strand a large residual graph. */
      policy = reader ? "reader" : "seed";
      budget_ms = std::max(10.0, history.limit.full_ms);
    }
    if (STREQ(policy, "backoff") && budget_ms < 0.1)
      return "backoff";
    next->deadline = oracle ? 0 : work_start + (full_ms + budget_ms) * 0.001;
    const double begin = BLI_time_now_seconds();
    const char *error = g.patch_snapshot ? capture_with_audit(g, *next) : capture(g, *next);
    capture_ms = (BLI_time_now_seconds() - begin) * 1000;
    probe_ids = next->probe ? next->probe->id_nodes.size() : 0;
    captured = !error;
    if (captured)
      captured_ids = next->rows.size();
    return error;
  };

  if (eligible && g.patch_snapshot) {
    reason = preflight(g);
    if (!reason && reader) {
      /* Only fixed roots must survive. Retired addresses are lookup keys. */
      const Snapshot &old = *g.patch_snapshot;
      for (int base : old.residual_bases) {
        const Row &row = old.rows[old.base_rows[base]];
        if (row.shape.variable() || row.shape.unit || row.shape.retire)
          continue;
        Base *live = BKE_view_layer_base_find(g.view_layer, reinterpret_cast<Object *>(row.id));
        if (!live || live->object->id.session_uid != row.shape.uid) {
          reason = "residual_base";
          note_owner(row);
          next->culprit = row.node->name;
          next->mismatch = live ? "session_uid" : "missing";
          break;
        }
      }
    }
    if (!reason) {
      reason = attempt();
      if (!reason) {
        const double begin = BLI_time_now_seconds();
        reason = prepare(g, *next, plan);
        if (!reason && next->expired())
          reason = "budget";
        compare_ms = (BLI_time_now_seconds() - begin) * 1000;
        if (reason && plan.culprit) {
          const Row &row = *plan.culprit;
          note_owner(row);
          next->culprit = row.node ? row.node->name : row.id->name;
          if (STREQ(reason, "root_added") || STREQ(reason, "root_removed")) {
            next->mismatch = row.shape.locked ? "locked" :
                             row.shape.kind == Kind::Opaque ? "opaque" : "root";
          }
          if (STREQ(reason, "identity")) {
            /* This pair matched by address. Distinguish allocator reuse
             * from losing eligibility for the direct object grammar. */
            const Shape &current = next->find(row.id)->shape;
            if (current.uid != row.shape.uid)
              next->mismatch = "session_uid";
            else if (row.shape.kind == Kind::Object && current.kind == Kind::Opaque)
              next->mismatch = "object_to_opaque";
            else if (row.shape.kind == Kind::Opaque && current.kind == Kind::Object)
              next->mismatch = "opaque_to_object";
            else
              next->mismatch = "row_kind";
          }
        }
      }
    }
  }
  else if (eligible)
    reason = "baseline";

  double patch_ms = 0;
  if (reason) {
    if (!captured)
      next->probe.reset();
    if (g.patch_snapshot)
      g.patch_spare = std::move(g.patch_snapshot);
    UndoProfile build_profile(trace);
    const double begin = BLI_time_now_seconds();
    before_full_ms = (begin - work_start) * 1000;
    ViewLayerBuilderPipeline builder(reinterpret_cast<blender::Depsgraph *>(&g));
    builder.build();
    full_ms = (BLI_time_now_seconds() - begin) * 1000;
    build_profile.mark("graph_full");
    const double seed_start = BLI_time_now_seconds();
    if (eligible) {
      if (!oracle && g.patch_visibility_cycle && g.has_animated_visibility) {
        /* This exact graph cannot pass preflight on its next update.
         * Retry seeding as soon as a full build clears either condition. */
        policy = "visibility_cycle";
        seed_reason = "visibility_cycle";
        history.reason = nullptr;
      }
      /* An incomplete blocker signature is only a temporary negative cache. */
      else if (!reader && !previous && !oracle && history.reason && history.timeout_cooldown-- > 0 &&
               history.limit.reuse(g.operations.size(),
                                   history.layer == g.view_layer,
                                   history.signature == signature(g, history.watch)))
      {
        cached = true;
        policy = "cached";
        reason = history.reason;
        next->culprit = history.name;
      }
      else {
        const bool resized = attempted && history.limit.changed(g.operations.size());
        history.reason = nullptr;
        history.limit = {g.operations.size(), full_ms};
        if (!attempted && previous && !oracle && !STREQ(reason, "residual_base")) {
          /* A preflight refusal has no usable capture. Do not pay for a
           * second traversal in this update. */
          policy = "preflight";
        }
        else if (!attempted) {
          /* Seeding clears the scratch snapshot. Preserve a preflight
           * refusal even when the new full graph seeds successfully. */
          const char *detail = next->mismatch;
          std::string owner = next->culprit;
          if (const char *error = attempt())
            reason = error;
          else if (STREQ(reason, "residual_base")) {
            next->mismatch = detail;
            next->culprit = std::move(owner);
          }
        }
        else {
          /* A completed capture remains usable even if preparation timed out.
           * Charge attachment separately from the abandoned comparison. */
          if (!oracle) {
            const double attach_ms = captured ? full_ms - capture_ms : full_ms * .2;
            next->deadline = BLI_time_now_seconds() + std::max(10.0, attach_ms) * .001;
          }
          if (!reader && !captured && ELEM(std::string_view(reason), "budget", "backoff")) {
            const double retry = BLI_time_now_seconds();
            seed_reason = capture(g, *next);
            capture_ms += (BLI_time_now_seconds() - retry) * 1000;
            captured = !seed_reason;
            probe_ids = next->probe ? next->probe->id_nodes.size() : 0;
            captured_ids = captured ? next->rows.size() : 0;
          }
        }
        if (captured) {
          const double check_start = BLI_time_now_seconds();
          seed_reason = attach(g, *next);
          if (seed_reason) {
            if (STREQ(reason, "baseline"))
              reason = seed_reason;
          }
          else
            keep = true;
          compare_ms += (BLI_time_now_seconds() - check_start) * 1000;
        }
        const char *failure = seed_reason ? seed_reason : reason;
        if (attempted && !reader && !keep && !STREQ(policy, "backoff") && !(resized && STREQ(failure, "budget"))) {
          if (STREQ(failure, "budget") && !next->blocker && next->first_complex)
            next->blame(next->first_complex);
          history.reason = failure;
          history.timeout_cooldown = 9;
          history.layer = g.view_layer;
          history.watch = next->blocker ? next->blocker : &g.scene->id;
          history.signature = signature(g, history.watch);
          history.name = next->culprit;
        }
      }
    }
    seed_ms = (BLI_time_now_seconds() - seed_start) * 1000;
  }
  else {
    patch_ms = (BLI_time_now_seconds() - start) * 1000;
    if (oracle && !verify(g, *next, plan, patch_ms)) {
      reason = "mismatch";
      /* The adopted reference owns different nodes. Don't retain a single
       * pointer from the rejected plan or its dynamic visibility state. */
      const char *detail = next->mismatch;
      std::string blame = next->culprit;
      next = std::make_unique<Snapshot>();
      seed_reason = capture(g, *next);
      if (!seed_reason)
        seed_reason = attach(g, *next);
      keep = !seed_reason;
      next->culprit = std::move(blame);
      next->mismatch = detail;
    }
    else {
      if (!oracle) {
        apply(g, *next, plan);
        patch_ms = (BLI_time_now_seconds() - start) * 1000;
      }
      g.patch_spare = std::move(g.patch_snapshot);
      keep = true;
    }
  }
  if (reason && graph_stats::watches(g))
    graph_stats::full(reason);
  const double release = BLI_time_now_seconds();
  next->probe.reset();
  /* Release the pre-undo spare and its high-water storage. */
  if (reader)
    g.patch_spare.reset();
  const double end = BLI_time_now_seconds();
  const double release_ms = (end - release) * 1000;
  patch_ms += release_ms;
  const double refusal_ms = full_ms ? std::max(0.0, (end - work_start) * 1000 - full_ms) : 0;
  const bool opening = initial && attempted;
  history.window.opened |= attempted;
  history.window.certified_ms = keep ? capture_ms + compare_ms : 0;
  if (!oracle && !reader)
    history.window.record(full_ms && !(opening && keep) && eligible ? refusal_ms / full_ms : 0);
  if (trace) {
    int windows = 0;
    for (const wmWindowManager &wm : g.bmain->wm)
      for (const wmWindow &win : wm.windows)
        windows += win.scene == g.scene;
    const std::string id = !reason ? "-" :
                                     (next->culprit.empty() ? g.scene->id.name : next->culprit);

    fprintf(stderr,
            "MIXAR_DEG result=%s reason=%s id=%s detail=%s added=%lld removed=%lld "
            "replaced=%d noop=%d modes=%d cow_ms=%.3f build_ms=%.3f seed_reason=%s "
            "retire_ms=%.3f restore_ms=%.3f finalize_ms=%.3f residual_ms=%.3f "
            "release_ms=%.3f operations=%lld seeded=%d limit=%s opening_ms=%.3f "
            "opening_capture_ms=%.3f captured_ids=%lld "
            "capture_ns_per_id=%.1f audit_wait_ms=%.3f cow_walks=%lld "
            "capture_ms=%.3f compare_ms=%.3f probe_ids=%lld cached=%d budget_ms=%.3f "
            "before_full_ms=%.3f seed_ms=%.3f refusal_ms=%.3f full_ms=%.3f sync_ms=%.3f "
            "patch_ms=%.3f total_ms=%.3f scene_uid=%u layer_name=%s graph=%p reader=%d "
            "global_main=%d saved_main=%d scene_windows=%d scene_name=%s "
            "animated_stacks=%lld sealed_shading=%d opaque_inputs=%u first_modifier=%u "
            "stock_group_users=%d unit_added=%lld unit_removed=%lld certificate_payload=%zu\n",
            reason ? "full" : "patch",
            reason ? reason : "ok",
            field(id).c_str(),
            next->mismatch,
            static_cast<long long>(plan.added.size()),
            static_cast<long long>(plan.removed.size()),
            plan.replacements,
            int(!reason && plan.empty()),
            plan.mode_changes,
            next->cow_ms,
            next->build_ms,
            seed_reason ? seed_reason : "-",
            next->retire_ms,
            next->restore_ms,
            next->finalize_ms,
            next->residual_ms,
            release_ms,
            static_cast<long long>(g.operations.size()),
            int(keep),
            policy,
            opening ? capture_ms + compare_ms : 0,
            opening ? capture_ms : 0,
            static_cast<long long>(captured_ids),
            captured_ids ? capture_ms * 1e6 / captured_ids : 0,
            next->audit_wait_ms,
            static_cast<long long>(next->checked_copies),
            capture_ms,
            compare_ms,
            static_cast<long long>(probe_ids),
            int(cached),
            budget_ms,
            before_full_ms,
            seed_ms,
            refusal_ms,
            full_ms,
            shared_ms,
            reason ? 0.0 : patch_ms,
            (end - start) * 1000,
            unsigned(g.scene->id.session_uid), field(g.view_layer->name).c_str(),
            static_cast<void *>(&g), int(reader),
            int(g.bmain == G_MAIN), int(g.bmain->filepath[0] != 0), windows,
            field(g.scene->id.name).c_str(),
            captured ? static_cast<long long>(next->animated_stacks.size()) : 0LL,
            captured ? next->sealed_shading : 0, opaque_inputs, first_modifier,
            captured ? next->stock_group_users : 0,
            reason ? 0LL : static_cast<long long>(plan.arriving.size()),
            reason ? 0LL : static_cast<long long>(plan.departing.size()), next->certificate.payload());
  }
  if (keep) {
    /* Original FCurves are borrowed only until the callbacks have been bound. */
    next->bindings.clear();
    next->dynamic.verify = oracle;
    next->dynamic.trace = trace;
    next->operations = g.operations.size();
    g.patch_snapshot = std::move(next);
  }
  else if (!g.patch_spare && !reader)
    g.patch_spare = std::move(next);
  return true;
}

}  // namespace blender::deg::patch
