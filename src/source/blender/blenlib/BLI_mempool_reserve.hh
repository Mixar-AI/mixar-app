/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

namespace blender {

struct BLI_mempool;
struct BLI_mempool_chunk;
struct BLI_freenode;

/** Stage extra capacity without changing the pool. Requires exclusive access
 * until commit or destruction. No live elements are moved or allocated. */
class MempoolReservation {
 private:
  BLI_mempool *pool_;
  BLI_mempool_chunk *pending_ = nullptr;
  BLI_freenode *tail_ = nullptr;

 public:
  explicit MempoolReservation(BLI_mempool *pool) : pool_(pool) {}
  MempoolReservation(const MempoolReservation &) = delete;
  MempoolReservation &operator=(const MempoolReservation &) = delete;
  ~MempoolReservation();

  [[nodiscard]] bool prepare(int additional, bool simulate_failure = false);
  void commit();
};

}  // namespace blender
