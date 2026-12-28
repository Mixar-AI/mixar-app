/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

namespace blender::undo_tabs {

static std::string field_name(int type, size_t offset)
{
  const SDNA *dna = DNA_sdna_current_get();
  if (type > 0 && type < dna->structs.size()) {
    const auto *st = dna->structs[type];
    std::string owner(dna->types[st->type_index]);
    for (int i = 0; i < st->members_num; ++i) {
      const auto &m = st->members[i];
      const std::string name(dna->members[m.member_index]);
      const bool pointer = name.starts_with("*") || name.starts_with("(*");
      const size_t stride = pointer ? dna->pointer_size : dna->types_size[m.type_index];
      const size_t len = stride * dna->members_array_num[m.member_index];
      if (offset < len) {
        if (!pointer && stride && dna->types[m.type_index] == "ID") {
          return owner + "." +
                 field_name(DNA_struct_find_index_without_alias(dna, "ID"), offset % stride);
        }
        return owner + "." + name;
      }
      offset -= len;
    }
    return owner + " padding";
  }
  return "DATA byte " + std::to_string(offset);
}

/* Only on failure. Identify the first differing DATA member without
 * assuming the two streams have matching physical chunk boundaries. */
static std::string data_difference(const UndoTabReuse::Runs &runs, int64_t header,
                                   bool reader = false)
{
  const auto a = run_chunks(runs.source), b = run_chunks(runs.target);
  const IdStream source(a), target(b);
  WrittenBlock x{}, y{};
  for (int64_t at = 0; at < source.size && at < target.size; at = x.data_at + x.len) {
    if (!read_block(source, header, at, x) || !read_block(target, header, at, y)) {
      return "DATA header " + std::to_string(at);
    }
    /* The reader already reports a relocated owner. Show its first payload difference. */
    if (x.len != y.len || x.sdna != y.sdna || x.nr != y.nr || x.code != y.code) {
      return "block layout at " + std::to_string(at) + " SDNA " + std::to_string(x.sdna) +
             "/" + std::to_string(y.sdna);
    }
    if ((at || !reader) && x.old != y.old) {
      return "unpaired allocation at " + std::to_string(at) + " SDNA " + std::to_string(x.sdna);
    }
    for (int64_t i = 0; i < x.len;) {
      char p[512], q[512];
      const int64_t n = std::min<int64_t>(sizeof(p), x.len - i);
      if (!source.read(x.data_at + i, p, n) || !target.read(y.data_at + i, q, n)) {
        break;
      }
      if (memcmp(p, q, n)) {
        for (int64_t j = 0; j < n; ++j) {
          const int64_t off = i + j;
          if (p[j] == q[j] || ((!at || (reader && x.sdna == dna::sdna_struct_id_get<bNodeTree>())) &&
                               recalc_byte(off))) {
            continue;
          }
          if (!reader && !at && runs.source->size >= size_t(header) + sizeof(Object) &&
              x.len == sizeof(Object) && x.code == ID_OB)
          {
            bool channel = false;
            for (const Field field : channels) {
              channel |= size_t(off) >= field.offset && size_t(off) < field.offset + field.size;
            }
            if (channel) {
              continue;
            }
          }
          if (!x.sdna) {
            return "DATA byte " + std::to_string(x.data_at + off);
          }
          return field_name(x.sdna, x.nr > 1 && x.len >= x.nr ? off % (x.len / x.nr) : off);
        }
      }
      i += n;
    }
  }
  return "DATA length " + std::to_string(source.size) + "/" + std::to_string(target.size);
}

/* The graph builder inspects render mode, sequencer and compositor settings.
 * Restore only value fields independent of graph construction. Never copy
 * owned render substructures, cursor or ToolSettings from saved bytes. */
struct RenderPatch {
  const char *target = nullptr;
  const char *units = nullptr;
  bool changed = false, frame = false;
#define MIXAR_RENDER(field) \
  Field \
  { \
    offsetof(RenderData, field), sizeof(RenderData::field) \
  }
  static constexpr Field values[] = {MIXAR_RENDER(cfra),
                                     MIXAR_RENDER(subframe),
                                     MIXAR_RENDER(xsch),
                                     MIXAR_RENDER(ysch),
                                     MIXAR_RENDER(size),
                                     MIXAR_RENDER(xasp),
                                     MIXAR_RENDER(yasp),
                                     MIXAR_RENDER(pic)};
#undef MIXAR_RENDER

  bool prepare(const char *x, const char *y, char *masked, std::string &reason)
  {
    /* UnitSettings is entirely inline scalar DNA. No ID or graph links. */
    if (memcmp(x + offsetof(Scene, unit), y + offsetof(Scene, unit), sizeof(Scene::unit))) {
      units = y + offsetof(Scene, unit);
      memcpy(masked + offsetof(Scene, unit), units, sizeof(Scene::unit));
      changed = true;
    }
    const char *before = x + offsetof(Scene, r);
    target = y + offsetof(Scene, r);
    if (!memcmp(before, target, sizeof(RenderData))) {
      return true;
    }
    for (size_t i = 0; i < sizeof(RenderData); i++) {
      if (before[i] == target[i]) {
        continue;
      }
      bool safe = false;
      for (const Field field : values) {
        if (i >= field.offset && i < field.offset + field.size) {
          frame |= field.offset == offsetof(RenderData, cfra) ||
                   field.offset == offsetof(RenderData, subframe);
          safe = true;
          break;
        }
      }
      if (!safe) {
        reason = "Scene.r " +
                 field_name(
                     DNA_struct_find_index_without_alias(DNA_sdna_current_get(), "RenderData"), i);
        return false;
      }
      masked[offsetof(Scene, r) + i] = target[i];
      changed = true;
    }
    return true;
  }

  void apply(Scene &scene) const
  {
    if (units) {
      memcpy(&scene.unit, units, sizeof(scene.unit));
    }
    if (frame) {
      for (ViewLayer &layer : scene.view_layers) {
        if (Depsgraph *graph = BKE_scene_get_depsgraph(&scene, &layer)) {
          DEG_graph_time_tag_update(graph);
        }
      }
    }
    if (changed) {
      for (const Field field : values) {
        memcpy(
            reinterpret_cast<char *>(&scene.r) + field.offset, target + field.offset, field.size);
      }
    }
  }
};

}  // namespace blender::undo_tabs
