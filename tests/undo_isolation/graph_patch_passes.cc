/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "graph_patch_passes.hh"
#include "graph_patch_diff.hh"

#include <cassert>
#include <memory>
#include <random>
#include <thread>

using namespace blender::deg::patch;

static void test_targets()
{
  struct ID {
    ID *orig_id = nullptr;
  };
  struct Node {
    ID *id_orig, *id_cow;
  };
  struct Row {
    Node *node;
  };
  struct State {
    Index index;
    std::vector<Row> rows;
  } old;
  auto owner = std::make_unique<ID>();
  /* Opaque to the compiler: the stale address below is compared, never followed. */
  ID *volatile address = owner.get();
  ID *original = address;
  ID evaluated{original}, other;
  Node target{original, &evaluated};
  old.rows.push_back({&target});
  old.index.reset(1);
  old.index.add(original, 0);
  assert(clean_target(old, &evaluated, original));
  assert(clean_target(old, nullptr, original));
  assert(!clean_target(old, &other, original));
  assert(!clean_target(old, &evaluated, nullptr));
  assert(!clean_target(old, &evaluated, &other));
  evaluated.orig_id = &other;
  assert(!clean_target(old, &evaluated, original));
  evaluated.orig_id = nullptr;
  assert(!clean_target(old, &evaluated, original));
  owner.reset();
  assert(!clean_target(old, original, original));
  target.id_cow = original;
  assert(!clean_target(old, original, original));
}

static void test_pass(int size, int stride)
{
  enum { Update = 1, User = 2, Direct = 4, Retired = 8, Visibility = 16 };
  struct Op {
    int flag;
  };
  std::vector<Op> store(size);
  std::vector<Op *> ops, expected;
  std::vector<int> flags;
  std::mt19937 rng(size);
  for (int i = 0; i < size; ++i) {
    Op &op = store[i];
    op.flag = rng() & (Update | User | Direct | Visibility);
    ops.push_back(&op);
    if (stride && i % stride == 0)
      op.flag |= Retired;
    else {
      expected.push_back(&op);
      flags.push_back(op.flag & (Update | Visibility));
    }
  }
  clear_tags(ops, stride != 0, Retired, User | Direct, [](int n, auto run) {
    std::vector<std::thread> threads;
    for (int i = 0; i < std::min(4, n); ++i)
      threads.emplace_back([&, i]() {
        for (int j = n - i - 1; j >= 0; j -= 4)
          run(j);
      });
    for (auto &thread : threads)
      thread.join();
  });
  assert(ops == expected);
  for (size_t i = 0; i < expected.size(); ++i)
    assert(ops[i]->flag == flags[i]);
}

int main()
{
  test_targets();
  for (int size : {0, 1, 4095, 4096, 4097, 8192, 994000})
    for (int stride : {0, 1, 2, 13, 4095, 4096, 4097})
      test_pass(size, stride);
}
