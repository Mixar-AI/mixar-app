/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/* Private to writefile.cc, inside namespace blender. Also usable by the
 * checkpoint sink: supply a range-local writer and an ordered slab/remap
 * publisher instead of the memfile adapter. Never reorder around a callback
 * that can mutate nested data. No task or input borrow escapes the barrier. */
namespace write_ranges {

constexpr int64_t minimum_file = 2048;
constexpr int64_t minimum_run = 256;
constexpr int64_t batch_size = 8192;
constexpr int64_t grain = 128;

/* Bound worker stack use. Overflow handling in IDP_WriteIDPArray can
 * free replacement arrays, invoking Mixar's Python wrapper release listener.
 * Only read shallow groups, leaf properties and primitive arrays here. */
static bool properties_safe(const IDProperty *prop, const int depth = 0)
{
  if (!prop) {
    return true;
  }
  if (depth > 16 || prop->type == IDP_IDPARRAY ||
      (prop->type == IDP_ARRAY && prop->subtype == IDP_GROUP))
  {
    return false;
  }
  if (prop->type == IDP_GROUP) {
    for (const IDProperty &child : prop->data.group) {
      if (!properties_safe(&child, depth + 1)) {
        return false;
      }
    }
  }
  return true;
}

/* Audit covers the callbacks at the 5.3 pin, not the disk compatibility
 * branches. Asset/override/animation, linking, previews, modifier dispatch,
 * caches and embedded IDs stay serial. */
static bool audited(const ID &id)
{
  if (!id.session_uid || id.lib || id.asset_data || id.library_weak_reference ||
      id.override_library)
  {
    return false;
  }
  switch (id.id_type()) {
    case ID_OB: {
      const auto &ob = id_cast<const Object &>(id);
      return !ob.adt && !ob.pose && ob.constraints.is_empty() && !ob.mpath && !ob.pd && !ob.soft &&
             !ob.rigidbody_object && !ob.rigidbody_constraint && !ob.iuser &&
             ob.particlesystem.is_empty() && ob.modifiers.is_empty() && ob.shader_fx.is_empty() &&
             ob.pc_ids.is_empty() && !ob.preview && !ob.lightgroup && !ob.light_linking &&
             !ob.lightprobe_cache;
    }
    case ID_ME: {
      const auto &me = id_cast<const Mesh &>(id);
      /* AttributeStorage::runtime is read through the private DNA copy.
       * CustomData external writes are disk-only. The memfile adapter
       * intercepts write_shared before any layer-specific write function. */
      return !me.adt && me.runtime && me.attribute_storage.runtime && !me.vert_data.external &&
             !me.edge_data.external && !me.face_data.external && !me.corner_data.external;
    }
    case ID_GR: {
      const auto &collection = id_cast<const Collection &>(id);
      return !collection.preview && !collection.importer && collection.exporters.is_empty();
    }
    default:
      return false;
  }
}

template<typename Function> void parallel(const int64_t count, const Function &run)
{
  threading::isolate_task([&]() { threading::parallel_for(IndexRange(count), grain, run); });
}

template<typename IDs, typename Batch, typename Serial>
void ordered(const IDs &ids, Batch batch, Serial serial, bool parallel_audit = false)
{
  const int64_t size = ids.size();
  int64_t i = 0;
  while (i < size) {
    if (!audited(*ids[i])) {
      serial(ids[i++]);
      continue;
    }
    const int64_t first = i++;
    /* Only look ahead within this batch. A serial callback can change
     * later eligibility, so discard everything beyond the first barrier. */
    const int64_t limit = std::min(size - first, batch_size);
    while (i - first < std::min(limit, minimum_run) && audited(*ids[i])) {
      ++i;
    }
    if (i - first < minimum_run) {
      for (int64_t j = first; j < i; ++j) {
        serial(ids[j]);
      }
      continue;
    }
    if (parallel_audit && limit >= 2 * minimum_run) {
      bool safe[batch_size];
      parallel(limit, [&](const IndexRange range) {
        for (const int64_t j : range) {
          safe[j] = audited(*ids[first + j]);
        }
      });
      while (i - first < limit && safe[i - first]) {
        ++i;
      }
    }
    else {
      while (i - first < limit && audited(*ids[i])) {
        ++i;
      }
    }
    batch(first, i - first);
  }
}

}  // namespace write_ranges
