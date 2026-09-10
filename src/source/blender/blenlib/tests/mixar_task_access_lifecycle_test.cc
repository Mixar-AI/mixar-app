/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "mixar_task_access_test_support.hh"

#include <stdexcept>
#include <type_traits>

namespace blender::mixar::parallel::tests {

static_assert(!std::is_copy_constructible_v<AccessLease>);
static_assert(!std::is_copy_constructible_v<AccessBarrier>);
static_assert(!std::is_move_constructible_v<AccessCoordinator>);

static void test_invalid_and_duplicate()
{
  AccessCoordinator coordinator;
  const auto write = AccessMode::Write;
  check(coordinator.try_acquire(1, 0, {{1, write}}).status == AdmissionStatus::InvalidPlan,
        "zero task rejected");
  check(coordinator.try_acquire(1, 1, {}).status == AdmissionStatus::InvalidPlan,
        "empty plan rejected");
  check(coordinator.try_acquire(1, 1, {{0, write}}).status == AdmissionStatus::InvalidPlan,
        "zero resource rejected");
  check(coordinator.try_acquire(1, 1, {{1, AccessMode(99)}}).status ==
            AdmissionStatus::InvalidPlan,
        "invalid mode rejected");
  check(coordinator.try_acquire(0, 1, {{1, write}}).status == AdmissionStatus::StaleEpoch,
        "invalid epoch rejected");
  auto first = coordinator.try_acquire(1, 1, {{1, write}});
  check(bool(first.lease), "first acquired");
  check(coordinator.try_acquire(1, 1, {{2, write}}).status == AdmissionStatus::DuplicateTask,
        "duplicate task rejected even for independent resources");
  check(coordinator.snapshot().active_tasks == 1, "failures left no partial state");
  first.lease.release();
  first.lease.release();
  check(bool(coordinator.try_acquire(1, 1, {{1, write}}).lease), "released identity reusable");
}

static void test_conflicts_and_normalization()
{
  AccessCoordinator coordinator;
  const auto read = AccessMode::Read;
  const auto write = AccessMode::Write;
  auto first = coordinator.try_acquire(1, 1, {{8, read}, {2, read}, {8, write}, {8, read}});
  check(bool(first.lease), "unordered duplicate plan accepted");
  auto shared = coordinator.try_acquire(1, 2, {{2, read}});
  check(bool(shared.lease), "read/read sharing allowed");
  check(coordinator.try_acquire(1, 3, {{8, read}}).status == AdmissionStatus::Conflict,
        "duplicate read/write promoted to write");
  check(coordinator.try_acquire(1, 3, {{2, write}}).status == AdmissionStatus::Conflict,
        "write/read excluded");
  check(coordinator.try_acquire(1, 3, {{99, write}, {8, write}}).status ==
            AdmissionStatus::Conflict,
        "multi-resource write rejected atomically");
  auto unrelated = coordinator.try_acquire(1, 4, {{99, write}});
  check(bool(unrelated.lease), "failed multi-resource admission retained no partial lease");
  first.lease.release();
  auto writer = coordinator.try_acquire(1, 5, {{8, write}});
  check(bool(writer.lease), "writer admitted after owner released");
  check(coordinator.try_acquire(1, 6, {{8, write}}).status == AdmissionStatus::Conflict,
        "write/write excluded");
}

static void test_lease_moves()
{
  AccessCoordinator coordinator;
  auto first = coordinator.try_acquire(1, 1, {{1, AccessMode::Write}});
  auto second = coordinator.try_acquire(1, 2, {{2, AccessMode::Write}});
  AccessLease moved = std::move(first.lease);
  check(!first.lease && moved, "move transfers ownership");
  first.lease.release();
  check(coordinator.snapshot().active_tasks == 2, "moved-from release is harmless");
  moved = std::move(second.lease);
  check(coordinator.snapshot().active_tasks == 1, "move assignment releases prior resources");
  check(bool(coordinator.try_acquire(1, 3, {{1, AccessMode::Write}}).lease),
        "move-assigned resource available");
  AccessLease &alias = moved;
  moved = std::move(alias);
  check(bool(moved), "self move preserves ownership");
  moved.release();
  check(coordinator.snapshot().active_tasks == 0, "last lease released");
}

static void test_barriers_and_epochs()
{
  AccessCoordinator coordinator;
  auto task = coordinator.try_acquire(1, 1, {{1, AccessMode::Write}});
  auto barrier = coordinator.request_barrier();
  check(bool(barrier) && !barrier.ready(), "barrier closes admission while draining");
  check(!coordinator.request_barrier(), "second barrier refused");
  check(!barrier.advance_epoch(), "epoch cannot change while resources are in use");
  check(coordinator.try_acquire(1, 2, {{2, AccessMode::Read}}).status == AdmissionStatus::Conflict,
        "barrier stops unrelated new work");
  task.lease.release();
  check(barrier.ready(), "barrier ready after final lease release");
  check(barrier.advance_epoch() == 2, "epoch advanced under barrier");
  AccessBarrier moved = std::move(barrier);
  check(!barrier && moved.ready(), "barrier moves without reopening admission");
  check(coordinator.snapshot().barrier, "moved barrier stays active");
  moved = AccessBarrier();
  check(!coordinator.snapshot().barrier, "barrier released");
  check(coordinator.try_acquire(1, 3, {{1, AccessMode::Write}}).status ==
            AdmissionStatus::StaleEpoch,
        "work from old scene refused");
  check(bool(coordinator.try_acquire(2, 3, {{1, AccessMode::Write}}).lease),
        "new epoch can reuse resource IDs");
  {
    auto abandoned = coordinator.request_barrier();
    check(bool(abandoned), "abortable barrier acquired");
  }
  check(bool(coordinator.try_acquire(2, 4, {{1, AccessMode::Read}}).lease),
        "aborting unchanged lifecycle reopens admission");
}

static void test_shutdown_and_outliving_owner()
{
  AccessLease survivor;
  AccessBarrier barrier;
  {
    AccessCoordinator coordinator;
    auto admitted = coordinator.try_acquire(1, 1, {{1, AccessMode::Write}});
    survivor = std::move(admitted.lease);
    barrier = coordinator.request_barrier();
    coordinator.close();
    coordinator.close();
    check(coordinator.snapshot().closed, "shutdown persistent");
    check(coordinator.snapshot().active_tasks == 1, "shutdown cannot revoke a live lease");
    check(coordinator.try_acquire(1, 2, {{2, AccessMode::Read}}).status == AdmissionStatus::Closed,
          "shutdown rejects new work");
    check(!coordinator.request_barrier(), "shutdown rejects new barriers");
  }
  check(bool(survivor) && !barrier.ready(), "handles safely outlive coordinator metadata owner");
  survivor.release();
  check(barrier.ready(), "surviving barrier sees drained state");
  check(!barrier.advance_epoch(), "closed state cannot be reactivated");
  barrier = AccessBarrier();

  AccessCoordinator coordinator;
  {
    auto owned = coordinator.request_barrier();
    coordinator.close();
  }
  check(coordinator.try_acquire(1, 1, {{1, AccessMode::Read}}).status == AdmissionStatus::Closed,
        "barrier destruction cannot reopen shutdown");
}

static void test_exception_cleanup_and_barrier_moves()
{
  AccessCoordinator first, second;
  try {
    auto admitted = first.try_acquire(1, 1, {{1, AccessMode::Write}});
    check(bool(admitted.lease), "failing operation acquired resources");
    throw std::runtime_error("injected native operation failure");
  }
  catch (const std::runtime_error &) {
  }
  check(first.snapshot().active_tasks == 0, "unwinding releases ownership");
  auto barrier = first.request_barrier();
  auto other = second.request_barrier();
  barrier = std::move(other);
  check(!first.snapshot().barrier, "barrier move assignment releases old domain");
  check(second.snapshot().barrier, "barrier move assignment preserves new domain");
  AccessBarrier &alias = barrier;
  barrier = std::move(alias);
  check(second.snapshot().barrier, "barrier self-move preserves ownership");
  check(!other.ready() && !other.advance_epoch(), "moved-from barrier cannot advance epoch");
}

void test_lifecycle()
{
  test_invalid_and_duplicate();
  test_conflicts_and_normalization();
  test_lease_moves();
  test_barriers_and_epochs();
  test_shutdown_and_outliving_owner();
  test_exception_cleanup_and_barrier_moves();
  std::puts("PASS lifecycle: validation, conflicts, moves, epochs, barriers, shutdown");
}

}  // namespace blender::mixar::parallel::tests
