/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

namespace undo_encode {

/* Test only. Compare the entire stream including header, UI, linked IDs and
 * DNA, even for callbacks that have no parallel specialization. Shared bytes
 * are external to the stream: require the very same pinned allocation. */
static const char *compare_files(const MemFile &actual, const MemFile &serial, uint32_t &uid)
{
  const MemFileChunk *a = actual.chunks.first(), *b = serial.chunks.first();
  while (a && b) {
    uid = a->id_session_uid;
    if (uid != b->id_session_uid || a->size != b->size) {
      return "layout";
    }
    if (a->is_identical != b->is_identical || a->is_identical_future != b->is_identical_future ||
        (a->is_identical && a->buf != b->buf))
    {
      return "sharing";
    }
    if (a->buf != b->buf && memcmp(a->buf, b->buf, a->size)) {
      return "bytes";
    }
    a = static_cast<const MemFileChunk *>(a->next);
    b = static_cast<const MemFileChunk *>(b->next);
  }
  uid = 0;
  if (a || b) {
    return "length";
  }
  const auto *x = actual.shared_storage, *y = serial.shared_storage;
  if (!x || !y) {
    return x == y ? "ok" : "storage";
  }
  if (x->sharing_info_by_address_id.size() != y->sharing_info_by_address_id.size() ||
      x->size_by_address_id != y->size_by_address_id)
  {
    return "arrays";
  }
  for (const auto item : x->sharing_info_by_address_id.items()) {
    const auto *ref = y->sharing_info_by_address_id.lookup_ptr(item.key);
    if (!ref || ref->data != item.value.data || ref->sharing_info != item.value.sharing_info) {
      return "pin";
    }
  }
  /* size is a memory estimate divided by the current number of users,
   * necessarily different while both memfiles own the same shared data. */
  return "ok";
}

static Vector<uint8_t> future_bits(MemFile *file)
{
  Vector<uint8_t> result;
  if (file) {
    for (const MemFileChunk &chunk : file->chunks) {
      const int n = UndoHeaderPages::find(*file, chunk.id_session_uid) ? UndoHeaderPage::count : 1;
      for (int j = 0; j < n; ++j) {
        result.append(uint8_t(chunk.is_identical_future));
      }
    }
  }
  return result;
}

static void restore_future(MemFile *file, const Vector<uint8_t> &bits)
{
  if (file) {
    int64_t i = 0;
    for (MemFileChunk &chunk : file->chunks) {
      chunk.is_identical_future = bits[i++] != 0;
    }
  }
}

/* REND and GLOB include stack addresses. Keep both passes at the same
 * call depth and in the same writer frame, including optimized builds. */
static BLI_NOINLINE bool write_once(Main *main, MemFile *previous, MemFile *file, int flags)
{
  return !write_file_handle(main, nullptr, "", previous, file, flags, false, nullptr, nullptr);
}

static bool write_checked(Main *main, MemFile *previous, MemFile *current, int flags)
{
  const bool saved_serial = force_serial;
  force_serial = enabled("MIXAR_UNDO_SERIAL");
  const bool verify = enabled("MIXAR_UNDO_VERIFY") && BLI_thread_is_main() && !serial_replay;
  if (force_serial || (probing && !live_probe) || enabled_legacy_pages()) {
    BLO_memfile_expand(previous);
  }
  const bool profile = verify || enabled("MIXAR_UNDO_PROFILE");
  if (!profile) {
    const bool ok = write_once(main, previous, current, flags);
    if (probing && previous && !UndoHeaderPages::paired(*previous, *current)) {
      BLO_memfile_expand(previous);
      BLO_memfile_expand(current);
    }
    force_serial = saved_serial;
    return ok;
  }
  Stats stats;
  Stats *saved = measure;
  const auto initial = verify ? future_bits(previous) : Vector<uint8_t>();
  measure = &stats;
  const double start = BLI_time_now_seconds();
  checking = verify;
  const bool success = write_once(main, previous, current, flags);
  checking = false;
  if (probing && previous && (verify || !UndoHeaderPages::paired(*previous, *current))) {
    BLO_memfile_expand(previous);
    BLO_memfile_expand(current);
  }
  stats.total = BLI_time_now_seconds() - start;
  measure = saved;
  const char *result = success ? "profile" : "write-error";
  uint32_t uid = 0;
  if (verify && success) {
    BLO_memfile_expand(previous);
    /* Keep the compressed step for the next checked push. The comparison
     * borrows the exact uncompressed list, including every directional bit. */
    if (current->pages) {
      for (const auto &entry : current->pages->runs.values()) {
        UndoHeaderPages::unpack(*current, entry, nullptr);
      }
    }
    const auto after = future_bits(previous);
    restore_future(previous, initial);
    MemFile serial{};
    /* Replay the counters already advanced by the first pass, including
     * embedded IDs. Never advance them a second time. */
    const double oracle_start = BLI_time_now_seconds();
    serial_replay = true;
    const bool ok = write_once(main, previous, &serial, flags);
    serial_replay = false;
    result = ok ? compare_files(*current, serial, uid) : "oracle-error";
    if (STREQ(result, "ok") && future_bits(previous).as_span() != after.as_span()) {
      result = "future";
    }
    if (STREQ(result, "ok") && !force_serial && !probing &&
        !verify_detached(previous, *current, serial, uid))
    {
      result = "detached";
      restore_future(previous, after);
    }
    if (current->pages) {
      for (const auto &entry : current->pages->runs.values()) {
        for (int i = 1; i < UndoHeaderPage::count; ++i) {
          auto *drop = static_cast<MemFileChunk *>(entry.anchor->next);
          BLI_remlink(&current->chunks, drop);
          MEM_delete(drop);
        }
      }
    }
    if (ok && !STREQ(result, "ok")) {
      /* Keep the serial result and its reference flags on disagreement. */
      if (live_probe && live_probe->out == current) {
        Probe::unlink(current, live_probe->headers);
      }
      BLO_memfile_free(current);
      *current = serial;
      serial = {};
    }
    else if (!ok) {
      restore_future(previous, after);
    }
    BLO_memfile_free(&serial);
    std::fprintf(stderr, "UNDO_PROFILE writer_oracle ms=%.3f\n",
                 (BLI_time_now_seconds() - oracle_start) * 1000);
  }
  if (success && !probing && enabled("MIXAR_UNDO_PROFILE")) {
    BLO_memfile_profile_step(*current);
  }
  if (verify && probing) {
    restore_future(previous, initial);
  }
  std::fprintf(stderr,
               "MIXAR_UNDO_ENCODE result=%s uid=%u objects=%lld meshes=%lld collections=%lld "
               "fallback=%lld off_main=%lld workers_ms=%.3f join_ms=%.3f total_ms=%.3f probe=%d\n",
               result,
               uid,
               static_cast<long long>(stats.objects),
               static_cast<long long>(stats.meshes),
               static_cast<long long>(stats.collections),
               static_cast<long long>(stats.fallback),
               static_cast<long long>(stats.off_main),
               stats.parallel * 1000,
               stats.join * 1000,
               stats.total * 1000,
               int(probing));
  std::fprintf(stderr,
               "UNDO_PROFILE reused_objects=%lld barriers_ms=%.3f writer_other_ms=%.3f\n",
               static_cast<long long>(stats.reused_objects),
               stats.barriers * 1000,
               (stats.total - stats.join - stats.parallel - stats.barriers) * 1000);
  if (profile) {
    std::fprintf(stderr,
                 "UNDO_PROFILE material_ms=%.3f scene_ms=%.3f object_ms=%.3f collection_ms=%.3f "
                 "release_ms=%.3f dispatch_ms=%.3f\n",
                 stats.material * 1000, stats.scene * 1000, stats.object * 1000,
                 stats.collection * 1000, stats.cleanup * 1000, stats.dispatch * 1000);
    std::fprintf(stderr, "UNDO_PROFILE shared_headers=%lld shared_pins=%d\n",
                 static_cast<long long>(stats.shared_headers),
                 int(previous && current->shared_storage &&
                     previous->shared_storage == current->shared_storage));
  }
  std::fflush(stderr);
  force_serial = saved_serial;
  return success;
}

/* Use the step as a read-only dictionary. Undo (including redo) can probe
 * from the middle of a chain. Restore its exact successor bits on all exits. */
static bool live_file(Main *main,
                      MemFile *source,
                      MemFile *out,
                      int flags,
                      Vector<MemFileChunk> &headers,
                      const Vector<ID *> *ids = nullptr,
                      const Vector<ID *> *linked_ids = nullptr)
{
  if (!BLI_thread_is_main() || probing || serial_replay || !source) {
    return false;
  }
  BLO_memfile_begin_probe(out);
  Probe fast(headers, out);
  fast.ids = ids;
  fast.linked_ids = linked_ids;
  live_probe = &fast;
  probing = true;
  const bool ok = write_checked(main, source, out, flags);
  probing = false;
  live_probe = nullptr;
  if (enabled("MIXAR_UNDO_PROFILE")) {
    std::fprintf(stderr,
                 "UNDO_PROFILE probe_pinned_bytes=%zu pinned_blocks=%zu fragment_hits=%zu "
                 "pin_layout_miss_bytes=%zu\n",
                 fast.pinned_bytes, fast.pinned_blocks, fast.fragments, fast.compared_bytes);
  }
  if (fast.skipped_owners && enabled("MIXAR_UNDO_PROFILE")) {
    std::fprintf(stderr, "UNDO_PROFILE removed_owner_only=%zu\n", fast.skipped_owners);
  }
  return ok;
}

}  // namespace undo_encode
