/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

namespace blender::undo_tabs {

using Cursor = RunIndex<MemFileChunk>;

static Vector<const MemFileChunk *> run_chunks(const MemFileChunk *first)
{
  Vector<const MemFileChunk *> chunks;
  for (auto *c = first; c && c->id_session_uid == first->id_session_uid; c = Cursor::next(c)) {
    chunks.append(c);
  }
  return chunks;
}

/* The first chunk is checked separately. An added or dropped DATA chunk
 * also changes the run, even when the entire common prefix is shared. */
static bool same_tail(const UndoTabReuse::Runs &runs)
{
  const uint32_t uid = runs.source->id_session_uid;
  auto *a = Cursor::next(runs.source), *b = Cursor::next(runs.target);
  while (a && b && a->id_session_uid == uid && b->id_session_uid == uid) {
    if (!a->buf || !b->buf || a->size != b->size ||
        (a->buf != b->buf && memcmp(a->buf, b->buf, a->size)))
    {
      return false;
    }
    a = Cursor::next(a);
    b = Cursor::next(b);
  }
  return (!a || a->id_session_uid != uid) && (!b || b->id_session_uid != uid);
}

/* BKE_base_eval_flags clears visibility and selectability for a hidden base. */
constexpr short hidden_base_flags = BASE_HIDDEN | BASE_ENABLED_AND_MAYBE_VISIBLE_IN_VIEWPORT |
                                    BASE_ENABLED_AND_VISIBLE_IN_DEFAULT_VIEWPORT | BASE_SELECTABLE;

struct SelectionPlan : EvaluationTags {
  struct Active {
    ViewLayer *layer;
    Base *base;
  };
  EvaluationTags master;
  bool tag_master = false;
  std::string detail;
  Vector<Active> active;
  Vector<Base *> toggle;
  Vector<ViewLayer *> render;
  struct Restriction {
    Base *base;
    short flags;
  };
  Vector<Restriction> restrictions;

  bool allows_hide(Object &object) const
  {
    for (const auto &item : restrictions) {
      if (item.base->object == &object && ((item.base->flag ^ item.flags) & BASE_HIDDEN)) {
        return true;
      }
    }
    return false;
  }

  bool changed() const
  {
    return !active.is_empty() || !toggle.is_empty() || !render.is_empty() ||
           !restrictions.is_empty();
  }

  void apply() const
  {
    for (ViewLayer *layer : render) {
      layer->flag = eViewLayer_Flag(int(layer->flag) ^ VIEW_LAYER_RENDER);
    }
    for (const Restriction &item : restrictions) {
      item.base->flag = eBase_Flag(item.flags);
    }
    for (Base *base : toggle) {
      base->flag = eBase_Flag(int(base->flag) ^ BASE_SELECTED);
    }
    for (const Active &item : active) {
      item.layer->basact = item.base;
    }
  }
};

inline bool validate_restriction(const SelectionPlan::Restriction &change, Set<Object *> &visibility)
{
  Object *object = change.base->object;
  const short delta = short(change.base->flag) ^ change.flags;
  if (!(delta & BASE_HIDDEN)) {
    return visibility.contains(object);
  }
  static const bool disable_probe = [] {
    const char *value = std::getenv("MIXAR_UNDO_PAGE_PROBE");
    return value && std::strcmp(value, "0") == 0;
  }();
  if (disable_probe || (delta & ~(hidden_base_flags | BASE_SELECTED))) {
    return false;
  }
  visibility.add(object);
  return true;
}

constexpr Field scene_caches[] = {
    {offsetof(Scene, runtime), sizeof(Scene::runtime)},
    {offsetof(Scene, fps_info), sizeof(Scene::fps_info)},
    {offsetof(Scene, depsgraph_hash), sizeof(Scene::depsgraph_hash)},
    {offsetof(Scene, customdata_mask), sizeof(Scene::customdata_mask)},
    {offsetof(Scene, customdata_mask_modal), sizeof(Scene::customdata_mask_modal)}};

/* scene_undo_preserve swaps back live tool settings after resolving
 * selected links. Keep primitive settings and the transient particle context. */
static bool preserved_tool_value(const Scene &scene,
                                 const SDNA &dna,
                                 const WrittenBlock &block,
                                 size_t offset)
{
  if (!scene.toolsettings || !bindings.scene_key(block.old, scene.toolsettings) || block.nr != 1 ||
      block.len != sizeof(ToolSettings) || block.sdna <= 0 || block.sdna >= dna.structs.size() ||
      block.sdna != DNA_struct_find_index_without_alias(&dna, "ToolSettings"))
  {
    return false;
  }
  /* PE_settings fills these context pointers on access. scene_blend_read_data
   * clears them, and scene_undo_preserve keeps the live tool context. Never
   * follow a saved pointer or include the persistent shape_object. */
  using Particle = decltype(ToolSettings::particle);
  for (const size_t field :
       {offsetof(Particle, scene), offsetof(Particle, object), offsetof(Particle, paintcursor)})
  {
    const size_t start = offsetof(ToolSettings, particle) + field;
    if (offset >= start && offset < start + sizeof(void *)) {
      return true;
    }
  }
  const auto *st = dna.structs[block.sdna];
  for (int i = 0; i < st->members_num; ++i) {
    const auto &m = st->members[i];
    const std::string name(dna.members[m.member_index]);
    const bool pointer = name.starts_with("*") || name.starts_with("(*");
    const size_t stride = pointer ? dna.pointer_size : dna.types_size[m.type_index];
    const size_t len = stride * dna.members_array_num[m.member_index];
    if (offset < len) {
      return !pointer && m.type_index < SDNA_TYPE_RAW_DATA;
    }
    offset -= len;
  }
  return false;
}

/* Check the entire stream, including headers, even if a field crosses a
 * chunk boundary. Consult DNA only for differing bytes. Each accepted field
 * consumes the whole difference in that field, never the surrounding flags. */
static const char *prove_selection(Scene &scene,
                                   const UndoTabReuse::Runs &runs,
                                   SelectionPlan &plan,
                                   int *bad_type = nullptr,
                                   int64_t *bad_offset = nullptr)
{
  const char *x = dna_start(*runs.source, scene);
  const char *y = dna_start(*runs.target, scene);
  if (!x || !y || x - runs.source->buf != y - runs.target->buf) {
    return "scene header";
  }
  plan.read(y);
  if (same_except_tags(*runs.source, *runs.target, scene.id, sizeof(Scene)) && same_tail(runs)) {
    return nullptr;
  }
  const auto a = run_chunks(runs.source), b = run_chunks(runs.target);
  const IdStream source(a), target(b);
  WrittenBlock block{};
  const int64_t header = x - runs.source->buf;
  if (source.size != target.size) {
    plan.detail = "Scene bytes " + std::to_string(source.size) + "/" + std::to_string(target.size);
    return plan.detail.c_str();
  }
  const SDNA *dna = DNA_sdna_current_get();
  if (!dna) {
    return "scene DNA";
  }
  const int base_type = DNA_struct_find_index_without_alias(dna, "Base");
  const int layer_type = DNA_struct_find_index_without_alias(dna, "ViewLayer");
  /* BKE_view_layer_blend_write writes each layer followed by its bases.
   * Resolve addresses only by walking live lists. Never cast old to a pointer. */
  int64_t accepted_end = 0;
  ViewLayer *layer = nullptr;
  Base *base = nullptr;
  int64_t ai = 0, bi = 0;
  for (int64_t pos = 0; pos < source.size;) {
    const int64_t xoff = pos - source.starts[ai], yoff = pos - target.starts[bi];
    const int64_t len = std::min(int64_t(a[ai]->size) - xoff, int64_t(b[bi]->size) - yoff);
    if (len <= 0) {
      return "empty Scene chunk";
    }
    const char *p = a[ai]->buf + xoff, *q = b[bi]->buf + yoff;
    const int64_t start = pos;
    pos += len;
    ai += (xoff + len == int64_t(a[ai]->size));
    bi += (yoff + len == int64_t(b[bi]->size));
    if (p == q || !memcmp(p, q, len)) {
      continue;
    }
    for (int64_t j = 0; j < len; ++j) {
      const int64_t at = start + j;
      if (at < accepted_end || p[j] == q[j]) {
        continue;
      }
      while (at >= block.data_at + block.len) {
        if (!read_block(source, header, block.data_at + block.len, block)) {
          return "scene block";
        }
        if (block.sdna == layer_type) {
          layer = layer ? layer->next : scene.view_layers.first();
          base = nullptr;
          if (!layer || !bindings.scene_key(block.old, layer) || block.nr != 1 ||
              block.len != int64_t(sizeof(ViewLayer)))
          {
            return "view layer identity";
          }
        }
        if (block.sdna == base_type) {
          if (!layer) {
            return "base owner";
          }
          base = base ? base->next : BKE_view_layer_object_bases_get(layer)->first();
          if (!base || !bindings.scene_key(block.old, base) || block.nr != 1 ||
              block.len != int64_t(sizeof(Base)))
          {
            return "base identity";
          }
        }
      }
      const int64_t off = at - block.data_at;
      if (bad_type && bad_offset) {
        *bad_type = block.sdna;
        *bad_offset = off;
      }
      if (off < 0) {
        return "scene block header";
      }
      /* scene_blend_read_data unconditionally discards these serialized
       * cache fields. They have no allocation keys in the direct-link map. */
      if (block.data_at == header) {
        for (const Field &field : scene_caches) {
          if (size_t(off) >= field.offset && size_t(off) < field.offset + field.size) {
            accepted_end = block.data_at + field.offset + field.size;
            break;
          }
        }
        if (at < accepted_end) {
          continue;
        }
      }
      if (scene.ed && block.nr == 1 && block.len == sizeof(Editing) &&
          block.sdna == dna::sdna_struct_id_get<Editing>() && bindings.scene_key(block.old, scene.ed) &&
          size_t(off) >= offsetof(Editing, runtime) &&
          size_t(off) < offsetof(Editing, runtime) + sizeof(Editing::runtime)) {
        continue;
      }
      if (recalc_byte(size_t(off))) {
        if (block.data_at == header) {
          continue;
        }
        if (scene.master_collection && block.old == uint64_t(scene.master_collection) &&
            block.nr == 1 && block.len == sizeof(Collection) &&
            block.sdna == dna::sdna_struct_id_get<Collection>())
        {
          char id[sizeof(ID)];
          if (!target.read(block.data_at, id, sizeof(id)) ||
              memcmp(id + offsetof(ID, session_uid), &scene.master_collection->id.session_uid, 4))
          {
            return "master session UID";
          }
          plan.master.read(id);
          plan.tag_master = true;
          continue;
        }
      }
      if (block.sdna == layer_type && off >= int64_t(offsetof(ViewLayer, flag)) &&
          off < int64_t(offsetof(ViewLayer, flag) + sizeof(ViewLayer::flag)))
      {
        short before, after;
        const int64_t pos = block.data_at + offsetof(ViewLayer, flag);
        if (!source.read(pos, &before, 2) || !target.read(pos, &after, 2) ||
            (before ^ after) != VIEW_LAYER_RENDER || before != short(layer->flag))
        {
          return "view layer flags";
        }
        plan.render.append(layer);
        accepted_end = pos + 2;
        continue;
      }
      if (block.sdna == base_type && off >= int64_t(offsetof(Base, flag)) &&
          off < int64_t(offsetof(Base, flag) + sizeof(Base::flag)))
      {
        short before, after;
        uint64_t object;
        const int64_t pos = block.data_at + offsetof(Base, flag);
        if (!source.read(pos, &before, 2) || !target.read(pos, &after, 2) ||
            ((before ^ after) & ~(BASE_SELECTED | BASE_HIDDEN | restriction_flags)) != 0 ||
            before != short(base->flag) ||
            !source.read(block.data_at + offsetof(Base, object), &object, 8) ||
            object != uint64_t(base->object))
        {
          return "base flags or object";
        }
        if ((before ^ after) == BASE_SELECTED) {
          plan.toggle.append(base);
        }
        else {
          plan.restrictions.append({base, after});
        }
        accepted_end = pos + 2;
        continue;
      }
      if (block.sdna == layer_type && off >= int64_t(offsetof(ViewLayer, basact)) &&
          off < int64_t(offsetof(ViewLayer, basact) + sizeof(ViewLayer::basact)))
      {
        const int64_t pos = block.data_at + offsetof(ViewLayer, basact);
        uint64_t before, after;
        if (!source.read(pos, &before, 8) || !target.read(pos, &after, 8) ||
            !bindings.scene_key(before, layer->basact))
        {
          return "active base source";
        }
        Base *found = nullptr;
        if (after) {
          /* The writer emits one Base block per list element. Validate the
           * target's object too, in case an allocation was recycled. */
          int64_t pos_base = block.data_at + block.len;
          for (Base &candidate : BKE_view_layer_object_bases_get(layer)->items_mutable()) {
            if (bindings.scene_key(after, &candidate)) {
              WrittenBlock item{};
              uint64_t object;
              if (!read_block(source, header, pos_base, item) || item.sdna != base_type ||
                  item.nr != 1 || item.len != int64_t(sizeof(Base)) || item.old != after ||
                  !source.read(item.data_at + offsetof(Base, object), &object, 8) ||
                  object != uint64_t(candidate.object))
              {
                return "active base identity";
              }
              found = &candidate;
              break;
            }
            pos_base += header + sizeof(Base);
          }
          if (!found) {
            return "active base target";
          }
        }
        plan.active.append({layer, found});
        accepted_end = pos + 8;
        continue;
      }
      if (preserved_tool_value(scene, *dna, block, off)) {
        continue;
      }
      return "scene data";
    }
  }
  return nullptr;
}

}  // namespace blender::undo_tabs
