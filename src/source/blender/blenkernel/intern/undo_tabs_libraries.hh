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

/* write_libraries follows all local IDs and precedes DNA1. Locate just
 * that suffix in the fresh probe, including the never-undo placeholders. */
static const MemFileChunk *library_suffix(const MemFile &file, int64_t count)
{
  const MemFileChunk *first = nullptr;
  uint32_t uid = 0;
  for (const MemFileChunk *c = file.chunks.last(); c;
       c = static_cast<const MemFileChunk *>(c->prev))
  {
    if (c->id_session_uid != uid) {
      if (!count) {
        return first;
      }
      uid = c->id_session_uid;
      if (!uid) {
        return nullptr;
      }
      --count;
    }
    first = c;
  }
  return nullptr;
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
  auto *live = library_suffix(probe, expected.size());
  const Library *owner = nullptr, *parent = nullptr;
  while (target && target->id_session_uid) {
    const uint32_t uid = target->id_session_uid;
    ID *id = expected.lookup_default(uid, nullptr);
    if (!id || !live || live->id_session_uid != uid || !live->buf || !target->buf ||
        !same_tail({live, target}))
    {
      return "library runs";
    }
    expected.remove(uid);
    reuse.library_ids.append(id);
    if (id->id_type() == ID_LI) {
      owner = reinterpret_cast<Library *>(id);
      const bool archive = owner->flag & LIBRARY_FLAG_IS_ARCHIVE;
      if (!same_except_tags(*live, *target, *id, sizeof(Library)) ||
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
              BKE_undo_owner_map_lookup(g_partial.step_owners, uid))
      {
        return "linked ownership";
      }
      if (owner->flag & LIBRARY_FLAG_IS_ARCHIVE) {
        /* Archive members are full ID runs. A matching deep_hash alone
         * does not establish unchanged data or unchanged dependencies. */
        const auto *type = BKE_idtype_get_info_from_idcode(id->id_type());
        if (!ID_IS_PACKED(id) || (id->flag & ID_FLAG_FAKEUSER) || id->library_weak_reference ||
            !type || !same_except_tags(*live, *target, *id, type->struct_size))
        {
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
      else if (ID_IS_PACKED(id) || !same_placeholder(*live, *target, *id)) {
        return "link placeholder";
      }
    }
    do {
      live = Cursor::next(live);
    } while (live && live->id_session_uid == uid);
    do {
      target = Cursor::next(target);
    } while (target && target->id_session_uid == uid);
  }
  return expected.is_empty() && live && !live->id_session_uid && target ? nullptr : "library set";
}
