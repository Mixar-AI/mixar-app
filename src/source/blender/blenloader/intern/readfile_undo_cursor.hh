/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include <cstdio>
#include <cstdlib>
#include <optional>

namespace blender {

/* A top-level streak of already verified local IDs. The native UID and
 * libmap insertions do not inspect Main lists. Complete the splice before
 * returning control to any ordinary block reader. Never follow BHead.old. */
struct UndoKeptSpan {
  ListBaseT<ID> *source = nullptr, *destination = nullptr;
  ID *first = nullptr, *last = nullptr;
  size_t spans = 0;

  ID *next() const
  {
    return last ? static_cast<ID *>(last->next) : nullptr;
  }

  void flush()
  {
    if (!first) {
      return;
    }
    ID *left = static_cast<ID *>(first->prev);
    ID *right = next();
    if (left) {
      left->next = right;
    }
    else {
      source->first_ = right;
    }
    if (right) {
      right->prev = left;
    }
    else {
      source->last_ = left;
    }
    ID *tail = destination->last();
    if (tail) {
      tail->next = first;
    }
    else {
      destination->first_ = first;
    }
    first->prev = tail;
    last->next = nullptr;
    destination->last_ = last;
    first = last = nullptr;
    ++spans;
  }

  void append(ListBaseT<ID> *from, ListBaseT<ID> *to, ID *id)
  {
    if (from != source || next() != id) {
      flush();
      first = id;
      source = from;
      destination = to;
    }
    last = id;
  }
};

/* A sequential reader local to one decoding FileData. Keep the UndoReader
 * prefix for shared storage and directional flags. No shared seek state.
 * mywrite_id_end flushes before resetting the UID. Consequently the tail
 * of a local Object/Mesh run consists entirely of that owner's DATA. */
struct UndoRunReader {
  UndoReader undo{};
  const MemFileChunk *chunk = nullptr;
  size_t pos = 0;
  size_t skipped = 0, kept = 0, headers = 0, splices = 0;
  bool reading_mesh = false;
  const void *mesh_body = nullptr;
  size_t direct_blocks = 0, direct_bytes = 0;
  size_t pinned_bytes = 0, decoded_meshes = 0;
  double transfer_seconds = 0;
  /* Non-owning, only set on the private staged reader. Ends before
   * partial_end releases the synchronous live proof. */
  ID *const *batch_ids = nullptr;
  size_t batch_size = 0;

  ID *batch_lookup(uint32_t uid) const
  {
    return uid < batch_size ? batch_ids[uid] : nullptr;
  }

  static UndoRunReader *get(FileReader *file)
  {
    return file->read == read ? reinterpret_cast<UndoRunReader *>(file) : nullptr;
  }

  static FileReader *create(MemFile *file, int direction)
  {
    BLO_memfile_expand(file);
    auto *self = MEM_new<UndoRunReader>(__func__);
    self->chunk = file->chunks.first();
    self->undo.memfile = file;
    self->undo.undo_direction = direction;
    self->undo.reader.read = read;
    self->undo.reader.close = [](FileReader *reader) {
      auto *cursor = get(reader);
      if (option("MIXAR_UNDO_PROFILE")) {
        std::fprintf(stderr, "UNDO_PROFILE decoded_meshes=%zu reader_pinned_bytes=%zu\n",
                     cursor->decoded_meshes, cursor->pinned_bytes);
        if (cursor->direct_blocks)
          std::fprintf(stderr, "UNDO_PROFILE batch_direct_blocks=%zu batch_direct_bytes=%zu\n",
                       cursor->direct_blocks, cursor->direct_bytes);
      }
      MEM_delete(cursor);
    };
    return &self->undo.reader;
  }

  void next()
  {
    chunk = static_cast<const MemFileChunk *>(chunk->next);
    pos = 0;
  }

  static int64_t read(FileReader *file, void *buffer, size_t size)
  {
    auto &self = *get(file);
    self.undo.memchunk_identical = true;
    size_t done = 0;
    while (done < size && self.chunk) {
      const auto &c = *self.chunk;
      const size_t n = std::min(size - done, c.size - self.pos);
      if (n) {
        memcpy(static_cast<char *>(buffer) + done, c.buf + self.pos, n);
        self.undo.memchunk_identical &= self.undo.undo_direction == STEP_REDO ?
                                            c.is_identical :
                                            c.is_identical_future;
        done += n;
        self.pos += n;
      }
      if (self.pos == c.size) {
        self.next();
      }
    }
    file->offset += done;
    return int64_t(done);
  }

  /* Check the entire span before a staged DATA read. No next-owner
   * bytes can become part of a truncated or malformed private block. */
  bool contains_data(uint32_t uid, size_t len, const char *verify = nullptr) const
  {
    const auto *c = chunk;
    size_t at = pos;
    while (len) {
      if (!c || !c->buf || !uid || c->id_session_uid != uid || at >= c->size)
        return false;
      const size_t n = std::min(len, c->size - at);
      if (verify) {
        if (memcmp(c->buf + at, verify, n))
          return false;
        verify += n;
      }
      len -= n;
      at = 0;
      c = static_cast<const MemFileChunk *>(c->next);
    }
    return true;
  }

  /* Only for private lookahead. The current 64-bit writer emits native
   * headers verbatim. Leave partial and legacy headers to the stream. */
  std::optional<BHead> probe_header(BHeadType type)
  {
    if (direct_headers && sizeof(void *) == 8 && type == BHeadType::LargeBHead8 &&
        chunk && !pos && chunk->size > sizeof(BHead))
    {
      BHead head;
      memcpy(&head, chunk->buf, sizeof(head));
      if (!verify_headers) {
        pos = sizeof(head);
        return head;
      }
      const auto *before = chunk;
      const auto full = BLO_readfile_read_bhead(&undo.reader, type);
      if (!full || before != chunk || pos != sizeof(head) ||
          memcmp(&*full, &head, sizeof(head)))
      {
        std::fprintf(stderr, "UNDO_HEADER result=mismatch\n");
      }
      return full;
    }
    return BLO_readfile_read_bhead(&undo.reader, type);
  }

  static bool option(const char *name)
  {
    const char *value = std::getenv(name);
    return value && value[0] == '1' && !value[1];
  }
  bool direct_headers = !option("MIXAR_UNDO_SERIAL") && !option("MIXAR_UNDO_REFERENCE");
  bool verify_headers = option("MIXAR_UNDO_VERIFY");

  /* Probe the next run without advancing the real cursor. In particular a
   * dirty ID following a kept one must still be readable from its first byte. */
  bool peek(BHeadType type, BHead &head, ID &stored) const
  {
    if (!chunk || pos || !chunk->id_session_uid) {
      return false;
    }
    UndoRunReader probe = *this;
    const auto block = probe.probe_header(type);
    if (!block || (block->code != ID_OB && block->code != ID_ME) || block->nr != 1 ||
        block->len != int64_t(block->code == ID_OB ? sizeof(Object) : sizeof(Mesh)) ||
        probe.chunk != chunk || chunk->size - probe.pos < size_t(block->len))
    {
      return false;
    }
    memcpy(&stored, chunk->buf + probe.pos, sizeof(ID));
    head = *block;
    return stored.session_uid == chunk->id_session_uid && stored.id_type() == head.code &&
           !stored.lib && !(stored.flag & ID_FLAG_LINKED_AND_PACKED);
  }

  /* Called only after native restore_identical, with no BHead lookahead.
   * Skip either a whole probed run or the DATA tail of an ordinary block. */
  void skip_tail(uint32_t uid)
  {
    ++kept;
    while (uid && chunk && chunk->id_session_uid == uid) {
      const size_t n = chunk->size - pos;
      undo.reader.offset += n;
      skipped += n;
      next();
    }
  }
};

}  // namespace blender
