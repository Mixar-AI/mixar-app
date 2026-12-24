/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "BLI_mixar_draw_retain.hh"

#include <cassert>
#include <iostream>
#include <span>
#include <thread>

using namespace blender::draw_retain;

namespace draw_retain = blender::draw_retain;
using uint = unsigned int;
template<typename T> using MutableSpan = std::span<T>;
using GPUPrimType = int;
constexpr int GPU_PRIM_NONE = 0;
#define BLI_assert assert
#define UNUSED_VARS_NDEBUG(x) ((void)(x))

struct Batch {
  int prim_type = 1, reads = 0, vertices = 42;
  int *verts[2] = {};
  int *elem = nullptr;
};

struct DrawGroup {
  uint start = 0, len = 2, next = 0, front_facing_len = 1;
  int vertex_len = 0, vertex_first = 0, base_index = 0;
  int total_counter = 1, front_facing_counter = 1, back_facing_counter = 1;
  struct {
    Batch *gpu_batch = nullptr;
    int vertex_len = 0, vertex_first = -1, expand_prim_type = GPU_PRIM_NONE, expand_prim_len = 1;
  } desc;
};

struct Buffer : std::vector<DrawGroup> {
  int uploads = 0;
  void push_update()
  {
    ++uploads;
  }
};

struct IndexRange {
  int first, length;
  int start() const
  {
    return first;
  }
  int size() const
  {
    return length;
  }
};

static IndexRange GPU_batch_draw_expanded_parameter_get(int, int, int len, int first, int stride)
{
  return {first * stride, len * stride};
}

static void GPU_batch_draw_parameter_get(Batch *b, int *len, int *first, int *base, int *instances)
{
  b->reads++;
  *len = b->vertices;
  *first = 3;
  *base = 4;
  *instances = 1;
}

static void check_groups()
{
  Batch batch_data;
  Buffer group_buf_, prototype_buf_;
  const uint group_count_ = 30000;
  uint resource_id_count_ = 0;
  bool parameters_ready_ = false;
  group_buf_.resize(group_count_);
  for (auto &group : group_buf_) {
    group.desc.gpu_batch = &batch_data;
  }
  group_buf_.back().desc.expand_prim_type = 1;
  group_buf_.back().desc.expand_prim_len = 2;
  auto prepare = [&]() {
#include "prepare_groups.inc"
  };

  prepare();
  assert(batch_data.reads == 30000 && prototype_buf_.uploads == 1);
  {
    ReplayScope hit(true);
    prepare();
    assert(batch_data.reads == 30000 && prototype_buf_.uploads == 1);
    assert(group_buf_.uploads == 2 && resource_id_count_ == 60000);
    assert(group_buf_.front().vertex_len == 42 && group_buf_.back().vertex_len == 84);
    assert(group_buf_.back().start == 59998 && group_buf_.back().total_counter == 0);
    assert(group_buf_.back().vertex_first == 6 && group_buf_.back().base_index == -1);
    parameters_ready_ = false;
    batch_data.vertices = 66;
    prepare();
    assert(group_buf_.back().vertex_len == 132 && batch_data.reads == 60000);
  }
  prepare();
  assert(batch_data.reads == 90000 && prototype_buf_.uploads == 3 && group_buf_.uploads == 4);
}

int main()
{
  check_groups();
  assert(parse(nullptr) == Mode::On);
  assert(parse("1") == Mode::On);
  assert(parse("0") == Mode::Off);
  assert(parse("verify") == Mode::Verify);
  for (const char *value : {"", "yes", "01", "verify1", "VERIFY"}) {
    assert(parse(value) == Mode::Off);
  }

  Slot left, right;
  int graph, replacement;
  Key frame;
  assert(left.decide(Reason::Hit, frame) == Reason::Graph);
  frame.graph = &graph;
  frame.evaluation = 1;
  assert(left.decide(Reason::Hit, frame) == Reason::Graph);
  frame.add(1u, true, 3.0f);
  assert(left.decide(Reason::Hit, frame) == Reason::Cold);
  left.saved = frame;
  left.valid = true;
  assert(left.decide(Reason::Hit, frame) == Reason::Hit);
  assert(right.decide(Reason::Hit, frame) == Reason::Cold);
  for (int i = 1; i < int(Reason::Count); ++i) {
    assert(left.decide(Reason(i), frame) == Reason(i));
  }
  Key changed = frame;
  changed.graph = &replacement;
  assert(left.decide(Reason::Hit, changed) == Reason::Graph);
  changed = frame;
  ++changed.evaluation;
  assert(left.decide(Reason::Hit, changed) == Reason::Graph);
  for (size_t i = 0; i < frame.settings.size(); ++i) {
    changed = frame;
    changed.settings[i] ^= 1;
    assert(left.decide(Reason::Hit, changed) == Reason::Settings);
  }

  right = left;
  auto invalidate = [&](std::atomic<uint64_t> &epoch, Reason reason) {
    const Epochs before;
    std::thread worker([&]() { ++epoch; });
    worker.join();
    frame.epochs = Epochs{};
    assert(before.changed(frame.epochs) == reason);
    assert(left.decide(Reason::Hit, frame) == reason);
    assert(right.decide(Reason::Hit, frame) == reason);
    left.saved = frame;
    assert(left.decide(Reason::Hit, frame) == Reason::Hit);
    assert(right.decide(Reason::Hit, frame) == reason);
    right.saved = frame;
  };
  invalidate(batch, Reason::Batch);
  invalidate(mutation, Reason::Mutation);
  invalidate(relations, Reason::Relations);
  invalidate(contexts, Reason::Context);
  invalidate(forced, Reason::Forced);

  assert(!replay);
  {
    ReplayScope submitting(true);
    assert(replay);
    {
      ReplayScope nested(false);
      assert(!replay);
    }
    assert(replay);
    std::thread worker([] { assert(!replay); });
    worker.join();
  }
  assert(!replay);

  Signature original;
  struct {
    int uuid = 1, group_first = 0;
  } command;
  DrawGroup group;
  Batch buffers;
  group.desc.gpu_batch = &buffers;
  auto record = [&]() {
    Signature signature;
    signature.record_draw(&command, command, group, 7);
    return signature;
  };
  const Signature bound = record();
  buffers.verts[0] = &graph;
  assert(record().geometry != bound.geometry);
  buffers.verts[0] = nullptr;
  buffers.elem = &graph;
  assert(record().geometry != bound.geometry);
  assert(left.matches(Reason::Hit, Reason::Hit, original));
  assert(!left.matches(Reason::Hit, Reason::Instance, original));
  for (auto field : {&Signature::objects,
                     &Signature::matrices,
                     &Signature::bounds,
                     &Signature::infos,
                     &Signature::materials,
                     &Signature::geometry,
                     &Signature::relations,
                     &Signature::shading,
                     &Signature::groups,
                     &Signature::prototypes})
  {
    Signature different = original;
    (different.*field).add(42u);
    assert(!left.matches(Reason::Hit, Reason::Hit, different));
    assert(left.matches(Reason::Settings, Reason::Hit, different));
  }

  counters.count(Reason::Hit, false, false, true);
  counters.count(Reason::Hit, true, false);
  counters.count(Reason::Hit, true, true, true);
  counters.count(Reason::Cold, false, false);
  counters.count(Reason::Batch, true, false);
  std::cout << counters.json();
}
