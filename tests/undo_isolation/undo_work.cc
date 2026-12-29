/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "undo_work_stubs.hh"
#include "undo_fixture_clock.hh"

namespace blender {
using IdChanges = std::vector<uint32_t>;
static int comparisons;
static bool step_is_memfile(const UndoStep *step)
{
  return step->type == BKE_UNDOSYS_TYPE_MEMFILE;
}
static IdChanges collect_id_changes(const UndoStack *stack, const Map<uint32_t, ID *> &)
{
  comparisons++;
  return {stack->steps[1].mixar_author_uid};
}
#define STREQ(a, b) (!std::strcmp(a, b))
#include "undo_tabs_shared_history.hh"
#undef STREQ
}  // namespace blender

using namespace blender;
int main()
{
  constexpr uint32_t n = 29339;
  std::vector<Chunk> a(n), b(n);
  std::vector<std::array<char, 16>> addresses(n);
  for (uint32_t i = 0; i < n; i++) {
    a[i] = {i + 1 < n ? &a[i + 1] : nullptr, i + 1, addresses[i].data()};
    b[i] = {i + 1 < n ? &b[i + 1] : nullptr, i + 1, addresses[i].data()};
  }
  char moved[16] = {};
  b[31].buf = moved;
  const MemFile left{{a.data()}}, right{{b.data()}};
  UndoOwnerMap owners, different;
  UndoStack stack{{{&left, &owners}, {&left, &owners}, {&right, &owners}}};
  {
    auto history = stack;
    ID id{3};
    Map<uint32_t, ID *> watched;
    watched.add_new(3, &id);
    IdChanges scratch;
    auto changes = [&] { return shared_changes(&history, watched, scratch).front(); };
    const char *verify = std::getenv("MIXAR_UNDO_VERIFY");
    const int checking = verify && !std::strcmp(verify, "1");
    assert(changes() == 7 && changes() == 7 && comparisons == 1 + checking);
    int scans = 0;
    auto present = [&](uint64_t serial, const IdChanges &list) {
      Set<uint32_t> found;
      return shared_presence(list, serial, found, [&](auto &out) {
        scans++;
        out.add(3);
      }).contains(3);
    };
    assert(present(1, shared_history->changes) && present(1, shared_history->changes));
    assert(scans == 1 + checking);
    assert(present(2, shared_history->changes) && present(2, scratch));
    assert(scans == 3 + checking);
    history.steps[1].mixar_author_uid++;
    assert(changes() == 8 && comparisons == 2 + checking);
    assert(present(2, shared_history->changes) && scans == 4 + checking);
    id.name[2] = 'Z';
    id.name[0] = 'O';
    id.name[1] = 'B';
    assert(changes() == 8 && comparisons == 3 + checking);
    auto hit = [&](uint32_t key, const char *name) {
      return partition_changes(&history, 1, [&](uint32_t uid, const std::string &record) {
        return uid == key && record == name;
      }) != nullptr;
    };
    assert(hit(3, "OBZ") == !checking && !hit(4, "OBZ") && !hit(3, "OBX"));
    history.steps[2].mixar_serial++;
    assert(!hit(3, "OBZ"));
    assert(changes() == 8 && comparisons == 4 + checking);
    history.steps[1].type++;
    assert(!hit(3, "OBZ"));
    assert(changes() == 8 && changes() == 8 && comparisons == 6 + checking);
    shared_history.reset();
  }
  auto prepare = [&](int from, int to) {
    stack.mixar_reuse_source = from < 0 ? nullptr : &stack.steps[from];
    UndoTabReuse reuse;
    reuse.prepare(stack, &stack.steps[to], &owners, 7, [](const UndoStep *s) { return s->file; });
    assert(!reuse.ready);
    if (reuse.dictionary) {
      reuse.compare_live(*reuse.dictionary, 7);
    }
    return reuse;
  };
  for (const int from : {0, 2}) {
    auto reuse = prepare(from, 2 - from);
    assert(reuse.ready && reuse.changed.size() == 1);
    for (uint32_t uid = 1; uid <= n; uid++) {
      assert(reuse.try_reuse({uid}, &owners, 7) == (uid != 32));
    }
    assert(reuse.reused == n - 1);
    assert(!reuse.try_reuse({1, 1}, &owners, 7));
    assert(!reuse.try_reuse({1, 0, true}, &owners, 7));
    assert(reuse.try_reuse({1, 0, false, ID_IM}, &owners, 7));
    assert(!reuse.try_reuse({1, 0, false, ID_SCE}, &owners, 7));
    assert(!reuse.try_reuse({1}, &owners, 8));
  }
  {
    owners.single_scene = 7;
    auto reuse = prepare(1, 2);
    ID id{32}, other{42};
    reuse.walk.entries = {{42, &other}, {32, &id}};
    reuse.walk.offsets.resize(64, UINT32_MAX);
    reuse.walk.offsets[32] = 0;
    reuse.narrow(7, 2);
    assert(reuse.walk.delta.empty());
    reuse.walk.offsets[32] = 1;
    reuse.narrow(7, 2);
    assert(reuse.walk.candidates().size() == 1 && reuse.walk.candidates()[0].id == &id);
    assert(reuse.walk.untouched == 1);
    owners.single_scene = 0;
  }
  {
    UndoOwnerMap shared;
    shared.owner = UINT32_MAX;
    shared.shared = 2;
    auto copy = shared;
    assert(undo_tabs_same_partition(&copy, &shared));
    copy.orphan_claims++;
    assert(!undo_tabs_same_partition(&copy, &shared));
    copy = shared;
    copy.shared_by++;
    assert(!undo_tabs_same_partition(&copy, &shared));
    uint64_t keys[][2] = {{0, 12}, {0, 18}, {0, 24}, {1, 18}, {0, 30}};
    auto data = [&](int i) { return reinterpret_cast<char *>(keys[i]); };
    Chunk live[] = {{live + 1, 1, data(0)}, {live + 2, 2, data(1)}, {nullptr, 3, data(2)}};
    Chunk saved[] = {{saved + 1, 1, data(0)}, {saved + 2, 2, data(3)}, {nullptr, 3, data(2)}};
    MemFile probe{{live}}, target{{saved}};
    auto compare = [&]() {
      UndoTabReuse reuse;
      reuse.aligned = reuse.multi = true;
      reuse.dictionary = &probe;
      reuse.to = &target;
      reuse.live_map = &shared;
      reuse.shared_restore.add(1);
      reuse.shared_restore.add(2);
      reuse.compare_live(probe, 7);
      return reuse;
    };
    auto reuse = compare();
    assert(reuse.ready && reuse.changed.size() == 1 && reuse.changed.contains(2));
    assert(reuse.try_reuse({1}, &shared, 7));
    assert(!reuse.try_reuse({3}, &shared, 7));
    saved[2].buf = data(4);
    assert(!compare().ready);
  }
  moved[8] = 1;
  auto rebound = prepare(0, 2);
  assert(!rebound.ready && !strcmp(rebound.declined, "changed ID address"));
  moved[8] = 0;
  assert(!prepare(-1, 2).ready);
  assert(!prepare(0, 0).ready);
  UndoStep outside{&left, &owners};
  UndoTabReuse unknown;
  unknown.prepare(stack, &outside, &owners, 7, [](const UndoStep *s) { return s->file; });
  assert(!unknown.ready);
  b[8].size++;
  assert(prepare(0, 2).changed.contains(9));
  b[8].size--;
  stack.mixar_reuse_tab = 8;
  assert(!prepare(0, 2).ready);
  stack.mixar_reuse_tab = 7;
  stack.steps[1].type = 2;
  assert(!prepare(0, 2).ready);
  stack.steps[1].type = 1;
  stack.steps[1].use_old_bmain_data = false;
  assert(!prepare(2, 0).ready);
  stack.steps[1].use_old_bmain_data = true;
  /* No sharing, equal multi-tab maps may be rebuilt after switching windows. */
  stack.steps[1].mixar_owners = &different;
  assert(prepare(0, 2).ready);
  different.shared = 1;
  assert(!prepare(0, 2).ready);
  stack.steps[1].skip = true;
  assert(prepare(0, 2).ready);
  stack.steps[1].use_old_bmain_data = false;
  assert(!prepare(0, 2).ready);
  stack.steps[1].use_old_bmain_data = true;
  stack.steps[1].skip = false;
  stack.steps[1].mixar_owners = &owners;

  /* Matching prefix, but one end of the jump has an extra DATA chunk. */
  Chunk extra{a[6].next, 7, moved};
  a[6].next = &extra;
  assert(prepare(0, 2).changed.contains(7));
  assert(prepare(2, 0).changed.contains(7));
  extra.id_session_uid = n + 1;
  assert(!prepare(0, 2).ready);
  assert(!prepare(2, 0).ready);

  /* Membership churn, order changes, and address recycling. */
  std::vector<ID> ids;
  ids.reserve(n + 1);
  for (uint32_t i = 0; i <= n; i++) {
    ids.emplace_back(i + 1);
  }
  std::vector<std::array<char, 16>> headers(n + 1);
  for (uint32_t i = 0; i <= n; i++) {
    uint64_t ptr = uint64_t(&ids[i]);
    memcpy(headers[i].data() + 8, &ptr, 8);
    if (i < n) {
      a[i].buf = b[i].buf = headers[i].data();
    }
  }
  extra.buf = headers[n].data();
  /* A page anchor cannot stand in for an exhaustive membership index. */
  MemFile compact = left;
  compact.pages = &compact;
  stack.steps[0].file = &compact;
  for (int from : {0, 2}) {
    auto probe = prepare(from, 2 - from);
    assert(!probe.ready && !probe.membership && !strcmp(probe.declined, "paged membership"));
  }
  stack.steps[0].file = &left;
  FixtureClock dense;
  undo_tabs::RunIndex<Chunk> dense_left, dense_right;
  assert(dense_left.build(a.data(), n + 1) && dense_right.build(b.data(), n + 1));
  assert(dense_left.runs.size() == 1 && dense_right.runs.is_empty());
  assert(dense_left.compatible(dense_right) && dense_right.compatible(dense_left));
  dense.mark("dense_index_both_directions");
  for (uint32_t i = 0; i < n; ++i) {
    assert(dense_left.matches(ids[i]) && dense_left.equal_run(dense_right, i + 1));
  }
  dense.mark("dense_verify_survivors");
  stack.steps[0].mixar_owners = &different;
  for (int from : {0, 2}) {
    FixtureClock membership;
    auto reuse = prepare(from, 2 - from);
    membership.mark("index");
    assert(reuse.ready && reuse.membership);
    for (const ID &id : ids) {
      assert(reuse.try_reuse(id, &owners, 7) == (id.session_uid <= n));
    }
    membership.mark("verify_survivors");
    assert(reuse.reused == n);
    assert(!reuse.try_reuse({1}, &owners, 7)); /* same UID at another address */
    different.owner = 8;
    assert(!reuse.try_reuse(ids[0], &different, 7));
    different.owner = 7;
  }
  /* Branch after undoing a duplicate. Neither endpoint has the discarded
   * redo population. Exercise all survivors on each of five walks. */
  owners.single_scene = different.single_scene = 7;
  UndoOwnerMap discarded;
  discarded.single_scene = 7;
  discarded.owner = 9;
  stack.steps[1].mixar_owners = &discarded;
  for (int from : {2, 0, 2, 0, 2}) {
    auto reuse = prepare(from, 2 - from);
    assert(reuse.ready && reuse.membership);
    for (const ID &id : ids) {
      assert(reuse.try_reuse(id, &owners, 7) == (id.session_uid <= n));
    }
    assert(reuse.reused == n);
  }
  stack.steps[1].mixar_owners = &owners;
  /* A UID is removed and a different one is inserted at that address. */
  b[6].id_session_uid = n + 2;
  assert(!prepare(2, 0).ready);
  auto collision = prepare(2, 0);
  collision.walk.entries.push_back({1, &ids[0]});
  collision.compare_live(*collision.dictionary, 7);
  assert(collision.ready && collision.membership->rebound);
  assert(!collision.try_reuse(ids[0], &owners, 7));
  assert(collision.try_reuse(ids[0], &owners, 7, false, true));
  assert(!collision.try_reuse(ids[6], &owners, 7, false, true));
  b[6].id_session_uid = 7;
  a[6].next = &a[8];
  extra.next = &a[7];
  a[7].next = &a[9];
  a[8].next = &extra;
  assert(prepare(0, 2).try_reuse(ids[7], &owners, 7));

  different.shared = 0;
  owners.single_scene = different.single_scene = 7;
  a[8].next = &a[7]; /* Same population, two owned runs reversed. */
  auto reordered = prepare(0, 2);
  assert(reordered.ready && !reordered.membership && reordered.changed.is_empty());
  assert(reordered.try_reuse(ids[7], &owners, 7));
  /* An extra bubble Screen before the unchanged UI and a long scene run.
   * The rebuilt map is value-equal. Neither direction needs the UID index. */
  std::vector<Chunk> ca(66), cb(66);
  for (size_t i = 0; i < ca.size(); ++i) {
    uint32_t uid = i < 3 ? uint32_t(i + 66) : (i == 65 ? 70 : 69);
    ca[i] = {i < 65 ? &ca[i + 1] : nullptr, uid, addresses[i].data()};
    cb[i] = {i < 65 ? &cb[i + 1] : nullptr, uid, addresses[i].data()};
  }
  ca[65].buf = moved;
  Chunk bubble{ca.data(), 61823, moved};
  MemFile opened{{cb.data()}}, after{{&bubble}};
  stack.steps[0] = {&opened, &different};
  stack.steps[2] = {&after, &owners};
  for (int from : {2, 0, 2, 0}) {
    lookups = 0;
    auto reuse = prepare(from, 2 - from);
    assert(reuse.ready && !reuse.membership && reuse.changed.size() == 1);
    assert(lookups <= 3);
    auto run = reuse.changed.data.at(70);
    assert(run.source == (from ? &ca[65] : &cb[65]));
    assert(run.target == (from ? &cb[65] : &ca[65]));
    assert(reuse.try_reuse(ids[66], &owners, 7));
  }

  /* All rotation representations, deltas and scale with non-transform data. */
  Object ob{ID(1)};
  ob.modifier = moved;
  for (size_t h : {24, 32}) {
    std::vector<char> x(h + sizeof(ob) + 4), y;
    uint64_t old = uint64_t(&ob), len = sizeof(ob), one = 1;
    memcpy(x.data() + 8, &old, 8);
    memcpy(x.data() + (h == 32 ? 16 : 4), &len, h == 32 ? 8 : 4);
    memcpy(x.data() + (h == 32 ? 24 : 20), &one, h == 32 ? 8 : 4);
    memcpy(x.data() + h, &ob, sizeof(ob));
    y = x;
    const float dest = 7.0f;
    for (auto field : undo_tabs::channels) {
      y[h + field.offset] = 1;
    }
    memcpy(y.data() + h + offsetof(Object, loc), &dest, 4);
    y[h + offsetof(Object, flag)] = OB_SELECT;
    y[h + offsetof(Object, base_flag)] = BASE_SELECTED;
    Chunk ca{nullptr, 1, x.data(), x.size()}, cb{nullptr, 1, y.data(), y.size()};
    undo_tabs::Translation move;
    assert(undo_tabs::prove_translation(ca, cb, ob, move));
    assert(move.object == &ob && move.transform && move.selection && ob.loc[0] == 0);
    assert(!undo_tabs::prove_translation(ca, cb, ob, move));
    undo_tabs::apply_translation(move);
    assert(ob.loc[0] == dest && ob.flag == OB_SELECT && ob.base_flag == BASE_SELECTED);
    assert(ob.modifier == moved && ob.dsize[0] == 0);
    for (auto field : undo_tabs::channels) {
      assert(!memcmp((char *)&ob + field.offset, y.data() + h + field.offset, field.size));
    }
    undo_tabs::Translation reverse;
    assert(undo_tabs::prove_translation(cb, ca, ob, reverse));
    undo_tabs::apply_translation(reverse);
    assert(!memcmp(&ob, x.data() + h, sizeof(ob)));
    move = {};
    assert(!undo_tabs::same_except_tags(ca, cb, ob.id, sizeof(ob)));
    for (size_t i : {size_t(8),
                     h + offsetof(Object, visibility),
                     h + offsetof(Object, dsize),
                     h + offsetof(Object, base_flag) + 1,
                     h + offsetof(Object, modifier),
                     y.size() - 1})
    {
      y[i] ^= 1;
      assert(!undo_tabs::prove_translation(ca, cb, ob, move));
      y[i] ^= 1;
    }
    cb.size--;
    assert(!undo_tabs::prove_translation(ca, cb, ob, move));
    cb.size++;
    ob.loc[0] = 2;
    memcpy(x.data() + h, &ob, sizeof(ob));
    undo_tabs::Translation silent;
    assert(undo_tabs::prove_translation(ca, cb, ob, silent) && silent.transform);
    ob.loc[0] = 0;
    memcpy(x.data() + h, &ob, sizeof(ob));
    int writes = 0;
    for (uint32_t i = 0; i < n; ++i) {
      undo_tabs::Translation item;
      assert(undo_tabs::prove_translation(ca, cb, ob, item));
      undo_tabs::apply_translation(item);
      ++writes;
      undo_tabs::apply_translation(reverse);
    }
    assert(writes == int(n));
  }
}
