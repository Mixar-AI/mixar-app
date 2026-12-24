// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: GPL-2.0-or-later

#include <algorithm>
#include <array>
#include <cstdio>
#include <random>

struct Step {
  MemFileUndoData data{};
  MemFileUndoStep us{{}, &data};
  int tab = 0;
};

static void link(Step &left, Step &right)
{
  left.us.step.next = &right.us.step;
  right.us.step.prev = &left.us.step;
}

static void drop(Step &victim)
{
  UndoStep &step = victim.us.step;
  memfile_undosys_step_free(&step);
  if (step.prev) {
    step.prev->next = step.next;
  }
  if (step.next) {
    step.next->prev = step.prev;
  }
}

static void duplicate(bool reorder)
{
  char storage[4]{};
  auto w = storage, z = w + 1, x = z + 1, changed = x + 1;
  Step base, first, last, live;
  auto &prior = base.data.memfile.chunks;
  prior = {{w, false, 1}, {z, false, 1}, {x, false, 2}, {z, true, 2}};
  first.data.memfile.chunks = {{w, true, 1}, {z, true, 1}, {x, true, 2}, {z, true, 2}};
  last.data.memfile.chunks = first.data.memfile.chunks;
  auto &next = live.data.memfile.chunks;
  next = {{w, true, 1}, {z, true, 1}, {x, true, 2}, {changed, false, 2}};
  link(base, first);
  if (reorder) {
    std::rotate(next.begin(), next.begin() + 2, next.end());
    link(first, live);
  }
  else {
    first.us.step.mixar_abandoned = last.us.step.mixar_abandoned = true;
    link(first, last);
    link(last, live);
    drop(last);
  }
  drop(first);
  assert(prior[0].is_identical_future && prior[1].is_identical_future);
  assert(prior[2].is_identical_future && !prior[3].is_identical_future);
}

static void aligned()
{
  duplicate(false);
}

static void reordered()
{
  duplicate(true);
}

static void shifted()
{
  // The shared piece stays at the same file offset but moves within its ID.
  char storage[6]{};
  auto a = storage, b = a + 1, x = b + 1, z = x + 1, c = z + 1, d = c + 1;
  MemFile base{{{a, false, 1}, {b, false, 1}, {x, false, 2}, {z, false, 2}}};
  MemFile next{{{a, true, 1}, {c, false, 2}, {d, false, 2}, {z, true, 2}}};
  memfile_future_flags_recompute(&base, &next);
  assert(base.chunks[0].is_identical_future);
  assert(!base.chunks[1].is_identical_future && !base.chunks[3].is_identical_future);

  // The old run is an exact prefix of a longer ID.
  next.chunks = {{x, true, 2}, {z, true, 2}, {d, false, 2}};
  memfile_future_flags_recompute(&base, &next);
  assert(!base.chunks[2].is_identical_future && base.chunks[3].is_identical_future);
}

using Pieces = std::vector<const char *>;
using Document = std::array<Pieces, 7>;

static bool same_piece(const Pieces &prior, const Pieces &future, size_t k)
{
  if (k == 0 && future.size() > prior.size()) {
    return false;
  }
  return k < future.size() && prior[k] == future[k];
}

struct Snapshot : Step {
  Document ids;
  std::array<unsigned, 6> order = {1, 2, 3, 4, 5, 6};
};

struct History {
  std::vector<Snapshot *> live;
  char pool[1024][16]{};
  size_t used = 0;

  const char *allocate()
  {
    assert(used < std::size(pool));
    char *buf = pool[used++];
    *buf = char(1 + used % 15);
    return buf;
  }

  void push(Snapshot &step, int tab, size_t base, std::mt19937 &rng)
  {
    step.tab = tab;
    if (!live.empty()) {
      auto &tip = *live.back();
      step.order = tip.order;
      step.ids = tip.ids;
      link(tip, step);
      for (size_t i = base + 1; i < live.size(); ++i) {
        live[i]->us.step.mixar_abandoned = live[i]->tab == tab;
      }
      for (unsigned uid : step.order) {
        if (int(uid % 2) == tab) {
          step.ids[uid] = live[base]->ids[uid];
        }
      }
    }
    if (rng() % 3 == 0) {
      std::shuffle(step.order.begin(), step.order.end(), rng);
    }
    if (!live.empty()) {
      // IDs 1 and 6 stay present, one per tab.
      auto &edit = step.ids[2 + tab + 2 * (rng() % 2)];
      edit.resize(rng() % 5);
      if (!edit.empty()) {
        edit[rng() % edit.size()] = nullptr;
      }
    }

    auto &file = step.data.memfile;
    for (unsigned uid : step.order) {
      auto &pieces = step.ids[uid];
      if (live.empty()) {
        pieces.resize(3);
      }
      for (auto &buf : pieces) {
        // Only buffers present in the immediate predecessor can be borrowed.
        bool borrowed = false;
        if (!live.empty()) {
          auto &ref = live.back()->data.memfile.chunks;
          if (!buf && rng() % 2) {
            buf = ref[rng() % ref.size()].buf;
          }
          borrowed = std::any_of(ref.begin(), ref.end(), [&](const auto &c) { return c.buf == buf; });
        }
        if (!borrowed) {
          buf = allocate();
          file.size += size_t(*buf);
        }
        file.chunks.push_back({buf, borrowed, uid, size_t(*buf), false});
        file.size += sizeof(MemFileChunk);
      }
    }
    step.us.step.data_size = step.data.undo_size = file.size;
    if (!live.empty()) {
      // Seed the original edge independently of the splice.
      auto &prior = *live.back();
      size_t index = 0;
      for (unsigned uid : prior.order) {
        for (size_t k = 0; k < prior.ids[uid].size(); ++k) {
          auto &c = prior.data.memfile.chunks[index++];
          c.is_identical_future = same_piece(prior.ids[uid], step.ids[uid], k);
        }
      }
    }
    live.push_back(&step);
  }

  void remove(size_t i)
  {
    drop(*live[i]);
    live.erase(live.begin() + i);
  }

  void check(unsigned seed) const
  {
    Set<const char *> seen, owners;
    for (size_t i = 0; i < live.size(); ++i) {
      const auto &s = *live[i];
      const auto &file = s.data.memfile;
      assert(!s.us.spliced && !s.us.step.mixar_abandoned);
      size_t index = 0, bytes = 0;
      for (unsigned uid : s.order) {
        const auto &pieces = s.ids[uid];
        for (size_t k = 0; k < pieces.size(); ++k) {
          const auto &c = file.chunks.at(index++);
          const char *buf = pieces[k];
          assert(c.buf == buf && c.id_session_uid == uid && !freed.contains(buf));
          assert(c.size == size_t(*buf));
          bytes += sizeof(MemFileChunk);
          if (seen.insert(buf).second) {
            bytes += size_t(*buf);
          }
          if (!c.is_identical) {
            assert(owners.insert(buf).second);
          }
          const bool same = i + 1 < live.size() && same_piece(pieces, live[i + 1]->ids[uid], k);
          if (c.is_identical_future != same) {
            std::fprintf(stderr, "seed=%u step=%zu uid=%u piece=%zu\n", seed, i, uid, k);
            assert(c.is_identical_future == same);
          }
        }
      }
      assert(index == file.chunks.size() && owners.size() == seen.size());
      assert(file.size == bytes && s.data.undo_size == bytes && s.us.step.data_size == bytes);
    }
    assert(seen.size() + freed.size() == used);
  }
};

static void randomized()
{
  for (unsigned seed = 0; seed < 256; ++seed) {
    std::mt19937 rng(seed);
    freed.clear();
    History history;
    auto &steps = history.live;
    Snapshot snapshots[32];
    for (Snapshot &step : snapshots) {
      int tab = rng() % 2;
      size_t base = steps.empty() ? 0 : steps.size() - 1;
      if (steps.size() > 2 && rng() % 3 == 0) {
        base = rng() % (steps.size() - 1);
        tab = steps[base]->tab;
      }
      history.push(step, tab, base, rng);
      for (size_t i = steps.size() - 1; i > base + 1;) {
        --i;
        if (steps[i]->us.step.mixar_abandoned) {
          history.remove(i);
        }
      }
      history.check(seed);
      if (steps.size() > 3 && rng() % 3 == 0) {
        history.remove(rng() % 2 ? 0 : 1 + rng() % (steps.size() - 2));
        history.check(seed);
      }
    }
    while (!steps.empty()) {
      history.remove(0);
      history.check(seed);
    }
  }
}
