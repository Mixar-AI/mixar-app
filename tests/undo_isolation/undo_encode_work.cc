/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "../../src/source/blender/blenkernel/BKE_undo_sample.hh"
#include "undo_encode_stubs.hh"
#include "undo_fixture_clock.hh"

namespace blender {
#define IndexRange(size) Range(size)
#include "write_undo_capture.hh"
namespace undo_encode {
static bool reuse_object(const WriteData &, ID &, Result &, bool) { return false; }
}
#include "write_undo_parallel.hh"
#undef IndexRange
namespace undo_encode {
bool verify_detached(MemFile *, MemFile &, const MemFile &, uint32_t &) { return true; }
}
#include "write_undo_check.hh"

static std::atomic<int> calls = 0;
static bool corrupt = false;
void callback(BlendWriter *writer, ID *copy, const void *original)
{
  ++calls;
  assert(original != copy);
  WriteData &wd = *writer->wd;
  if (copy->type == ID_MA || copy->adt || copy->system_properties) {
    assert(BLI_thread_is_main());
  }
  int value = copy->value;
  if (copy->array) {
    auto *owner = copy->array;
    const uint64_t key = uint64_t(owner);
    const UndoPin pin{key, owner, owner, 8};
    if (!undo_encode::Capture::record(wd, owner, owner, 8) &&
        !undo_encode::OrderedPins::accept(*wd.mem.written_memfile, &pin, 1))
    {
      auto &store = wd.mem.written_memfile->shared_storage;
      if (!store) {
        store = new MemFileSharedStorage;
      }
      if (!undo_encode::borrowed_pin(wd, key) && store->sharing_info_by_address_id.add(key, {owner, owner})) {
        owner->add_user();
        store->size_by_address_id.add_new(key, 8);
      }
      else {
        value += 100;
      }
    }
    assert(wd.stable_address_ids.used_ids.add(
        undo_encode::registry_key(wd, stable_id_from_hint(wd.stable_address_ids.next_id_hint++))));
  }
  if (corrupt && undo_encode::Capture::current) {
    ++value;
  }
  int bytes[] = {value, copy->recalc_up_to_undo_push, int(copy->session_uid), 0,
                 copy->recalc_after_undo_push};
  if (undo_encode::Capture::compare(wd, bytes, sizeof(bytes))) {
    return;
  }
  auto *chunk = new MemFileChunk;
  chunk->id_session_uid = copy->session_uid;
  chunk->size = sizeof(bytes);
  MemFileChunk scratch;
  auto *ref = undo_encode::Probe::reference(wd, scratch);
  if (ref && ref->size == sizeof(bytes) && !memcmp(bytes, ref->buf, sizeof(bytes))) {
    chunk->buf = ref->buf;
    chunk->is_identical = ref->is_identical_future = true;
  }
  else {
    auto *data = new char[sizeof(bytes)];
    memcpy(data, bytes, sizeof(bytes));
    chunk->buf = data;
  }
  BLI_addtail(&wd.mem.written_memfile->chunks, chunk);
}
void write_id(WriteData *wd, ID *id)
{
  assert(BLI_thread_is_main());
  if (!undo_encode::serial_replay && !undo_encode::probing) {
    id->recalc_up_to_undo_push = id->recalc_after_undo_push;
    id->recalc_after_undo_push = 0;
  }
  ID copy = *id;
  BlendWriter writer{wd};
  mywrite_id_begin(wd, id);
  wd->mem.reference_current_chunk = wd->mem.id_session_uid_mapping.lookup_default(id->session_uid,
                                                                                  nullptr);
  callback(&writer, &copy, id);
}
bool write_file_handle(
    Main *main, void *, const char *, MemFile *prev, MemFile *out, int, bool, void *, void *)
{
  WriteData wd{};
  wd.mem.written_memfile = out;
  wd.mem.reference_memfile = prev;
  if (prev) {
    for (auto &c : prev->chunks) {
      wd.mem.id_session_uid_mapping.add(c.id_session_uid, &c);
    }
  }
  undo_encode::TokenRanges ranges(wd, !undo_encode::stock() && !undo_encode::probing);
  undo_encode::local_ids(wd, main->ids);
  return false;
}
}  // namespace blender

#include "undo_page_work.hh"
int main()
{
  using namespace blender;
  {
    /* An all-hit range never needs a writer buffer. */
    WriteData source{};
    int allocated = 0;
    for (int i = 0; i < 32; ++i) {
      undo_encode::Encoder encoder(source);
      allocated += encoder.wd.buffer.buf != nullptr;
    }
    assert(allocated == 0);
  }
  {
    ImplicitSharingInfo a, b;
    const UndoPin pins[] = {{1, &a, &a, 16}, {2, &b, &b, 8}};
    MemFile base{}, same{}, short_file{}, collision{};
    base.shared_storage = new MemFileSharedStorage;
    base.shared_storage->pooled = true;
    base.shared_storage->charge = 12;
    for (auto pin : pins) {
      base.shared_storage->order.append(pin);
      base.shared_storage->sharing_info_by_address_id.add_new(pin.address, {pin.owner, pin.data});
      base.shared_storage->size_by_address_id.add_new(pin.address, pin.bytes);
      pin.owner->add_user();
    }
    using undo_encode::OrderedPins;
    for (int count : {1, 2}) {
      MemFile failed{};
      base.shared_storage->pooled = false;
      {
        OrderedPins attempt(failed, &base, true);
        assert(attempt.accept(failed, pins, count));
        assert(a.users == 3 && b.users == 2 + (count == 2));
        /* Abandon a write without a finish call. */
      }
      assert(!failed.shared_storage && a.users == 2 && b.users == 2);
      base.shared_storage->pooled = true;
    }
    {
      OrderedPins order(same, &base);
      assert(order.accept(same, pins, 2));
      order.finish();
      assert(same.shared_storage == base.shared_storage && same.size == 12 && a.users == 2 && b.users == 2);
    }
    {
      OrderedPins order(short_file, &base);
      assert(order.accept(short_file, pins, 1));
      order.finish();
      assert(short_file.shared_storage != base.shared_storage);
      assert(short_file.shared_storage->sharing_info_by_address_id.size() == 1);
    }
    {
      OrderedPins order(collision, &base);
      assert(order.accept(collision, pins, 1));
      assert(!order.accept(collision, pins, 1));
      order.finish();
      assert(collision.shared_storage->sharing_info_by_address_id.contains(1));
    }
    for (const UndoPin altered : {UndoPin{2, &a, &a, 16}, UndoPin{1, &b, &a, 16},
                                  UndoPin{1, &a, &b, 16}, UndoPin{1, &a, &a, 8}}) {
      MemFile changed{};
      OrderedPins order(changed, &same);
      assert(!order.accept(changed, &altered, 1));
      order.finish();
      assert(!changed.shared_storage);
    }
    BLO_memfile_free(&base);
    assert(same.shared_storage->files == 1 && b.users == 2);
    BLO_memfile_free(&same);
    BLO_memfile_free(&short_file);
    BLO_memfile_free(&collision);
    assert(a.users == 1 && b.users == 1);
  }
  Main scene;
  constexpr int n = 4096;
  std::vector<ID> ids(n);
  std::vector<ImplicitSharingInfo> arrays(n);
  for (int i = 0; i < n; i++) {
    ID &id = ids[i];
    id.session_uid = i + 1;
    id.type = i < 2000 ? ID_OB : ID_ME;
    id.value = i;
    if (id.type == ID_ME) {
      id.array = &arrays[i];
    }
    if (i < 50) {
      scene.ids.append(&id);
    }
  }
  for (ID id : {ids.front(), ids.back()}) {
    id.library_weak_reference = true;
    assert(!write_ranges::audited(id) && write_ranges::audited(id, true));
    id.override_library = true;
    assert(!write_ranges::audited(id, true));
  }
  IDProperty prop;
  prop.type = IDP_GROUP;
  prop.data.group.emplace_back();
  auto &child = prop.data.group.front();
  assert(write_ranges::properties_safe(&prop));
  child.type = IDP_ARRAY;
  child.subtype = IDP_GROUP;
  assert(!write_ranges::properties_safe(&prop));
  child.type = IDP_IDPARRAY;
  assert(!write_ranges::properties_safe(&prop));
  ids[500].system_properties = &prop;
  MemFile tiny{};
  write_file_handle(&scene, nullptr, "", nullptr, &tiny, 0, false, nullptr, nullptr);
  assert(!batches && calls == 50);
  BLO_memfile_free(&tiny);
  for (int i = 50; i < n; i++) {
    scene.ids.append(&ids[i]);
  }
  ids[1024].type = ID_MA;
  ids[1025].adt = true;
  ids[3000].array = ids[2000].array;
  // Probe a collision after a successful insertion. No partial reservation can leak.
  {
    WriteData wd{};
    undo_encode::Result out;
    out.generated = 2;
    auto &used = wd.stable_address_ids.used_ids;
    uint64_t hint = get_stable_pointer_hint_for_id(ids[0], true);
    auto key = [&](int i) { return undo_encode::registry_key(wd, stable_id_from_hint(hint + i)); };
    used.add(key(1));
    assert(!undo_encode::reserve(wd, ids[0], out));
    assert(used.size() == 1 && used.contains(key(1)));
    // Raw callbacks cannot execute speculatively and a second chunk aborts.
    undo_encode::Capture capture(wd, out);
    int value = 1;
    assert(undo_encode::Capture::record(wd, &value, nullptr, sizeof(value)));
    assert(wd.validation_data.critical_error && out.pins.is_empty());
    assert(!undo_encode::Capture::overflow(wd));
    BLI_addtail(&out.file.chunks, new MemFileChunk);
    assert(undo_encode::Capture::overflow(wd));
  }
  // A long serial callback must see all prior worker tokens on overflow.
  {
    WriteData wd{};
    undo_encode::TokenRanges ranges(wd, true);
    undo_encode::Result out;
    out.generated = 512;
    auto &used = wd.stable_address_ids.used_ids;
    const uint64_t start = get_stable_pointer_hint_for_id(ids[1], true);
    assert(undo_encode::reserve(wd, ids[1], out));
    ranges.record(start, out.generated);
    ranges.check(wd, start + 511, ids[1].session_uid, stable_id_from_hint);
    assert(used.size() == 0);
    ranges.check(wd, start, ids[0].session_uid, stable_id_from_hint);
    assert(used.size() == 512 && !ranges.deferred(wd));
    assert(!undo_encode::reserve(wd, ids[1], out));
  }
  MemFile base{}, next{}, oracle{};
  undo_encode::Stats stats;
  undo_encode::measure = &stats;
  calls = 0;
  write_file_handle(&scene, nullptr, "", nullptr, &base, 0, false, nullptr, nullptr);
  assert(stats.meshes == n - 2001 && stats.objects == 1997 && stats.fallback == 2);
  assert(calls == n + 1 && batches == 2 && arrays[2000].users == 2);
  for (auto &chunk : base.chunks) {
    chunk.is_identical_future = false;
  }
  ids[99].recalc_after_undo_push = 3;
  ids[99].value++;
  std::swap(scene.ids[14], scene.ids[54]);
  write_file_handle(&scene, nullptr, "", &base, &next, 0, false, nullptr, nullptr);
  assert(ids[99].recalc_up_to_undo_push == 3 && !ids[99].recalc_after_undo_push);
  int shared = 0;
  for (auto &chunk : base.chunks) {
    shared += chunk.is_identical_future;
  }
  assert(shared == n - 1);
  undo_encode::serial_replay = true;
  write_file_handle(&scene, nullptr, "", &base, &oracle, 0, false, nullptr, nullptr);
  undo_encode::serial_replay = false;
  uint32_t uid = 0;
  assert(STREQ(undo_encode::compare_files(next, oracle, uid), "ok"));
  oracle.chunks.first()->is_identical = false;
  assert(STREQ(undo_encode::compare_files(next, oracle, uid), "sharing"));
  oracle.chunks.first()->is_identical = true;
  BLO_memfile_free(&oracle);
  BLO_memfile_free(&next);
  undo_encode::measure = nullptr;
  for (auto &chunk : base.chunks) {
    chunk.is_identical_future = false;
  }
  ids[128].session_uid = n + 1;  // No predecessor. Must use the serial cursor.
  MemFile verified{};
  assert(undo_encode::write_checked(&scene, &base, &verified, 0));
  shared = 0;
  for (auto &chunk : base.chunks) {
    shared += chunk.is_identical_future;
  }
  assert(shared == n - 2);
  BLO_memfile_free(&verified);
  ids[500].recalc_after_undo_push = 29; // Serial barrier.
  ids[600].recalc_after_undo_push = 7; // Worker.
  ids[777].value++; // Neither tagged nor pushed.
  for (auto &chunk : base.chunks) {
    chunk.is_identical_future = chunk.id_session_uid % 3 == 0;
  }
  const auto bits = undo_encode::future_bits(&base);
  const int prior_batches = batches;
  MemFile probe{};
  Vector<MemFileChunk> headers;
  assert(undo_encode::live_file(&scene, &base, &probe, 0, headers));
  assert(bits.as_span() == undo_encode::future_bits(&base).as_span());
  assert(ids[500].recalc_after_undo_push == 29 && ids[600].recalc_after_undo_push == 7);
  int hits = 0;
  for (const auto &chunk : probe.chunks) {
    if (chunk.id_session_uid == 778) {
      assert(!chunk.is_identical);
      ++hits;
    }
  }
  assert(hits == 1);
  if (!undo_encode::enabled("MIXAR_UNDO_SERIAL")) {
    assert(headers.size() == n && headers[3500].buf);
    int duplicate = 0;
    for (const auto &chunk : probe.chunks) {
      if (chunk.id_session_uid == 3001) {
        memcpy(&duplicate, chunk.buf, sizeof(duplicate));
      }
    }
    assert(duplicate == 3100);
  }
  undo_encode::Probe::unlink(&probe, headers);
  BLO_memfile_free(&probe);
  batches = prior_batches;
  BLO_memfile_free(&base);
  assert(arrays[2000].users == 1);
  corrupt = true;
  MemFile checked{};
  assert(undo_encode::write_checked(&scene, nullptr, &checked, 0));
  int value;
  memcpy(&value, checked.chunks.first()->buf, sizeof(value));
  if (undo_encode::enabled("MIXAR_UNDO_SERIAL")) {
    assert(batches == 4);  // Only the two earlier calls to the underlying dispatcher.
  }
  else {
    assert(batches == 8);
  }
  assert(value == int(!undo_encode::enabled("MIXAR_UNDO_VERIFY") && !undo_encode::enabled("MIXAR_UNDO_SERIAL"))); /* A verification mismatch retains the serial output. */
  BLO_memfile_free(&checked);
  if (!undo_encode::enabled("MIXAR_UNDO_SERIAL")) {
    /* Short independent runs can use workers on a probe only. */
    corrupt = false;
    Main split;
    std::vector<ID> items(585);
    for (int i = 0; i < int(items.size()); ++i) {
      items[i].type = i % 192 == 191 ? ID_MA : ID_OB;
      items[i].session_uid = i + 1;
      split.ids.append(&items[i]);
    }
    MemFile previous{}, fresh{};
    int start = batches;
    write_file_handle(&split, nullptr, "", nullptr, &previous, 0, false, nullptr, nullptr);
    assert(batches == start);
    assert(undo_encode::live_file(&split, &previous, &fresh, 0, headers));
    assert(batches == start + 3);
    /* Nine trailing objects share a private encoder after the last barrier. */
    assert(headers.size() == int64_t(items.size()) && headers[581].buf && !headers[582].buf);
    for (const auto &chunk : fresh.chunks) {
      assert(chunk.is_identical);
    }
    undo_encode::Probe::unlink(&fresh, headers);
    BLO_memfile_free(&fresh);
    BLO_memfile_free(&previous);
  }
  if (std::getenv("MIXAR_UNDO_PROFILE")) {
    corrupt = false;
    exercise_pages();
    Main large;
    std::vector<ID> items(60000);
    std::vector<ImplicitSharingInfo> pins(30000);
    for (int i = 0; i < 60000; ++i) {
      items[i].type = i < 30000 ? ID_OB : ID_ME;
      items[i].session_uid = i + 1;
      if (i >= 30000) {
        items[i].array = &pins[i - 30000];
      }
      large.ids.append(&items[i]);
    }
    MemFile previous{};
    write_file_handle(&large, nullptr, "", nullptr, &previous, 0, false, nullptr, nullptr);
    for (int i = 0; i < 5; ++i) {
      FixtureClock clock;
      calls = 0;
      MemFile fresh{};
      assert(undo_encode::live_file(&large, &previous, &fresh, 0, headers));
      clock.mark("live_encode_60k");
      assert(calls == 60000 * (1 + int(undo_encode::enabled("MIXAR_UNDO_VERIFY"))));
      for (const auto &c : fresh.chunks) {
        assert(c.is_identical);
      }
      if (!undo_encode::enabled("MIXAR_UNDO_SERIAL") && !undo_encode::enabled("MIXAR_UNDO_VERIFY")) {
        assert(!fresh.shared_storage && headers.size() == 60000 && headers.back().buf);
      }
      undo_encode::Probe::unlink(&fresh, headers);
      BLO_memfile_free(&fresh);
      clock.mark("live_release_60k");
    }
    // Internal (pre) compares with the last physical memfile, even
    // when the tab has just undone a move and discarded that state.
    items[0].value++;
    calls = 0;
    MemFile pre{};
    FixtureClock clock;
    write_file_handle(&large, nullptr, "", &previous, &pre, 0, false, nullptr, nullptr);
    clock.mark("internal_pre_60k");
    assert(calls == 60000);
    int common = 0;
    for (const auto &chunk : pre.chunks) {
      common += chunk.is_identical;
    }
    assert(common == 59999);
    for (const auto &pin : pins) {
      assert(pin.strong_users() == 3);
    }
    BLO_memfile_free(&pre);
    BLO_memfile_free(&previous);
  }
}
