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

/* A sink without a native nested-record audit only accepts empty inputs. */
template<class T> static bool inline_animation(const T &adt) { return !adt; }
template<class T> static bool inline_stack(const T &stack) { return stack.is_empty(); }

/* Audit covers the callbacks at the 5.3 pin, not the disk compatibility
 * branches. Only a live probe can read audited inline stacks. Asset,
 * override, simulation, preview and embedded-ID callbacks stay serial. */
static bool audited(const ID &id, bool probe = false)
{
  /* The live writer emits LibraryWeakReference as one inline string pair.
   * Disk and history writers retain their original ordering barriers. */
  if (!id.session_uid || id.lib || id.asset_data || (!probe && id.library_weak_reference) ||
      id.override_library)
  {
    return false;
  }
  switch (id.id_type()) {
    case ID_OB: {
      const auto &ob = id_cast<const Object &>(id);
      if (ob.pose || !ob.constraints.is_empty() || ob.mpath || ob.soft ||
          !ob.particlesystem.is_empty() || !ob.shader_fx.is_empty() ||
          !ob.pc_ids.is_empty() || ob.preview || ob.lightprobe_cache)
      {
        return false;
      }
      if (probe) {
        return inline_animation(ob.adt) && inline_stack(ob.modifiers);
      }
      return !ob.adt && !ob.pd && !ob.rigidbody_object && !ob.rigidbody_constraint &&
             !ob.iuser && ob.modifiers.is_empty() && !ob.lightgroup && !ob.light_linking;
    }
    case ID_ME: {
      const auto &me = id_cast<const Mesh &>(id);
      /* AttributeStorage::runtime is read through the private DNA copy.
       * CustomData external writes are disk-only. The memfile adapter
       * intercepts write_shared before any layer-specific write function. */
      return (!me.adt || (probe && inline_animation(me.adt))) && me.runtime && me.attribute_storage.runtime && !me.vert_data.external &&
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
void ordered(const IDs &ids,
             Batch batch,
             Serial serial,
             bool parallel_audit = false,
             int64_t threshold = minimum_run,
             bool probe = false)
{
  const int64_t size = ids.size();
  int64_t i = 0;
  while (i < size) {
    if (!audited(*ids[i], probe)) {
      serial(ids[i++]);
      continue;
    }
    const int64_t first = i++;
    /* Only look ahead within this batch. A serial callback can change
     * later eligibility, so discard everything beyond the first barrier. */
    const int64_t limit = std::min(size - first, batch_size);
    while (i - first < std::min(limit, threshold) && audited(*ids[i], probe)) {
      ++i;
    }
    if (i - first < threshold) {
      for (int64_t j = first; j < i; ++j) {
        serial(ids[j]);
      }
      continue;
    }
    if (parallel_audit && limit >= 2 * minimum_run) {
      bool safe[batch_size];
      parallel(limit, [&](const IndexRange range) {
        for (const int64_t j : range) {
          safe[j] = audited(*ids[first + j], probe);
        }
      });
      while (i - first < limit && safe[i - first]) {
        ++i;
      }
    }
    else {
      while (i - first < limit && audited(*ids[i], probe)) {
        ++i;
      }
    }
    batch(first, i - first);
  }
}

}  // namespace write_ranges
