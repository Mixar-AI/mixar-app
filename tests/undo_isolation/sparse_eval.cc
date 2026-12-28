/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
/* Run with python3 tests/undo_isolation/test_sparse_eval.py [--sanitize]. */
#include "sparse_eval_stubs.hh"
#include <random>
#include <thread>

using namespace blender::deg;

namespace {
void option(const char *key, bool on)
{
#ifdef _WIN32
  _putenv_s(key, on ? "1" : "0");
#else
  setenv(key, on ? "1" : "0", 1);
#endif
}

struct Graph {
  Depsgraph g;
  std::vector<IDNode> ids;
  std::vector<ComponentNode> components;
  std::vector<OperationNode> ops;
  std::deque<Relation> edges;
  std::vector<std::pair<int, int>> trace;
  DepsgraphEvalState state{};
  TaskPool pool{&state};

  Graph(int count, int width = 1) : ids(count / width), components(count), ops(count)
  {
    for (int i = 0; i < count; ++i) {
      IDNode &id = ids[i / width];
      if (i % width == 0) {
        id.mixar_order = i / width;
        g.id_nodes.append(&id);
      }
      auto &c = components[i];
      auto &o = ops[i];
      id.components.append(&c);
      c.owner = &id;
      c.operations.append(&o);
      o.owner = &c;
      o.evaluate = [this, i](blender::Depsgraph *) { trace.emplace_back(int(state.stage), i); };
      g.operations.append(&o);
    }
    state.graph = &g;
  }
  void link(int i, int j, int flag = 0)
  {
    auto &e = edges.emplace_back(&ops[i], &ops[j], flag);
    ops[i].outlinks.append(&e);
    ops[j].inlinks.append(&e);
  }
  void tag(int i, bool user = true)
  {
    ops[i].flag |= DEPSOP_FLAG_NEEDS_UPDATE | DEPSOP_FLAG_DIRECTLY_MODIFIED |
                   (user ? int(DEPSOP_FLAG_USER_MODIFIED) : 0);
    g.entry_tags.append(&ops[i]);
  }
  void update(bool dynamic = false, int reveal = -1, bool inject = false)
  {
    trace.clear();
    pool.pushed = 0;
    state.need_update_pending_parents = true;
    state.need_single_thread_pass = false;
    auto &work = g.time.work;
    deg_graph_flush_updates(&g);
    if (g.scene) {
      g.is_evaluating = true;
      sparse::update_scene(&g, &ids[0]);
      g.is_evaluating = false;
    }
    initialize_execution(&state, &g);
    if (inject)
      work.copies.clear();
    evaluate_graph_threaded_stage(&state, &pool, EvaluationStage::COPY_ON_EVAL);
    if (dynamic) {
      state.need_update_pending_parents = true;
      evaluate_graph_threaded_stage(&state, &pool, EvaluationStage::DYNAMIC_VISIBILITY);
      if (reveal >= 0) {
        components[reveal].affects_visible_id = true;
        if (!work.full)
          work.wake();
      }
      state.need_update_pending_parents = true;
    }
    evaluate_graph_threaded_stage(&state, &pool, EvaluationStage::THREADED_EVALUATION);
    evaluate_graph_single_threaded_if_needed(&state);
    finish_work(&state);
    deg_graph_clear_tags(&g);
    blender::DEG_ids_clear_recalc(reinterpret_cast<blender::Depsgraph *>(&g), false);
  }
};

#include "sparse_dense_test.hh"
void document_revision()
{
  Graph x(3);
  auto &g = x.g;
  auto *dg = reinterpret_cast<blender::Depsgraph *>(&g);
  g.id_type_updated[0] = 1;
  assert(!g.document_updated);
  x.ids[0].id_orig->tag = blender::ID_TAG_RUNTIME;
  x.tag(0);
  deg_graph_flush_updates(&g);
  assert(!g.document_updated);
  x.tag(1);
  deg_graph_flush_updates(&g);
  assert(g.document_updated);
  blender::DEG_ids_clear_recalc(dg, true);
  assert(!g.document_updated);
  blender::DEG_ids_restore_recalc(dg);
  assert(g.document_updated);
  blender::DEG_ids_clear_recalc(dg, false);
  assert(!g.document_updated);
}

void empty_patch(bool reseed)
{
  Graph x(3);
  auto &g = x.g;
  x.link(0, 1);
  x.components[0].affects_visible_id = false;
  x.components[1].affects_visible_id = false;
  x.tag(0);
  x.update();
  assert(g.time.work.parked.size() == 2);
  for (auto &component : x.components) {
    component.affects_visible_id = true;
  }
  g.need_update_nodes_visibility = true;
  g.time.work.reseed = reseed;
  struct {void validate_copies() {}} nodes;
  struct {double cow_ms;} now;
#include "empty_patch.inc"
  assert(!g.need_update_nodes_visibility && now.cow_ms >= 0);
  assert(g.time.work.reseed == reseed);
  x.tag(2);
  x.update();
  assert(g.time.work.parked.empty());
  assert(x.trace.size() == 3);
  auto parent = std::find(x.trace.begin(), x.trace.end(), std::pair{2, 0});
  auto child = std::find(x.trace.begin(), x.trace.end(), std::pair{2, 1});
  assert(parent < child && child != x.trace.end());
}

void edge_cases()
{
  Graph x(12);
  x.components[0].type = NodeType::COPY_ON_EVAL;
  x.components[0].affects_visible_id = false;
  x.ops[1].flag = DEPSOP_FLAG_AFFECTS_VISIBILITY;
  x.ops[2].evaluate = nullptr;
  x.ids[4].object.type = OB_MBALL;
  x.components[6].affects_visible_id = false;
  x.ops[6].flag = DEPSOP_FLAG_MUTE;
  for (int i = 0; i < 6; ++i)
    x.link(i, i + 1);
  x.link(3, 1, RELATION_FLAG_CYCLIC);
  x.link(3, 7, RELATION_FLAG_NO_FLUSH);
  x.link(3, 8, RELATION_FLAG_FLUSH_USER_EDIT_ONLY);
  x.tag(0, false);
  x.update(true);
  assert((x.trace == std::vector<std::pair<int, int>>{{0, 0}, {1, 1}, {2, 3}, {3, 4}, {3, 5}}));
  assert(x.g.time.work.parked.size() == 1);
  assert(x.ops[2].flag == 0);
  x.tag(9);
  x.update(true, 6);
  assert(x.trace.size() == 2 && x.ops[6].flag == DEPSOP_FLAG_MUTE);
  x.tag(3);
  x.update();
  assert(std::count(x.trace.begin(), x.trace.end(), std::pair{2, 8}) == 1);
  x.tag(10);
  x.pool.cancel = true;
  x.update();
  assert(x.trace.empty() && x.g.time.work.dirty.size() == 1);
  x.pool.cancel = false;
  x.tag(9);
  x.update();
  assert(x.trace.size() == 2);
  x.components[11].affects_visible_id = false;
  x.tag(11);
  x.update();
  x.tag(11);
  x.update();
  x.g.time.work.topology_changed();
  x.components[11].affects_visible_id = true;
  x.tag(9);
  x.update();
  assert(x.trace.size() == 2);
  option("MIXAR_DEG_EVAL_VERIFY", true);
  x.tag(0);
  x.update(true);
  assert(!x.g.time.work.full);
  x.tag(0);
  x.update(true, -1, true);
  assert(x.g.time.work.full && x.trace.front() == std::make_pair(0, 0));
  option("MIXAR_DEG_EVAL_VERIFY", false);
}

void groups()
{
  Graph g(8, 4);
  g.components[0].type = NodeType::BONE;
  g.components[1].type = NodeType::EVAL_POSE;
  for (int i : {3, 5, 7}) {
    g.components[i].operations.clear();
    g.ops[i].owner = &g.components[i - 1];
    g.ops[i].owner->operations.append(&g.ops[i]);
  }
  g.components[4].type = NodeType::PARTICLE_SYSTEM;
  g.ops[7].opcode = OperationCode::VISIBILITY;
  for (int i : {0, 2, 4, 6})
    g.tag(i);
  g.update();
  std::sort(g.trace.begin(), g.trace.end());
  assert((g.trace ==
          std::vector<std::pair<int, int>>{{2, 0}, {2, 1}, {2, 2}, {2, 3}, {2, 4}, {2, 6}}));
}

void differential()
{
  Graph a(400), b(400);
  std::mt19937 rng(72);
  for (int i = 0; i < 400; ++i) {
    for (Graph *g : {&a, &b}) {
      if (i % 11 == 0)
        g->ops[i].evaluate = nullptr;
      if (i % 17 == 0)
        g->ids[i].object.type = OB_MBALL;
      if (i % 13 == 0)
        g->components[i].affects_visible_id = false;
    }
    for (int j = 0; j < 3 && i; ++j) {
      int from = rng() % i, flags = rng() % 3 == 0 ? RELATION_FLAG_NO_FLUSH : 0;
      for (Graph *g : {&a, &b})
        g->link(from, i, flags);
    }
  }
  for (int step = 0; step < 300; ++step) {
    int tag = rng() % 400;
    for (Graph *g : {&a, &b}) {
      option("MIXAR_DEG_EVAL_FULL", g == &a);
      g->tag(tag);
      g->update(step % 7 == 0, step % 7 == 0 ? (step / 7 * 13) % 400 : -1);
      std::vector<int> order(400, -1);
      int pos = 0;
      for (auto [stage, index] : g->trace) {
        assert(order[index] == -1);
        order[index] = pos++;
      }
      for (auto &e : g->edges) {
        int i = order[e.from - g->ops.data()], j = order[e.to - g->ops.data()];
        assert(i < 0 || j < 0 || i < j);
      }
      std::sort(g->trace.begin(), g->trace.end());
    }
    assert(a.trace == b.trace);
    for (int i = 0; i < 400; ++i)
      assert(a.ops[i].flag == b.ops[i].flag);
  }
}

void scene_visibility_root()
{
  /* View layer -> base entry -> base flags -> exit -> object visibility.
   * Losing the last path requires a fresh operation. A visibility flush only
   * ORs the bit and cannot clear it on a retained view layer. */
  Graph x(5), fresh(1);
  for (int i = 0; i < 4; ++i)
    x.link(i, i + 1);
  x.ops[4].flag |= DEPSOP_FLAG_AFFECTS_VISIBILITY;
  deg_graph_flush_visibility_flags(&x.g);
  assert(x.ops[0].flag & DEPSOP_FLAG_AFFECTS_VISIBILITY);
  x.ops[0].outlinks.clear();
  x.ops[1].inlinks.clear();
  deg_graph_flush_visibility_flags(&x.g);
  deg_graph_flush_visibility_flags(&fresh.g);
  assert((x.ops[0].flag ^ fresh.ops[0].flag) & DEPSOP_FLAG_AFFECTS_VISIBILITY);
}

void patched_visibility()
{
  Graph x(12);
  auto &g = x.g;
  x.link(0, 1);
  x.ids[0].is_visible_on_build = false;
  deg_graph_flush_visibility_flags(&g);
  assert(x.components[0].affects_visible_id);
  g.is_evaluating = g.use_visibility_optimization = true;
  g.patch_snapshot = std::make_unique<patch::Snapshot>();
  auto &state = g.patch_snapshot->dynamic;
  state.armed = state.verify = true;
  auto *dg = reinterpret_cast<blender::Depsgraph *>(&g);
  auto flush = [&](bool expected) {
    assert(state.changed.size() == 1 && g.time.work.visibility_changed);
    deg_graph_flush_visibility_flags_if_needed(&g);
    assert(g.patch_snapshot && state.armed && state.changed.is_empty());
    assert(!g.need_update_nodes_visibility && !g.time.work.visibility_changed);
    assert(x.components[0].affects_visible_id == expected);
    assert(x.components[0].possibly_affects_visible_id);
  };
  auto &object = x.ids[1].object;
  deg_evaluate_object_node_visibility(dg, &x.ids[1]);
  flush(false);
  object.base_flag = BASE_ENABLED_VIEWPORT;
  deg_evaluate_object_node_visibility(dg, &x.ids[1]);
  flush(true);
  object.modifiers.append({});
  deg_evaluate_object_modifiers_mode_node_visibility(dg, &x.ids[1]);
  flush(false);
  object.modifiers.front().mode = eModifierMode_Realtime;
  deg_evaluate_object_modifiers_mode_node_visibility(dg, &x.ids[1]);
  flush(true);
}

void visibility_and_recalc()
{
  Graph x(32);
  auto &g = x.g;
  auto &work = g.time.work;
  auto *dg = reinterpret_cast<blender::Depsgraph *>(&g);
  x.link(0, 1);
  x.link(2, 3, RELATION_NO_VISIBILITY_CHANGE);
  x.ids[0].is_visible_on_build = x.ids[2].is_visible_on_build = false;
  x.ops[1].flag = DEPSOP_FLAG_AFFECTS_VISIBILITY;
  deg_graph_flush_visibility_flags(&g);
  assert(x.ops[0].flag & DEPSOP_FLAG_AFFECTS_VISIBILITY);
  assert(x.components[0].affects_visible_id && !x.components[2].affects_visible_id);
  g.is_evaluating = true;
  x.ops[1].flag |= DEPSOP_FLAG_MUTE;
  work.visibility_changed = true;
  deg_graph_flush_visibility_flags_if_needed(&g);
  assert(!x.components[0].affects_visible_id && work.visibility_stable);
  g.need_update_nodes_visibility = true;
  work.verify = true;
  deg_graph_flush_visibility_flags_if_needed(&g);
  assert(!work.full);
  work.verify = false;
  assert(!g.need_update_nodes_visibility);
  x.ops[1].flag &= ~DEPSOP_FLAG_MUTE;
  work.visibility_changed = true;
  deg_graph_flush_visibility_flags_if_needed(&g);
  assert(x.components[0].affects_visible_id);
  g.is_evaluating = false;
  blender::DEG_ids_clear_recalc(dg, false);
  auto mark = [&](int i) {
    x.ids[i].object.recalc = 1;
    x.ids[i].is_cow_explicitly_tagged = true;
    x.components[i].is_user_modified = true;
    work.touch(&x.ids[i]);
  };
  mark(12);
  mark(4);
  mark(12);
  finish_work(&x.state);
  assert(work.indexed && work.recalc.size() == 2);
  blender::DEGIDIterData data{dg, true, 0, 0};
  blender::BLI_Iterator it;
  blender::DEG_iterator_ids_begin(&it, &data);
  assert(it.current == x.ids[4].id_cow);
  mark(7);
  blender::DEG_iterator_ids_next(&it);
  assert(it.current == x.ids[7].id_cow);
  blender::DEG_iterator_ids_next(&it);
  assert(it.current == x.ids[12].id_cow);
  blender::DEG_iterator_ids_next(&it);
  assert(!it.valid);
  g.id_type_updated[0] = 1;
  blender::DEG_ids_clear_recalc(dg, true);
  assert(!x.ids[7].object.recalc && !x.components[7].is_user_modified);
  mark(11);
  blender::DEG_ids_restore_recalc(dg);
  assert(x.ids[7].object.recalc && g.id_type_updated[0] && x.ids[11].object.recalc);
  blender::DEG_ids_clear_recalc(dg, false);
  assert(!x.ids[11].object.recalc && !x.ids[7].is_cow_explicitly_tagged);
  blender::bNodeTree tree;
  x.ids[8].object.tree = &tree;
  tree.id.recalc = blender::ID_RECALC_NTREE_OUTPUT;
  g.id_type_updated[blender::ID_NT] = 1;
  blender::DEG_ids_clear_recalc(dg, false);
  assert(!tree.id.recalc);
  graph_count = 2;
  x.ids[19].object.recalc = 1;
  blender::DEG_ids_clear_recalc(dg, false);
  assert(!x.ids[19].object.recalc);
  graph_count = 1;
}

void parallel_release()
{
  Graph graph(10);
  graph.state.stage = EvaluationStage::THREADED_EVALUATION;
  for (int i = 0; i < 8; ++i) {
    graph.link(i, 8);
    graph.link(i, 9, RELATION_FLAG_CYCLIC);
  }
  graph.link(8, 9);
  graph.ops[8].evaluate = nullptr;
  for (int trial = 0; trial < 32; ++trial) {
    for (auto &op : graph.ops)
      op.flag = DEPSOP_FLAG_NEEDS_UPDATE;
    for (auto &op : graph.ops)
      calculate_pending_parents_for_node(&graph.state, &op);
    std::atomic<int> scheduled{0};
    std::vector<std::thread> workers;
    for (int i = 0; i < 8; ++i) {
      workers.emplace_back([&, i] {
        schedule_children(&graph.state, &graph.ops[i], [&](OperationNode *op) {
          assert(op == &graph.ops[9]);
          ++scheduled;
        });
      });
    }
    for (auto &worker : workers)
      worker.join();
    assert(scheduled == 1 && graph.ops[8].flag == 0);
  }
}

#include "sparse_layer_test.hh"

void trace_owners()
{
  Graph x(6, 2);
  x.state.evaluated_ids = std::make_unique<DepsgraphEvalState::EvaluatedIDs>();
  // The second worker already saw one owner. Count it only once.
  x.state.evaluated_ids->back().add(&x.ids[0]);
  x.tag(0);
  x.tag(1);
  x.tag(2);
  x.update();
  assert(x.trace.size() == 3);
}

void benchmark()
{
  constexpr int count = 240000;
  Graph x(count, 8);
  x.ops[0].opcode = OperationCode::VIEW_LAYER_EVAL;
  for (int i = 0; i < count; i += 8) {
    for (int j = 1; j < 8; ++j)
      x.link(i + j - 1, i + j);
    if (i) {
      x.link(0, i + 5);
      x.ops[i + 5].opcode = OperationCode::OBJECT_BASE_FLAGS;
      x.ops[i + 6].opcode = OperationCode::VISIBILITY;
      x.ops[i + 7].opcode = OperationCode::SYNCHRONIZE_TO_ORIGINAL;
    }
  }
  for (bool dense : {false, true}) {
    for (bool full : {true, false}) {
      option("MIXAR_DEG_EVAL_FULL", full);
      std::vector<double> times;
      for (int i = 0; i < 22; ++i) {
        x.tag(dense ? 0 : ((i + 1) * 997 % 30000) * 8);
        auto t = std::chrono::steady_clock::now();
        x.update();
        double ms = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - t)
                        .count();
        assert(x.trace.size() == (dense ? 90005 : 8));
        if (i)
          times.push_back(ms);
      }
      std::sort(times.begin(), times.end());
      printf("ops=%d path=%s callbacks=%zu tasks=%d median_ms=%.6f\n",
             count,
             full ? "full" : "sparse",
             x.trace.size(),
             x.pool.pushed,
             times[times.size() / 2]);
      if (dense && !full)
        assert(x.pool.pushed < 300);
    }
  }
}
}  // namespace

int main()
{
  document_revision();
  dense_reader();
  trace_owners();
  empty_patch(false);
  empty_patch(true);
  edge_cases();
  groups();
  differential();
  parallel_release();
  visibility_and_recalc();
  scene_visibility_root();
  patched_visibility();
  benchmark();
  layer_test();
}
