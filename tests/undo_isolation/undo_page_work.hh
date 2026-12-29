/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

/* Exercise the same publication path with one physical owner and several
 * independent consumers. Drop the middle borrower before reading the tail. */
static void exercise_pages()
{
  using namespace blender;
  using namespace blender::undo_encode;
  Main main;
  constexpr int n = 4096;
  /* A weak reference is a barrier on history pushes but would be
   * eligible in a standalone live range. It must not shift page zero. */
  ID barrier{};
  barrier.session_uid = n + 1;
  barrier.type = ID_OB;
  barrier.library_weak_reference = true;
  main.ids.append(&barrier);
  std::vector<ID> items(n);
  std::vector<ImplicitSharingInfo> pins(n);
  for (int i = 0; i < n; ++i) {
    items[i].session_uid = i + 1;
    items[i].type = ID_ME;
    items[i].array = &pins[i];
    main.ids.append(&items[i]);
  }
  auto push = [&](MemFile &file, MemFile *prev) {
    calls = 0;
    OrderedPins ordered(file, prev);
    write_file_handle(&main, nullptr, "", prev, &file, 0, false, nullptr, nullptr);
    ordered.finish();
    assert(calls >= n);
  };
  MemFile base{}, second{}, third{}, fourth{};
  push(base, nullptr);
  push(second, &base);
  assert(second.pages && second.pages->runs.size() == n / PageCheck::count);
  auto probe = [&](bool changed) {
    second.chunks.first()->is_identical_future = false;
    MemFile fresh{};
    Vector<MemFileChunk> headers;
    Probe test(headers, &fresh);
    OrderedPins ordered(fresh, &second);
    live_probe = &test;
    probing = true;
    write_file_handle(&main, nullptr, "", &second, &fresh, 0, false, nullptr, nullptr);
    probing = false;
    live_probe = nullptr;
    ordered.finish();
    assert(UndoHeaderPages::paired(second, fresh));
    assert(fresh.pages->runs.size() == size_t(n / PageCheck::count - int(changed)));
    assert(test.used == n / PageCheck::count + (changed ? PageCheck::count - 2 : 0));
    assert(!second.chunks.first()->is_identical_future);
    if (changed) {
      assert(!UndoHeaderPages::find(fresh, 257));
      assert(items[280].recalc_after_undo_push == 7);
    }
    Probe::unlink(&fresh, headers);
    BLO_memfile_free(&fresh);
  };
  probe(false);
  items[280].value++;
  items[280].recalc_after_undo_push = 7;
  probe(true);
  items[280].recalc_after_undo_push = 0;
  push(third, &second);
  assert(third.pages && third.pages->runs.size() == n / PageCheck::count - 1);
  assert(base.shared_storage == third.shared_storage && base.shared_storage->files == 3);
  for (const auto &pin : pins) {
    assert(pin.strong_users() == 2);
  }
  BLO_memfile_free(&second);
  ImplicitSharingInfo changed;
  items[1752].array = &changed;
  push(fourth, &third);
  assert(fourth.shared_storage != third.shared_storage);
  assert(changed.strong_users() == 2 && pins[1752].strong_users() == 2);
  assert(pins.front().strong_users() == 3);
  BLO_memfile_expand(&third);
  BLO_memfile_expand(&fourth);
  int i = 0;
  for (auto &chunk : third.chunks) {
    if (chunk.id_session_uid == barrier.session_uid)
      continue;
    assert(chunk.id_session_uid == uint(i + 1));
    int value;
    memcpy(&value, chunk.buf, sizeof(value));
    assert(value == (i == 280));
    ++i;
  }
  assert(i == n);
  BLO_memfile_free(&fourth);
  BLO_memfile_free(&third);
  BLO_memfile_free(&base);
  assert(changed.strong_users() == 1);
  for (const auto &pin : pins) {
    assert(pin.strong_users() == 1);
  }
}
