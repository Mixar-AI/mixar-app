/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include "../BLO_undo_capture_limits.hh"

static uint64_t get_address_id_int(WriteData &wd, const void *address);

namespace undo_encode {

/* A probe serializes the current counters, without advancing the live undo boundary. */
static thread_local bool checking = false;
static thread_local bool probing = false;
[[maybe_unused]] static thread_local MemFile *restored_file = nullptr;

static thread_local bool serial_replay = false;
static thread_local bool force_serial = false;

static bool stock()
{
  return serial_replay || force_serial;
}

/* The BLI integer hash is identity. The first generated address for every
 * ID has 24 zero low bits. Right xor-shifts and multiplication by an odd
 * integer are bijections modulo 2^64. Only permute the private set keys,
 * never the emitted addresses or the collision sequence. */
static uint64_t registry_key(const WriteData &wd, const uint64_t address)
{
  if (!wd.use_memfile || stock()) {
    return address;
  }
  const uint64_t mixed = address * UINT64_C(0x9e3779b97f4a7c15);
  return mixed ^ (mixed >> 32);
}

/* Memfile hints partition the low 52 bits by unique Main session UID.
 * A successful worker emits the consecutive prefix of its own partition.
 * Keep those prefixes dense instead of reinserting each token into a second
 * hash set. If any serial generator runs off its partition, populate the exact
 * stock set BEFORE allocating that token and stop deferring for this file. */
struct TokenRanges {
  struct Range {
    uint64_t start;
    int64_t count;
  };
  Vector<Range> ranges;
  WriteData *writer;
  static inline thread_local TokenRanges *active = nullptr;
  TokenRanges *previous = active;

  TokenRanges(WriteData &wd, bool enabled) : writer(enabled ? &wd : nullptr)
  {
    active = this;
  }
  ~TokenRanges()
  {
    active = previous;
  }

  static bool deferred(const WriteData &wd)
  {
    return active && active->writer == &wd;
  }

  static void record(uint64_t hint, int64_t count)
  {
    if (count) {
      active->ranges.append({hint, count});
    }
  }

  template<typename Stable>
  static void check(WriteData &wd, uint64_t hint, uint32_t uid, Stable stable)
  {
    if (!deferred(wd) || (uid && (hint >> 20) == uid)) {
      return;
    }
    for (const Range &range : active->ranges) {
      for (int64_t i = 0; i < range.count; ++i) {
        wd.stable_address_ids.used_ids.add(registry_key(wd, stable(range.start + i)));
      }
    }
    active->writer = nullptr;
  }
};

using Pin = UndoPin;
#include "write_undo_pins.hh"

struct Result {
  MemFile file{};
  MemFileChunk *reference = nullptr;
  Vector<Pin, 10> pins;
  /* Borrowed from the tile until the ordered probe join. */
  Vector<Pin, 16> *probe_slice = nullptr;
  const Pin *expected = nullptr, *limit = nullptr;
  int64_t generated = 0;
  bool valid = false;
  bool direct = false, equal = false;
  bool reused_object = false;
  bool off_main = false;

  ~Result()
  {
    if (!file.chunks.is_empty() || file.shared_storage) {
      BLO_memfile_free(&file);
    }
  }
};

#include "write_undo_probe.hh"

/* Only set during a single synchronous callback. The writer check excludes
 * unrelated tasks on the same thread. No globals or implicit user counts
 * are modified by the workers. */
struct Capture {
  WriteData &writer;
  Result &result;
  Capture *previous;
  static inline thread_local Capture *current = nullptr;

  Capture(WriteData &wd, Result &out) : writer(wd), result(out), previous(current)
  {
    current = this;
  }

  ~Capture()
  {
    current = previous;
  }

  /* A second chunk requires the serial comparison cursor. Bound speculative
   * output even for an ID with gigabytes of raw ID properties. */
  static bool compare(WriteData &wd, const void *data, size_t len)
  {
    if (!current || &current->writer != &wd || !current->result.direct) {
      return false;
    }
    Result &out = current->result;
    const MemFileChunk *ref = out.reference;
    const auto *next = static_cast<const MemFileChunk *>(ref->next);
    if (out.equal || (next && next->id_session_uid == ref->id_session_uid) || len != ref->size ||
        memcmp(ref->buf, data, len))
    {
      wd.validation_data.critical_error = true;
    }
    else {
      out.equal = true;
    }
    return true;
  }

  static bool overflow(const WriteData &wd)
  {
    return current && &current->writer == &wd && !current->result.file.chunks.is_empty();
  }

  static bool record(WriteData &wd,
                     const void *data,
                     const ImplicitSharingInfo *owner,
                     size_t bytes)
  {
    if (!current || &current->writer != &wd) {
      return false;
    }
    if (!owner) {
      /* Never invoke an unaudited raw/legacy data callback in a worker. */
      wd.validation_data.critical_error = true;
    }
    else {
      const Pin pin{get_address_id_int(wd, data), data, owner, bytes};
      Result &out = current->result;
      if (out.probe_slice) {
        out.probe_slice->append(pin);
      }
      else if (!out.expected) {
        out.pins.append(pin);
      }
      else if (out.expected == out.limit || *out.expected != pin) {
        wd.validation_data.critical_error = true;
      }
      else {
        ++out.expected;
      }
    }
    return true;
  }
};

}  // namespace undo_encode
