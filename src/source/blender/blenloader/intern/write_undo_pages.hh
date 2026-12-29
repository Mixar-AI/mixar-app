/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

/* Inside undo_encode. Pages are created only after conventional publication
 * proved both buffer identity and unique first-use order. On subsequent pushes
 * workers read the live callbacks against that page and its slice of pins.
 * The join needs just the slice endpoints, never a per-array ownership pass. */
struct PageCheck {
  static constexpr int count = UndoHeaderPage::count;
  const UndoHeaderPages::Entry *entry = nullptr;
  int64_t generated[count];
  int reused = 0;
  bool valid = false;
  bool off_main = false;

  void compare(WriteData &wd, Encoder &encoder, ID *const *ids,
               const MemFileSharedStorage &source, const bool probe)
  {
    const auto &page = *entry->page;
    int64_t offset = page.pin_start;
    if (offset < 0 || page.pin_end > source.order.size()) {
      return;
    }
    for (int j = 0; j < count; ++j) {
      ID &id = *ids[j];
      if (id.session_uid != page.chunks[j].id_session_uid) {
        return;
      }
      Result out;
      /* Direct comparison never modifies the reference, even on failure. */
      out.reference = const_cast<MemFileChunk *>(&page.chunks[j]);
      out.direct = true;
      out.expected = source.order.data() + offset;
      out.limit = source.order.data() + page.pin_end;
      if (reuse_object(wd, id, out, probe)) {
        ++reused;
      }
      else {
        encoder.encode(id, out, probe);
      }
      if (!out.valid) {
        return;
      }
      offset = out.expected - source.order.data();
      generated[j] = out.generated;
    }
    valid = offset == page.pin_end;
  }

  bool commit(WriteData &wd, ID *const *ids, OrderedPins &pins)
  {
    if (!valid || !pins.source || (!probing && !TokenRanges::deferred(wd)) ||
        pins.matched != entry->page->pin_start || wd.validation_data.critical_error)
    {
      return false;
    }
    pins.matched = entry->page->pin_end;
    if (probing) {
      /* The entire live range and its pin slice matched. Only advance the probe.
       * Do not publish recalc counters or overwrite a redo step's future bits. */
      auto &probe = *live_probe;
      MemFileChunk &anchor = probe.headers[probe.used++];
      anchor = *entry->anchor;
      anchor.next = anchor.prev = nullptr;
      anchor.is_identical = anchor.is_identical_future = true;
      BLI_addtail(&pins.file.chunks, &anchor);
      UndoHeaderPages::append(pins.file, &anchor, entry->page);
      wd.mem.reference_current_chunk = static_cast<MemFileChunk *>(entry->anchor->next);
      if (checking) {
        entry->anchor->is_identical_future = true;
      }
      return true;
    }
    for (int j = 0; j < count; ++j) {
      ID &id = *ids[j];
      if (generated[j]) {
        TokenRanges::record(get_stable_pointer_hint_for_id(id, true), generated[j]);
      }
      if (id.recalc_up_to_undo_push || id.recalc_after_undo_push) {
        id.recalc_up_to_undo_push = id.recalc_after_undo_push;
        id.recalc_after_undo_push = 0;
      }
    }
    auto *ref = entry->anchor;
    auto *anchor = MEM_new<MemFileChunk>(__func__, entry->page->chunks[0]);
    BLI_addtail(&pins.file.chunks, anchor);
    UndoHeaderPages::append(pins.file, anchor, entry->page);
    pins.file.size += count * sizeof(*anchor);
    ref->is_identical_future = true;
    wd.mem.reference_current_chunk = static_cast<MemFileChunk *>(ref->next);
    return true;
  }

  /* A page can be installed without changing the previous comparison cursor.
   * All its entries are borrowed, including the anchor. */
  static void pack(OrderedPins &pins, MemFileChunk *before, int64_t start)
  {
    auto &file = pins.file;
    auto *anchor = before ? static_cast<MemFileChunk *>(before->next) : file.chunks.first();
    auto page = std::make_shared<UndoHeaderPage>();
    page->pin_start = start;
    page->pin_end = pins.matched;
    auto *chunk = anchor;
    for (int j = 0; j < count; ++j) {
      if (!chunk || !chunk->is_identical) {
        return;
      }
      auto &c = page->chunks[j];
      c = *chunk;
      c.prev = c.next = nullptr;
      if (j) {
        page->trailing_bytes += c.size;
      }
      chunk = static_cast<MemFileChunk *>(chunk->next);
    }
    BLI_assert(!chunk);
    while (anchor->next) {
      auto *drop = static_cast<MemFileChunk *>(anchor->next);
      BLI_remlink(&file.chunks, drop);
      MEM_delete(drop);
    }
    UndoHeaderPages::append(file, anchor, std::move(page));
  }
};

template<typename F>
static void publish_pages(WriteData &wd, const Vector<ID *> &ids, int64_t first,
                          int64_t count, OrderedPins &pins, F ordinary)
{
  const auto *previous = wd.mem.reference_memfile;
  constexpr int n = PageCheck::count;
  const int64_t groups = count / n;
  const double start = measure ? BLI_time_now_seconds() : 0;
  Array<PageCheck> checks(groups);
  const bool profile = measure != nullptr;
  const bool probe = probing;
  if (previous->pages) {
    threading::isolate_task([&] {
      threading::parallel_for(IndexRange(groups), 1, [&](IndexRange range) {
        Encoder encoder(wd);
        for (int64_t i : range) {
          auto &check = checks[i];
          ID *const *part = &ids[first + i * n];
          check.entry = UndoHeaderPages::find(*previous, part[0]->session_uid);
          if (check.entry) {
            check.off_main = profile && !BLI_thread_is_main();
            check.compare(wd, encoder, part, *pins.source, probe);
          }
        }
      });
    });
  }
  const double joined = measure ? BLI_time_now_seconds() : 0;
  if (measure) {
    measure->parallel += joined - start;
  }
  int64_t pending = -1;
  /* A serial fallback may open pages and invalidate the lookup. Resolve
   * the entry again at commit, after all pending work has joined. */
  const double old = measure ? measure->join + measure->parallel + measure->cleanup : 0;
  for (int64_t i = 0; i <= groups; ++i) {
    const int64_t at = first + i * n;
    if (i < groups && !checks[i].valid) {
      if (pending < 0) {
        pending = at;
      }
      continue;
    }
    if (pending >= 0) {
      ordinary(pending, at - pending);
      pending = -1;
    }
    if (i == groups) {
      break;
    }
    auto &check = checks[i];
    ID *const *part = &ids[at];
    check.entry = UndoHeaderPages::find(*previous, part[0]->session_uid);
    if (!check.entry || !check.commit(wd, part, pins)) {
      pending = at;
      continue;
    }
    if (measure) {
      measure->off_main += check.off_main ? n : 0;
      measure->reused_objects += check.reused;
      measure->shared_headers += n - 1;
      for (int j = 0; j < n; ++j) {
        const auto type = part[j]->id_type();
        measure->objects += type == ID_OB;
        measure->meshes += type == ID_ME;
        measure->collections += type == ID_GR;
      }
    }
  }
  if (count % n) {
    ordinary(first + groups * n, count % n);
  }
  if (measure) {
    const double ordinary_time = measure->join + measure->parallel + measure->cleanup - old;
    measure->join += BLI_time_now_seconds() - joined - ordinary_time;
  }
}
