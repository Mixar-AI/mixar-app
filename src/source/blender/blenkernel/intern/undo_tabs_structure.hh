/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

namespace blender::undo_tabs {

/* Standalone local geometry modifiers own no ID references. Require the
 * entire tail, not just a count or a first/last pointer. A Bevel owns a
 * CurveProfile and its path. Its other two arrays are reconstructed caches.
 * Leave every other modifier and unknown sub-block to the full reader. */
struct GeometryStack {
  std::vector<WrittenBlock> blocks;
  std::vector<uint64_t> keys;
  int64_t prefix = 0;

  bool parse(const IdStream &stream, int64_t header, const char *object)
  {
    static_assert(sizeof(Object::modifiers) == 16);
    uint64_t first, last;
    memcpy(&first, object + offsetof(Object, modifiers), 8);
    memcpy(&last, object + offsetof(Object, modifiers) + 8, 8);
    int64_t at = header + sizeof(Object);
    prefix = stream.size;
    if (!first) {
      return !last;
    }
    Set<uint64_t> seen;
    uint64_t next = first, prev = 0;
    while (at < stream.size) {
      WrittenBlock md{};
      if (!read_block(stream, header, at, md)) {
        return false;
      }
      if (md.old != next) {
        if (prev) {
          return false;
        }
        at = md.data_at + md.len;
        continue;
      }
      if (!prev) {
        prefix = at;
      }
      ModifierData data{};
      if (!next || !seen.add(next) || md.nr != 1 || md.len < int64_t(sizeof(data)) ||
          !stream.read(md.data_at, &data, sizeof(data)) || uint64_t(data.prev) != prev ||
          data.system_properties || data.persistent_uid < 1)
      {
        return false;
      }
      keys.push_back(next);
      blocks.push_back(md);
      prev = next;
      next = uint64_t(data.next);
      at = md.data_at + md.len;
      if (data.type == eModifierType_Solidify &&
          md.sdna == dna::sdna_struct_id_get<SolidifyModifierData>() &&
          md.len == sizeof(SolidifyModifierData))
      {
        continue;
      }
      if (data.type != eModifierType_Bevel ||
          md.sdna != dna::sdna_struct_id_get<BevelModifierData>() ||
          md.len != sizeof(BevelModifierData))
      {
        return false;
      }
      uint64_t key;
      if (!stream.read(md.data_at + offsetof(BevelModifierData, custom_profile), &key, 8)) {
        return false;
      }
      if (!key) {
        continue;
      }
      WrittenBlock curve{}, points{};
      CurveProfile profile{};
      if (!read_block(stream, header, at, curve) || curve.old != key || !seen.add(key) ||
          curve.nr != 1 || curve.len != sizeof(profile) ||
          curve.sdna != dna::sdna_struct_id_get<CurveProfile>() ||
          !stream.read(curve.data_at, &profile, sizeof(profile)) || profile.path_len < 2 ||
          !read_block(stream, header, curve.data_at + curve.len, points) || !points.old ||
          points.old != uint64_t(profile.path) || !seen.add(points.old) ||
          points.sdna != dna::sdna_struct_id_get<CurveProfilePoint>() ||
          points.nr != profile.path_len ||
          points.len != points.nr * int64_t(sizeof(CurveProfilePoint)))
      {
        return false;
      }
      blocks.push_back(curve);
      blocks.push_back(points);
      at = points.data_at + points.len;
    }
    return !next && prev && prev == last;
  }
};

struct StructurePlan {
  Object *child = nullptr, *parent = nullptr, *stack_owner = nullptr;
  char inverse[sizeof(Object::parentinv)]{};
  decltype(Object::modifiers) stack{};
  std::vector<uint64_t> keys;

  ~StructurePlan()
  {
    while (auto *md = static_cast<ModifierData *>(BLI_pophead(&stack))) {
      BKE_modifier_free(md);
    }
  }

  bool prepare_stack(
      Object &ob, const UndoTabReuse::Runs &runs, int64_t header, const char *x, const char *y)
  {
    if (stack_owner || ob.type != OB_MESH || ob.id.override_library || ob.pose) {
      return false;
    }
    const auto a = run_chunks(runs.source), b = run_chunks(runs.target);
    const IdStream before(a), after(b);
    GeometryStack source, target;
    const int64_t start = header + sizeof(Object);
    if (!source.parse(before, header, x) || !target.parse(after, header, y) ||
        source.prefix != target.prefix ||
        !ValuePlan::equal(before, after, start, source.prefix - start) ||
        source.keys.size() == target.keys.size())
    {
      return false;
    }
    size_t count = 0;
    for (const ModifierData &md : ob.modifiers) {
      if (count >= source.keys.size() || md.system_properties ||
          (md.type != eModifierType_Bevel && md.type != eModifierType_Solidify) ||
          !bindings.matches(ob.id.session_uid, source.keys[count++], uint64_t(&md)))
      {
        return false;
      }
    }
    if (count != source.keys.size()) {
      return false;
    }
    Vector<UndoPropertyBlock> blocks;
    for (const auto &block : target.blocks) {
      void *copy = MEM_new_uninitialized(size_t(block.len), "undo geometry modifier");
      if (!after.read(block.data_at, copy, block.len)) {
        MEM_delete_void(copy);
        for (const auto &item : blocks) {
          MEM_delete_void(item.data);
        }
        return false;
      }
      blocks.append({reinterpret_cast<const void *>(block.old), copy, block.len});
    }
    memcpy(&stack, y + offsetof(Object, modifiers), sizeof(stack));
    if (!BLO_undo_read_modifiers(ob, stack, blocks)) {
      return false;
    }
    if (bindings.count + int64_t(target.keys.size()) > 65536) {
      return false;
    }
    stack_owner = &ob;
    keys = std::move(target.keys);
    return true;
  }

  /* Mask only fields with a separately proven publisher. All other bytes
   * still go through prove_translation, including the live source header. */
  bool prepare(Main &main,
               Object &ob,
               const UndoTabReuse::Runs &runs,
               size_t header,
               PropertyPlan &properties,
               MemFileChunk &target,
               std::vector<char> &scratch)
  {
    const char *x = runs.source->buf + header, *y = target.buf + header;
    constexpr size_t link = offsetof(Object, parent), mods = offsetof(Object, modifiers);
    const bool reparent = memcmp(x + link, y + link, 8) != 0;
    const bool change_stack = memcmp(x + mods, y + mods, sizeof(Object::modifiers)) != 0;
    if (!reparent && !change_stack) {
      return true;
    }
    if (main.relations || ob.id.override_library) {
      return false;
    }
    scratch.assign(target.buf, target.buf + header + sizeof(Object));
    target.buf = scratch.data();
    char *masked = scratch.data() + header;
    if (change_stack) {
      if (!prepare_stack(ob, runs, header, x, y)) {
        return false;
      }
      memcpy(masked + mods, x + mods, sizeof(Object::modifiers));
      properties.schema.try_emplace("modifiers", "geometry stack");
    }
    if (!reparent) {
      return true;
    }
    if (child || ob.partype != PAROBJECT || ob.type != OB_MESH) {
      return false;
    }
    uint64_t key;
    memcpy(&key, y + link, 8);
    if (key) {
      /* Resolve by live address AND target UID through PropertyPlan::validate.
       * Object.parent is a non-counted NEVER_SELF link. */
      ID *id;
      FOREACH_MAIN_ID_BEGIN (&main, id) {
        if (key == uint64_t(id) && id->id_type() == ID_OB && !ID_IS_LINKED(id) &&
            !id->override_library &&
            BKE_undo_owner_map_lookup(g_partial.reuse.live_map, id->session_uid) == g_partial.tab)
        {
          parent = id_cast<Object *>(id);
          break;
        }
      }
      FOREACH_MAIN_ID_END;
      if (!parent || BKE_object_parent_loop_check(parent, &ob)) {
        return false;
      }
      properties.links.add(key, 0);
      properties.link_paths.try_emplace(key, "Object.parent");
    }
    child = &ob;
    constexpr size_t inv = offsetof(Object, parentinv);
    memcpy(inverse, y + inv, sizeof(inverse));
    memcpy(masked + link, x + link, 8);
    memcpy(masked + inv, x + inv, sizeof(Object::parentinv));
    return true;
  }

  bool changed() const
  {
    return child || stack_owner;
  }

  void publish()
  {
    if (child) {
      child->parent = parent;
      memcpy(child->parentinv, inverse, sizeof(Object::parentinv));
    }
    if (stack_owner) {
      BKE_libblock_free_data_py(&stack_owner->id);
      stack_owner->id.py_instance = nullptr;
      std::swap(stack_owner->modifiers, stack);
      size_t i = 0;
      for (ModifierData &md : stack_owner->modifiers) {
        bindings.put(stack_owner->id.session_uid, keys[i++], uint64_t(&md));
      }
      BKE_object_free_derived_caches(stack_owner);
    }
  }
};

}  // namespace blender::undo_tabs
