/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once
#include <memory>
/* Include after the memfile and list definitions. */

namespace blender {

/* Only identical, single-chunk, consecutive IDs. The usual chain still owns
 * the buffers. A page never borrows another file's intrusive links or flags.
 * Its anchor carries both directional bits for the entire run. */
struct UndoHeaderPage {
  static constexpr int count = 128;
  MemFileChunk chunks[count];
  int64_t pin_start, pin_end;
  size_t trailing_bytes = 0;
};

struct UndoHeaderPages {
  struct Entry {
    MemFileChunk *anchor;
    std::shared_ptr<const UndoHeaderPage> page;
  };
  Map<uint, Entry> runs;

  static const Entry *find(const MemFile &file, uint uid)
  {
    return file.pages ? file.pages->runs.lookup_ptr(uid) : nullptr;
  }

  static void append(MemFile &file,
                     MemFileChunk *anchor,
                     std::shared_ptr<const UndoHeaderPage> page)
  {
    if (!file.pages) {
      file.pages = MEM_new<UndoHeaderPages>(__func__);
    }
    file.pages->runs.add_new(anchor->id_session_uid, {anchor, std::move(page)});
  }

  /* A collapsed delta can omit only identical page pairs at identical positions.
   * A serial barrier, unpushed insertion or detached array can split either side. */
  static bool paired(const MemFile &target, const MemFile &probe)
  {
    if (!target.pages && !probe.pages) {
      return true;
    }
    if (!target.pages || !probe.pages || probe.shared_storage != target.shared_storage ||
        target.pages->runs.size() != probe.pages->runs.size())
    {
      return false;
    }
    const auto *a = target.chunks.first(), *b = probe.chunks.first();
    uint previous_uid = 0;
    while (a && b) {
      if (a->id_session_uid != b->id_session_uid) {
        return false;
      }
      /* A relocation requires the full address index. Both in-process BHead
       * layouts put the owner address at byte eight of the first chunk. */
      if (a->id_session_uid && a->id_session_uid != previous_uid && a->buf != b->buf &&
          (a->size < 16 || b->size < 16 || memcmp(a->buf + 8, b->buf + 8, 8)))
      {
        return false;
      }
      previous_uid = a->id_session_uid;
      if (const Entry *page = find(target, a->id_session_uid)) {
        const Entry *other = find(probe, b->id_session_uid);
        if (!other || page->page != other->page || a->buf != b->buf || a->size != b->size) {
          return false;
        }
      }
      a = static_cast<const MemFileChunk *>(a->next);
      b = static_cast<const MemFileChunk *>(b->next);
    }
    return !a && !b;
  }

  static void unpack(MemFile &file, const Entry &entry, MemFileWriteData *writer)
  {
    auto *tail = entry.anchor;
    for (int i = 1; i < UndoHeaderPage::count; ++i) {
      auto *copy = file.probe_arena ? BLI_memarena_alloc<MemFileChunk>(file.probe_arena) :
                                      MEM_new<MemFileChunk>(__func__);
      *copy = entry.page->chunks[i];
      copy->is_identical_future = tail->is_identical_future;
      BLI_insertlinkafter(&file.chunks, tail, copy);
      if (writer) {
        writer->id_session_uid_mapping.add_new(copy->id_session_uid, copy);
      }
      tail = copy;
    }
  }

  static void open(MemFileWriteData &writer, uint uid)
  {
    MemFile &file = *writer.reference_memfile;
    if (const auto *entry = find(file, uid)) {
      unpack(file, *entry, &writer);
      file.pages->runs.remove(uid);
    }
  }

  static void expand(MemFile &file, MemFileWriteData *writer = nullptr)
  {
    if (file.pages) {
      for (const Entry &entry : file.pages->runs.values()) {
        unpack(file, entry, writer);
      }
      MEM_delete(file.pages);
      file.pages = nullptr;
    }
  }
};

}  // namespace blender
