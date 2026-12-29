/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

/* Included inside blender::undo_tabs. Library membership is document-wide,
 * even when none of the linked IDs belongs to the walking scene. */

/* Keep the destination header check. A suffix sized from live Main
 * alone could miss a library removed before the first surviving one. */
static const char *library_target(const Main &main,
                                  const MemFile &file,
                                  const MemFileChunk *&libraries)
{
  uint32_t last = 0;
  for (const auto &c : file.chunks) {
    if (c.id_session_uid && c.id_session_uid != last) {
      int code;
      if (!c.buf || c.size < 16) {
        return "missing ID header";
      }
      memcpy(&code, c.buf, 4);
      if (code == ID_LI) {
        libraries = &c;
        break;
      }
      if (code == ID_LINK_PLACEHOLDER) {
        return "orphan placeholder";
      }
    }
    last = c.id_session_uid;
  }
  if (bool(libraries) == main.libraries.is_empty()) {
    return "library set";
  }
  return nullptr;
}

/* A local append can leave one unused Library in the saved suffix.
 * readfile removes it when no member was loaded. Require the observed
 * reader result too. No archives, links, custom data or packed bytes. */
static bool empty_library(const MemFileChunk *c)
{
  if (!c || !c->buf || (c->size != 24 + sizeof(Library) && c->size != 32 + sizeof(Library))) {
    return false;
  }
  const auto *next = Cursor::next(c);
  const auto chunks = run_chunks(c);
  WrittenBlock b{};
  Library lib{};
  if (!next || next->id_session_uid ||
      !read_block(IdStream(chunks), c->size - sizeof(lib), 0, b) || b.code != ID_LI ||
      b.len != sizeof(lib) || b.nr != 1 || b.sdna != dna::sdna_struct_id_get<Library>())
  {
    return false;
  }
  memcpy(&lib, c->buf + b.data_at, sizeof(lib));
  return lib.id.session_uid == c->id_session_uid && !lib.id.lib && !lib.packedfile &&
         !lib.archive_parent_library &&
         !(lib.flag & (LIBRARY_FLAG_IS_ARCHIVE | LIBRARY_FLAG_IS_EXTERNAL)) &&
         !lib.id.properties && !lib.id.system_properties && !lib.id.override_library &&
         !lib.id.asset_data;
}

/* A split/join can reorder placeholders. The reader retains these IDs by
 * UID within their library, independent of placeholder position. Require
 * the same library order and packed runs (which can share storage). */
static const MemFileChunk *next_library_run(const MemFileChunk *run)
{
  const uint32_t uid = run->id_session_uid;
  do {
    run = Cursor::next(run);
  } while (run && run->id_session_uid == uid);
  return run;
}

/* The regular reader keeps the live body, even for a brush edited since
 * the push. Its placeholder contains only ID, with a different BHead code.
 * It never restores the placeholder's directional recalc word. */
static bool same_placeholder(const MemFileChunk &a, const MemFileChunk &b, const ID &id)
{
  if (a.size != b.size || (a.size != 24 + sizeof(ID) && a.size != 32 + sizeof(ID))) {
    return false;
  }
  const size_t h = a.size - sizeof(ID);
  const auto chunks = run_chunks(&a);
  WrittenBlock block{};
  if (chunks.size() != 1 || !read_block(IdStream(chunks), h, 0, block) ||
      block.code != ID_LINK_PLACEHOLDER || block.nr != 1 || block.len != sizeof(ID) ||
      block.old != uint64_t(&id) || block.sdna != dna::sdna_struct_id_get<ID>())
  {
    return false;
  }
  ID stored{};
  memcpy(&stored, a.buf + h, sizeof(ID));
  const size_t before = h + offsetof(ID, recalc_up_to_undo_push);
  const size_t after = before + sizeof(ID::recalc_up_to_undo_push);
  return stored.session_uid == id.session_uid && stored.lib == id.lib &&
         !strncmp(stored.name, id.name, sizeof(id.name)) && stored.flag == id.flag &&
         stored.tag == (id.tag & ID_TAG_KEEP_ON_UNDO) && !memcmp(a.buf, b.buf, before) &&
         !memcmp(a.buf + after, b.buf + after, a.size - after);
}

/* PackedFile.data may be entirely outside the serialized run. The live
 * writer holds a reference and the destination must own the same pin. */
static bool library_pin(const PackedFile &file, const MemFile &target)
{
  const auto *storage = target.shared_storage;
  if (!storage || !file.data || !file.sharing_info || file.size <= 0) {
    return false;
  }
  const uint64_t key = uint64_t(file.data);
  const auto *pin = storage->sharing_info_by_address_id.lookup_ptr(key);
  return pin && pin->data == file.data && pin->sharing_info == file.sharing_info &&
         storage->size_by_address_id.lookup_default(key, SIZE_MAX) == size_t(file.size);
}

static const char *check_libraries(Main &main,
                                   UndoTabReuse &reuse,
                                   const MemFile &probe,
                                   const MemFileChunk *target)
{
  if (!target) {
    return main.libraries.is_empty() && reuse.walk.linked_ids.is_empty() ? nullptr : "library set";
  }
  Map<uint32_t, ID *> expected;
  for (Library &lib : main.libraries) {
    if (!lib.id.session_uid || lib.id.lib || !expected.add(lib.id.session_uid, &lib.id)) {
      return "library identity";
    }
  }
  for (ID *id : reuse.walk.linked_ids) {
    if (!id->session_uid || !id->lib || !expected.add(id->session_uid, id)) {
      return "linked identity";
    }
  }
  const MemFileChunk *first = nullptr;
  if (const char *why = library_target(main, probe, first)) {
    return why;
  }
  Map<uint32_t, const MemFileChunk *> runs;
  const Library *group = nullptr;
  const MemFileChunk *ordered = first;
  while (first && first->id_session_uid) {
    const uint32_t uid = first->id_session_uid;
    ID *id = expected.lookup_default(uid, nullptr);
    if (!id || !first->buf || !runs.add(uid, first)) {
      return "unexpected or duplicate live library UID";
    }
    if (id->id_type() == ID_LI) {
      group = reinterpret_cast<Library *>(id);
    }
    else if (!group || id->lib != group) {
      return "live library group";
    }
    first = next_library_run(first);
  }
  if (!first || runs.size() != expected.size()) {
    return "incomplete live libraries";
  }
  const Library *owner = nullptr, *parent = nullptr;
  while (target && target->id_session_uid) {
    const uint32_t uid = target->id_session_uid;
    ID *id = expected.lookup_default(uid, nullptr);
    const auto *live = runs.lookup_default(uid, nullptr);
    if (!id || !live || !target->buf) {
      return "missing or duplicate saved library UID";
    }
    if (id->id_type() == ID_LI || ID_IS_PACKED(id)) {
      while (ordered && ordered->id_session_uid && ordered != live) {
        const ID *prior = expected.lookup_default(ordered->id_session_uid, nullptr);
        if (prior) {
          return "library or archive order";
        }
        ordered = next_library_run(ordered);
      }
      if (ordered != live) {
        return "library order";
      }
      ordered = next_library_run(ordered);
    }
    expected.remove(uid);
    reuse.library_ids.append(id);
    if (id->id_type() == ID_LI) {
      owner = reinterpret_cast<Library *>(id);
      const bool archive = owner->flag & LIBRARY_FLAG_IS_ARCHIVE;
      if (!same_library_body(*id, {live, target}, sizeof(Library)) ||
          (owner->packedfile && !library_pin(*owner->packedfile, *reuse.to)) ||
          (archive && (!parent || owner->archive_parent_library != parent || owner->packedfile)))
      {
        return "library data";
      }
      if (!archive) {
        parent = owner;
      }
    }
    else {
      /* A changed last scene user can leave an identical zero-user
       * placeholder. Leave that ownership transition to the split reader. */
      if (!owner || id->lib != owner ||
          BKE_undo_owner_map_lookup(reuse.live_map, uid) !=
              BKE_undo_owner_map_lookup(reuse.brush ? reuse.source_map : g_partial.step_owners, uid))
      {
        return "linked ownership";
      }
      if (owner->flag & LIBRARY_FLAG_IS_ARCHIVE) {
        /* A foreign node tree follows the split reader's Keep decision.
         * Its body is never installed, even if its private layout changed.
         * Still require the identical outer ID and archive binding. */
        const auto *type = BKE_idtype_get_info_from_idcode(id->id_type());
        if (!ID_IS_PACKED(id) || (id->flag & ID_FLAG_FAKEUSER) || id->library_weak_reference ||
            !type)
        {
          return "packed linked data";
        }
        if (id->id_type() == ID_NT && reuse.aligned && !reuse.brush &&
            BKE_undo_tabs_partial_decide(uid, true) == UndoPartialDecision::Keep)
        {
          const auto *a = id_start(*live, *id, type->struct_size);
          const auto *b = id_start(*target, *id, type->struct_size);
          if (!a || !b || a - live->buf != b - target->buf ||
              memcmp(a, b, recalc_begin) ||
              memcmp(a + recalc_end, b + recalc_end, sizeof(ID) - recalc_end))
          {
            return "packed tree identity";
          }
          target = next_library_run(target);
          continue;
        }
        if (!same_library_body(*id, {live, target}, type->struct_size, reuse.to)) {
          return "packed linked data";
        }
        if (BKE_undo_owner_map_lookup(reuse.live_map, uid) == g_partial.tab &&
            !(type->flags & IDTYPE_FLAGS_NO_MEMFILE_UNDO))
        {
          EvaluationTags tags;
          tags.read(id_start(*target, *id, type->struct_size));
          if (id->id_type() == ID_IM &&
              ((id->recalc | id->recalc_up_to_undo_push | id->recalc_after_undo_push |
                tags.target_recalc | tags.target_tags) &
               ID_RECALC_SOURCE))
          {
            return "packed image source";
          }
          reuse.walk.packed.append({id, tags.target_recalc, tags.target_tags});
        }
      }
      else if (ID_IS_PACKED(id) || !same_tail({live, target}) ||
               !same_placeholder(*live, *target, *id)) {
        return "link placeholder";
      }
    }
    target = next_library_run(target);
  }
  return expected.is_empty() && target ? nullptr : "library set";
}

/* A linked brush is excluded from undo. The ordinary reader retains
 * its library when the destination predates the first Sculpt visit. */
static bool retained_brush(const Main &main, UndoTabReuse &reuse, const MemFileChunk *suffix)
{
  if (suffix || !main.libraries.is_single() || reuse.walk.linked_ids.size() != 1 ||
      !reuse.source_serial || !reuse.target_serial || !reuse.aligned ||
      reuse.live_map->single_scene != g_partial.tab)
  {
    return false;
  }
  const ID *id = reuse.walk.linked_ids[0];
  const auto *type = BKE_idtype_get_info_from_idcode(id->id_type());
  const auto *lib = main.libraries.first();
  return id->id_type() == ID_BR && type && (type->flags & IDTYPE_FLAGS_NO_MEMFILE_UNDO) &&
         id->lib == lib && !lib->packedfile && !lib->archive_parent_library &&
         !(lib->flag & (LIBRARY_FLAG_IS_ARCHIVE | LIBRARY_FLAG_IS_EXTERNAL));
}

static bool brush_source(const Main &main, UndoTabReuse &reuse, const MemFileChunk *&suffix)
{
  return retained_brush(main, reuse, suffix) && !library_target(main, *reuse.dictionary, suffix) &&
         suffix;
}
