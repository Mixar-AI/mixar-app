/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include <cstddef>
#include <cstdint>
#include <cstring>
#include "undo_tabs_bindings.hh"

namespace blender::undo_tabs {

/* In-process memfiles only. Both BHead layouts carry the original pointer at
 * offset 8. Check the complete first block before looking at DNA offsets. */
template<typename Chunk>
const char *id_start(const Chunk &c, const ID &id, const size_t size, uint64_t saved_key = 0)
{
  if (size < sizeof(ID) || c.size < 32 || !c.buf || c.id_session_uid != id.session_uid) {
    return nullptr;
  }
  uint64_t old, len, nr;
  uint32_t code, small_len, small_nr;
  memcpy(&code, c.buf, 4);
  memcpy(&old, c.buf + 8, 8);
  if (old != (saved_key ? saved_key : uint64_t(&id)) || code != uint32_t(id.id_type())) {
    return nullptr;
  }
  memcpy(&len, c.buf + 16, 8);
  memcpy(&nr, c.buf + 24, 8);
  memcpy(&small_len, c.buf + 4, 4);
  memcpy(&small_nr, c.buf + 20, 4);
  const bool large = len == size && nr == 1;
  const bool small = small_len == size && small_nr == 1;
  if (large == small) {
    return nullptr;
  }
  const size_t header = large ? 32 : 24;
  if (header + size > c.size ||
      memcmp(c.buf + header + offsetof(ID, session_uid), &id.session_uid, 4))
  {
    return nullptr;
  }
  return c.buf + header;
}

template<typename Chunk, typename T> const char *dna_start(const Chunk &c, const T &live)
{
  return id_start(c, live.id, sizeof(T));
}

/* See the ID field table in undo-validation.md. The same three words
 * apply to ID headers in top-level and embedded blocks. */
constexpr size_t recalc_begin = offsetof(ID, recalc);
constexpr size_t recalc_end = offsetof(ID, recalc_after_undo_push) +
                              sizeof(ID::recalc_after_undo_push);
inline bool recalc_byte(size_t offset)
{
  return offset >= recalc_begin && offset < recalc_end;
}

/* Compare every byte including block headers and all trailing DATA. The three
 * top-level recalc words describe evaluation, not serialized user state. */
template<typename Chunk>
bool same_except_tags(const Chunk &a,
                      const Chunk &b,
                      const ID &id,
                      size_t size,
                      uint64_t saved_key = 0)
{
  const char *x = id_start(a, id, size, saved_key);
  const char *y = id_start(b, id, size, saved_key);
  if (!x || !y || a.size != b.size || x - a.buf != y - b.buf) {
    return false;
  }
  const size_t pre = (x - a.buf) + recalc_begin;
  const size_t post = (x - a.buf) + recalc_end;
  return !memcmp(a.buf, b.buf, pre) && !memcmp(a.buf + post, b.buf + post, a.size - post);
}

/* Only the indexed reader can call this after validating every outgoing
 * reference. Keep both headers intact for the remainder of the walk. */
template<typename Chunk>
bool same_relocated_owner(const Chunk &a, const Chunk &b, const ID &id, size_t size)
{
  uint64_t key;
  if (!b.buf || b.size < 16) {
    return false;
  }
  memcpy(&key, b.buf + 8, 8);
  const char *x = id_start(a, id, size), *y = id_start(b, id, size, key);
  if (!key || !x || !y || a.size != b.size || x - a.buf != y - b.buf) {
    return false;
  }
  const size_t h = size_t(x - a.buf);
  return !memcmp(a.buf, b.buf, 8) &&
         !memcmp(a.buf + 16, b.buf + 16, h + recalc_begin - 16) &&
         !memcmp(x + recalc_end, y + recalc_end, a.size - h - recalc_end);
}

struct EvaluationTags {
  unsigned int target_tags = 0, target_recalc = 0;

  void read(const char *dna)
  {
    memcpy(&target_recalc, dna + offsetof(ID, recalc), sizeof(target_recalc));
    memcpy(&target_tags, dna + offsetof(ID, recalc_up_to_undo_push), sizeof(target_tags));
  }
};

struct Translation : EvaluationTags {
  Object *object = nullptr;
  const char *target = nullptr; /* Borrowed only during this synchronous decode. */
  bool transform = false, selection = false, rays = false, visibility = false, rename = false;
};

struct Field {
  size_t offset, size;
};

/* List each channel explicitly. In particular, dsize is deprecated, and the
 * matrices following drotAngle are not independent transform channels. */
#define MIXAR_CHANNEL(name) \
  Field \
  { \
    offsetof(Object, name), sizeof(Object::name) \
  }
constexpr Field channels[] = {
    MIXAR_CHANNEL(loc),
    MIXAR_CHANNEL(dloc),
    MIXAR_CHANNEL(scale),
    MIXAR_CHANNEL(dscale),
    MIXAR_CHANNEL(rot),
    MIXAR_CHANNEL(drot),
    MIXAR_CHANNEL(quat),
    MIXAR_CHANNEL(dquat),
    MIXAR_CHANNEL(rotAxis),
    MIXAR_CHANNEL(drotAxis),
    MIXAR_CHANNEL(rotAngle),
    MIXAR_CHANNEL(drotAngle),
    MIXAR_CHANNEL(rotmode),
};
#undef MIXAR_CHANNEL

constexpr short restriction_flags = BASE_ENABLED_VIEWPORT | BASE_ENABLED_RENDER |
                                    BASE_ENABLED_AND_MAYBE_VISIBLE_IN_VIEWPORT |
                                    BASE_ENABLED_AND_VISIBLE_IN_DEFAULT_VIEWPORT | BASE_SELECTABLE;

inline bool selection_delta(const char *a, const char *b, size_t offset, short mask)
{
  short x, y;
  memcpy(&x, a + offset, sizeof(x));
  memcpy(&y, b + offset, sizeof(y));
  return ((x ^ y) & ~mask) == 0;
}

/* Compare the complete first chunk, substituting just the allowed fields.
 * Never cast unaligned stream data to an Object or chase a saved pointer. */
template<typename Chunk>
bool prove_translation(
    const Chunk &a, const Chunk &b, Object &ob, Translation &out, size_t *bad = nullptr,
    short base_mask = 0, bool reader_layer = false, uint64_t saved_key = 0)
{
  const char *x = id_start(a, ob.id, sizeof(Object), saved_key);
  const char *y = id_start(b, ob.id, sizeof(Object), saved_key);
  if (out.object || !x || !y || a.size != b.size || x - a.buf != y - b.buf) {
    return false;
  }
  const size_t header = size_t(x - a.buf);
  if (memcmp(a.buf, b.buf, header) ||
      memcmp(x + sizeof(Object), y + sizeof(Object), a.size - header - sizeof(Object)))
  {
    return false;
  }
  /* The source is a fresh writer image. constraint.cc writes the
   * inverse of the evaluated delta back to the original as a cache. */
  static_assert(sizeof(Object::flag) == sizeof(short));
  constexpr size_t inv = offsetof(Object, constinv);
  constexpr size_t inv_end = inv + sizeof(Object::constinv);
  char patched[sizeof(Object)];
  memcpy(patched, x, sizeof(patched));
  memcpy(patched + recalc_begin, y + recalc_begin, recalc_end - recalc_begin);
  memcpy(patched + inv, y + inv, inv_end - inv);
  Translation move;
  constexpr size_t name = offsetof(ID, name);
  if (memcmp(x + name, y + name, sizeof(ID::name))) {
    if (memcmp(x + name, y + name, 2) || !memchr(y + name + 2, 0, sizeof(ID::name) - 2) ||
        !y[name + 2])
    {
      return false;
    }
    move.rename = true;
    memcpy(patched + name, y + name, sizeof(ID::name));
  }
  /* Viewport membership can change. The publisher requests a relations update. */
  constexpr size_t vis = offsetof(Object, visibility_flag);
  int before, after;
  static_assert(sizeof(Object::visibility_flag) == sizeof(int));
  memcpy(&before, x + vis, sizeof(before));
  memcpy(&after, y + vis, sizeof(after));
  constexpr int rays = OB_HIDE_CAMERA | OB_HIDE_DIFFUSE | OB_HIDE_GLOSSY | OB_HIDE_TRANSMISSION |
                       OB_HIDE_VOLUME_SCATTER | OB_HIDE_SHADOW;
  if (before != after && ((before ^ after) & ~(rays | OB_HIDE_VIEWPORT | OB_HIDE_RENDER)) == 0) {
    move.rays = ((before ^ after) & rays) != 0;
    move.visibility = ((before ^ after) & (OB_HIDE_VIEWPORT | OB_HIDE_RENDER)) != 0;
    memcpy(patched + vis, y + vis, sizeof(after));
  }
  for (const Field field : channels) {
    if (memcmp(x + field.offset, y + field.offset, field.size)) {
      move.transform = true;
      memcpy(patched + field.offset, y + field.offset, field.size);
    }
  }
  for (const size_t offset : {offsetof(Object, flag), offsetof(Object, base_flag)}) {
    if (memcmp(x + offset, y + offset, sizeof(short))) {
      if (!selection_delta(x,
                           y,
                           offset,
                           offset == offsetof(Object, flag) ?
                               OB_SELECT :
                               short(BASE_SELECTED | base_mask | (move.visibility ? restriction_flags : 0))))
      {
        if (bad) {
          *bad = offset;
        }
        return false;
      }
      move.selection = true;
      memcpy(patched + offset, y + offset, sizeof(short));
    }
  }
  /* Only the structural reader installs the complete destination layer.
   * It resynchronizes local view from the new Base. A value edit cannot
   * assume that writeback will run. */
  if (reader_layer) {
    constexpr size_t local = offsetof(Object, base_local_view_bits);
    if (memcmp(x + local, y + local, sizeof(Object::base_local_view_bits))) {
      memcpy(patched + local, y + local, sizeof(Object::base_local_view_bits));
      move.selection = true;
    }
  }
  if (memcmp(patched, y, sizeof(patched))) {
    if (bad) {
      *bad = 0;
      while (*bad < sizeof(patched) && patched[*bad] == y[*bad]) {
        ++*bad;
      }
    }
    return false;
  }
  move.object = &ob;
  move.target = y;
  move.read(y);
  out = move;
  return true;
}

inline void apply_translation(const Translation &move)
{
  char *live = reinterpret_cast<char *>(move.object);
  if (move.rays || move.visibility) {
    memcpy(&move.object->visibility_flag,
           move.target + offsetof(Object, visibility_flag),
           sizeof(Object::visibility_flag));
  }
  if (move.transform) {
    for (const Field field : channels) {
      memcpy(live + field.offset, move.target + field.offset, field.size);
    }
  }
  if (move.selection) {
    memcpy(live + offsetof(Object, flag), move.target + offsetof(Object, flag), sizeof(short));
    memcpy(&move.object->base_flag, move.target + offsetof(Object, base_flag), sizeof(short));
  }
}

}  // namespace blender::undo_tabs
