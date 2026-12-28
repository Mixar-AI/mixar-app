/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include "write_ranges.hh"

namespace undo_encode {

/* One private buffer and set of maps per range. The real pinned callback
 * performs all DNA normalization, including pointers, counts and padding.
 * BLO_Write_IDBuffer(false,false) only memcpy's the live ID. Apply undo
 * counters on the shallow copy, deferring the original stores until join. */
struct Encoder {
  WriteData wd{};

  explicit Encoder(const WriteData &source)
  {
    wd.sdna = source.sdna;
    wd.stable_address_ids.sdna_pointers = source.stable_address_ids.sdna_pointers;
    wd.use_memfile = true;
    wd.buffer.max_size = source.buffer.max_size;
    wd.buffer.chunk_size = source.buffer.chunk_size;
  }

  ~Encoder()
  {
    if (wd.buffer.buf) {
      MEM_delete(wd.buffer.buf);
    }
  }

  void encode(ID &id, Result &out, const bool probe)
  {
    if (!write_ranges::properties_safe(id.properties) ||
        !write_ranges::properties_safe(id.system_properties))
    {
      return;
    }
    const IDTypeInfo *type = BKE_idtype_get_info_from_id(&id);
    if (!type || !type->blend_write) {
      return;
    }
    /* A whole probe range can be satisfied by the predecessor. */
    if (!wd.buffer.buf) {
      wd.buffer.buf = MEM_new_array_uninitialized<uchar>(wd.buffer.max_size, __func__);
    }
    wd.validation_data.critical_error = false;
    wd.stable_address_ids.used_ids.clear_and_keep_capacity();
    wd.mem.written_memfile = &out.file;
    /* BLO_memfile_chunk_add mutates the reference future bit. Compare with
     * a private descriptor, never the actual predecessor. Only single-chunk
     * output is accepted so a cursor cannot cross another worker's range. */
    MemFileChunk ref{};
    wd.mem.reference_current_chunk = nullptr;
    if (out.reference) {
      ref = *out.reference;
      ref.next = ref.prev = nullptr;
      wd.mem.reference_current_chunk = &ref;
    }
    mywrite_id_begin(&wd, &id);
    const uint64_t hint = wd.stable_address_ids.next_id_hint;
    {
      Capture capture(wd, out);
      BlendWriter writer{&wd};
      BLO_Write_IDBuffer buffer{id, false, false};
      ID *copy = buffer.get();
      if (!probe) {
        copy->recalc_up_to_undo_push = copy->recalc_after_undo_push;
        copy->recalc_after_undo_push = 0;
      }
      type->blend_write(&writer, copy, &id);
      mywrite_id_end(&wd, &id);
    }
    out.generated = wd.stable_address_ids.used_ids.size();
    out.valid = !wd.validation_data.critical_error && !out.file.shared_storage &&
                (out.direct ? out.equal : out.file.chunks.is_single()) &&
                out.generated < (1 << 20) &&
                wd.stable_address_ids.next_id_hint == hint + uint64_t(out.generated);
    wd.mem.reference_current_chunk = nullptr;
    wd.mem.written_memfile = nullptr;
    if (!out.valid) {
      BLO_memfile_free(&out.file);
    }
  }
};

/* A serial barrier before the first Mesh may already have pinned data. */
static void reserve_pins(const WriteData &wd)
{
  MemFileSharedStorage *storage = wd.mem.written_memfile->shared_storage;
  const MemFile *previous = wd.mem.reference_memfile;
  if (storage && previous && previous->shared_storage) {
    const int64_t capacity = std::min<int64_t>(
        previous->shared_storage->sharing_info_by_address_id.size(),
        wd.mem.id_session_uid_mapping.size() * 8);
    storage->sharing_info_by_address_id.reserve(capacity);
    storage->size_by_address_id.reserve(capacity);
  }
}

/* The real writer assigns the first occurrence of a shared address to
 * shared_storage. A second occurrence can emit DATA instead. Reserve both
 * namespaces transactionally, before taking any ownership or altering the
 * previous step. On any collision replay this ID at its exact serial position. */
static bool reserve(WriteData &wd, const ID &id, const Result &out)
{
  const uint64_t hint = get_stable_pointer_hint_for_id(id, true);
  auto &used = wd.stable_address_ids.used_ids;
  const bool defer = TokenRanges::deferred(wd);
  const int64_t needed = defer ? 0 : out.generated;
  int64_t generated = 0;
  for (; generated < needed; ++generated) {
    if (!used.add(registry_key(wd, stable_id_from_hint(hint + uint64_t(generated))))) {
      break;
    }
  }
  if (generated == needed) {
    if (out.pins.is_empty()) {
      return true;
    }
    MemFile &file = *wd.mem.written_memfile;
    UndoSample pins(UndoSample::Pins);
    if (OrderedPins::accept(file, &out.pins[0], out.pins.size())) {
      return true;
    }
    if (!file.shared_storage) {
      file.shared_storage = MEM_new<MemFileSharedStorage>(__func__);
      reserve_pins(wd);
    }
    auto &owners = file.shared_storage->sharing_info_by_address_id;
    int64_t inserted = 0;
    for (const Pin &pin : out.pins) {
      if (!owners.add(pin.address, {pin.owner, pin.data})) {
        break;
      }
      ++inserted;
    }
    if (inserted == out.pins.size()) {
      for (const Pin &pin : out.pins) {
        file.shared_storage->size_by_address_id.add_new(pin.address, pin.bytes);
        OrderedPins::remember(file, pin);
        pin.owner->add_user();
        const size_t charge = pin.bytes / pin.owner->strong_users();
        file.size += charge;
        file.shared_storage->charge += charge;
      }
      return true;
    }
    while (inserted) {
      owners.remove(out.pins[--inserted].address);
    }
  }
  while (generated) {
    used.remove(registry_key(wd, stable_id_from_hint(hint + uint64_t(--generated))));
  }
  return false;
}

static bool publish(WriteData &wd, ID &id, Result &out)
{
  UndoSample publish_sample(UndoSample::Publish);
  if (!out.valid || !reserve(wd, id, out)) {
    return false;
  }
  if (TokenRanges::deferred(wd)) {
    TokenRanges::record(get_stable_pointer_hint_for_id(id, true), out.generated);
  }
  MemFileChunk *chunk = out.file.chunks.first();
  out.file.chunks.clear_no_delete();
  MemFile &file = *wd.mem.written_memfile;
  BLI_addtail(&file.chunks, chunk);
  file.size += out.file.size;
  if (out.reference) {
    if (chunk->is_identical) {
      out.reference->is_identical_future = true;
    }
    wd.mem.reference_current_chunk = static_cast<MemFileChunk *>(out.reference->next);
  }
  if (!probing) {
    id.recalc_up_to_undo_push = id.recalc_after_undo_push;
    id.recalc_after_undo_push = 0;
  }
  return true;
}

struct Stats {
  int64_t reused_objects = 0, shared_headers = 0;
  int64_t objects = 0, meshes = 0, collections = 0, fallback = 0, off_main = 0;
  double parallel = 0, join = 0, total = 0, barriers = 0;
  double material = 0, scene = 0, object = 0, collection = 0, cleanup = 0, dispatch = 0;
};

static thread_local Stats *measure = nullptr;

static bool enabled(const char *name)
{
  const char *value = std::getenv(name);
  return value && STREQ(value, "1");
}

#include "write_undo_pages.hh"

static void local_ids(WriteData &wd, const Vector<ID *> &ids)
{
  UndoSample range_sample(UndoSample::Range);
  Probe *fast = live_probe && live_probe->out == wd.mem.written_memfile ? live_probe : nullptr;
  std::unique_ptr<Encoder> fragment;
  auto serial = [&](ID *id) {
    /* Fragmented runs still contain ordinary objects. Recheck the complete
     * normalized header and both slot arrays at their serial position.
     * Do not skip a page, alter pin order or speculate across a callback. */
    if (fast && !fast->headers.is_empty() && !wd.validation_data.critical_error &&
        !wd.mem.reference_memfile->pages && write_ranges::audited(*id, true))
    {
      Result match;
      match.direct = true;
      match.reference = wd.mem.id_session_uid_mapping.lookup_default(id->session_uid, nullptr);
      if (reuse_object(wd, *id, match, true) && fast->claim(wd, match)) {
        if (measure) {
          ++measure->reused_objects;
        }
        return;
      }
      /* Reuse the range encoder between short runs. Its private maps
       * cannot be observed by a following unaudited callback. */
      const auto *ref = match.reference;
      const auto *next = ref ? static_cast<const MemFileChunk *>(ref->next) : nullptr;
      if (ref && (!next || next->id_session_uid != id->session_uid)) {
        if (!fragment) {
          fragment = std::make_unique<Encoder>(wd);
        }
        Result candidate;
        candidate.reference = match.reference;
        candidate.direct = true;
        fragment->encode(*id, candidate, true);
        const bool ordered = OrderedPins::active(*fast->out) && OrderedPins::current->source;
        if (candidate.valid && (ordered || probe_pins(candidate.pins, *wd.mem.reference_memfile)) &&
            fast->claim(wd, candidate, ordered))
        {
          ++fast->fragments;
          return;
        }
      }
    }
    UndoSample serial_sample(UndoSample::Barrier);
    const double start = measure ? BLI_time_now_seconds() : 0;
    write_id(&wd, id);
    if (measure) {
      const double elapsed = BLI_time_now_seconds() - start;
      measure->barriers += elapsed;
      switch (id->id_type()) {
        case ID_MA: measure->material += elapsed; break;
        case ID_OB: measure->object += elapsed; break;
        case ID_GR: measure->collection += elapsed; break;
        case ID_SCE: measure->scene += elapsed; break;
        default: break;
      }
    }
  };
  const int64_t minimum = fast ? 256 : write_ranges::minimum_file;
  if (!wd.use_memfile || ids.size() < minimum || stock() || wd.debug_dst ||
      wd.buffer.used_len || !BLI_thread_is_main() || BLI_task_scheduler_num_threads() < 2)
  {
    for (ID *id : ids) {
      serial(id);
    }
    return;
  }
  const auto &refs = wd.mem.id_session_uid_mapping;
  /* Avoid repeated growth of the three large tables during ordered publication.
   * The previous step is only a capacity hint. Never retain it or trust its keys. */
  const MemFile *previous = wd.mem.reference_memfile;
  if (fast) {
    fast->headers.resize(ids.size(), MemFileChunk{});
    if (previous->shared_storage && !OrderedPins::active(*fast->out)) {
      fast->borrowed.reserve(previous->shared_storage->sharing_info_by_address_id.size());
    }
  }
  if (!fast && !TokenRanges::deferred(wd) && previous && previous->shared_storage) {
    const int64_t hint = std::min<int64_t>(
        previous->shared_storage->sharing_info_by_address_id.size(), ids.size() * 8);
    wd.stable_address_ids.used_ids.reserve(hint + ids.size());
  }
  auto *pins = OrderedPins::active(*wd.mem.written_memfile) ? OrderedPins::current : nullptr;
  auto ordinary = [&](const int64_t first, const int64_t count) {
    struct ReleaseTimer {
      double start = 0;
      ~ReleaseTimer()
      {
        if (start) {
          measure->cleanup += BLI_time_now_seconds() - start;
        }
      }
    } cleanup;
    if (previous && previous->pages) {
      for (int64_t i = first; i < first + count; ++i) {
        const uint uid = ids[i]->session_uid;
        if (!refs.contains(uid)) {
          UndoHeaderPages::expand(*wd.mem.reference_memfile, &wd.mem);
          break;
        }
        UndoHeaderPages::open(wd.mem, uid);
      }
    }
    const double start = measure ? BLI_time_now_seconds() : 0;
    Array<Result> results(count);
    const double allocated = measure ? BLI_time_now_seconds() : 0;
    const bool profile = measure != nullptr;
    const bool ordered = fast && OrderedPins::active(*fast->out) && OrderedPins::current->source;
    /* Keep common layered meshes in one tile allocation. Larger sets use
     * Vector's ordinary spill path. Objects don't need extra pin capacity. */
    const bool layered = ordered && pins->pooled && ids[first]->id_type() == ID_ME;
    Array<Vector<Pin, 16>> slices(layered ? count : 0);
    const bool probe = probing; /* TLS on the calling thread only. */
    write_ranges::parallel(count, [&](const IndexRange range) {
      UndoSample worker_sample(UndoSample::Callback);
      Encoder encoder(wd);
      const bool off_main = profile && !BLI_thread_is_main();
      for (const int64_t i : range) {
        ID &id = *ids[first + i];
        Result &out = results[i];
        if (wd.mem.reference_memfile) {
          out.reference = refs.lookup_default(id.session_uid, nullptr);
          if (!out.reference) {
            /* For an insertion stock tries the current sequential cursor. */
            continue;
          }
        }
        out.direct = fast != nullptr;
        if (layered) {
          out.probe_slice = &slices[i];
        }
        if (!reuse_object(wd, id, out, probe)) {
          encoder.encode(id, out, probe);
        }
        else {
          out.reused_object = true;
        }
        if (fast && !ordered && out.valid) {
          out.valid = probe_pins(out.pins, *previous);
        }
        out.off_main = off_main;
      }
    });
    const double joined = measure ? BLI_time_now_seconds() : 0;
    UndoSample join_sample(UndoSample::Join);
    if (!fast) {
      reserve_pins(wd);
    }
    constexpr int n = PageCheck::count;
    bool pack = false;
    MemFileChunk *before = nullptr;
    int64_t pin_start = 0;
    for (const int64_t i : results.index_range()) {
      if (i % n == 0) {
        pack = !fast && pins && pins->pooled && pins->source && i + n <= count;
        if (pack) {
          before = pins->file.chunks.last();
          pin_start = pins->matched;
        }
      }
      ID *id = ids[first + i];
      if (wd.validation_data.critical_error ||
          !(fast ? results[i].valid && fast->claim(wd, results[i], ordered) : publish(wd, *id, results[i])))
      {
        pack = false;
        write_id(&wd, id); /* Fallback already timed inside the join. */
        if (measure) {
          ++measure->fallback;
        }
      }
      else if (measure) {
        measure->reused_objects += results[i].reused_object;
        measure->off_main += results[i].off_main;
        switch (id->id_type()) {
          case ID_OB:
            ++measure->objects;
            break;
          case ID_ME:
            ++measure->meshes;
            break;
          default:
            ++measure->collections;
            break;
        }
      }
      if (pack && (i + 1) % n == 0 && pins->source) {
        PageCheck::pack(*pins, before, pin_start);
      }
    }
    if (measure) {
      if (enabled("MIXAR_UNDO_DETAIL")) {
        std::fprintf(stderr,
                     "UNDO_RANGE type=%d n=%lld setup=%.3f parallel=%.3f publish=%.3f\n",
                     int(ids[first]->id_type()), static_cast<long long>(count),
                     (allocated - start) * 1000, (joined - allocated) * 1000,
                     (BLI_time_now_seconds() - joined) * 1000);
      }
      measure->parallel += joined - start;
      cleanup.start = BLI_time_now_seconds();
      measure->join += cleanup.start - joined;
    }
  };
  auto batch = [&](int64_t first, int64_t count) {
    if (pins && pins->pooled && pins->source && previous->pages &&
        (fast || TokenRanges::deferred(wd)))
    {
      publish_pages(wd, ids, first, count, *pins, ordinary);
    }
    else {
      ordinary(first, count);
    }
  };
  const double start = measure ? BLI_time_now_seconds() : 0;
  const char *policy = std::getenv("MIXAR_UNDO_WALK");
  /* A page is keyed by the first UID of a history-writer tile. A
   * probe-only callback can join two history ranges, shifting every
   * following tile and forcing ordinary() to expand the dictionary. */
  const bool compact = fast && previous && previous->pages;
  write_ranges::ordered(ids,
                        batch,
                        serial,
                        compact && !(policy && STREQ(policy, "0")),
                        fast && !compact ? write_ranges::grain / 2 : write_ranges::minimum_run,
                        fast && !compact);
  if (measure) {
    measure->dispatch = BLI_time_now_seconds() - start - measure->parallel - measure->join -
                        measure->barriers - measure->cleanup;
  }
  if (fast && checking) {
    fast->expand(*previous);
  }
}

}  // namespace undo_encode
