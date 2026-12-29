/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include <algorithm>
#include <cstdint>
#include <vector>

#if defined(_MSC_VER) && defined(_M_X64)
#  include <intrin.h>
#endif

namespace blender::deg::patch {

inline void warm(const void *address)
{
#if defined(__GNUC__) || defined(__clang__)
  __builtin_prefetch(address);
#elif defined(_MSC_VER) && defined(_M_X64)
  _mm_prefetch(static_cast<const char *>(address), _MM_HINT_T0);
#else
  (void)address;
#endif
}

/* Neither input address is safe to dereference. Only a matched evaluated
 * allocation owned by the graph is safe, even when the reader replaced Main. */
template<class State> bool clean_target(const State &old, const void *actual, const void *expected)
{
  if (!actual)
    return true;
  if (!expected)
    return false;
  const int i = old.index.find(expected);
  if (i < 0)
    return false;
  const auto *target = old.rows[i].node;
  const auto *cow = target->id_cow;
  return cow != target->id_orig && cow == actual && cow->orig_id == expected;
}

/* Every block has exclusive access to its slots. The caller must join all
 * tasks before returning from dispatch. Copy runs left only after the join. */
template<class Operations, class Dispatch>
void clear_tags(Operations &ops, bool removing, int retired, int mask, Dispatch dispatch)
{
  constexpr int block = 4096;
  const int64_t size = ops.size();
  const int chunks = int((size + block - 1) / block);
  std::vector<int> counts(removing ? chunks : 0);
  dispatch(chunks, [&](int j) {
    const int64_t first = int64_t(j) * block;
    const int64_t end = std::min(size, first + block);
    int count = 0;
    for (int64_t i = first; i < end; ++i) {
      auto *op = ops[i];
      if (removing && (op->flag & retired))
        continue;
      if (op->flag & mask)
        op->flag &= ~mask;
      if (removing && first + count != i)
        ops[first + count] = op;
      ++count;
    }
    if (removing)
      counts[j] = count;
  });
  if (removing) {
    int64_t offset = 0;
    for (int j = 0; j < chunks; ++j) {
      const int64_t first = int64_t(j) * block;
      if (offset != first)
        std::move(ops.data() + first, ops.data() + first + counts[j], ops.data() + offset);
      offset += counts[j];
    }
    ops.resize(offset);
  }
}

}  // namespace blender::deg::patch
