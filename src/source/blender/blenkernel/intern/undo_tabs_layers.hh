/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

namespace blender::undo_tabs {

/* BKE_view_layer_blend_write puts property trees AFTER the base blocks.
 * No base traversal on the common single-layer, rootless case. */
static bool layer_slice(ViewLayer &layer,
                        int type,
                        int64_t &at,
                        PropertySlice &slice,
                        StrippedRun &run,
                        std::string &error)
{
  WrittenBlock block{};
  do {
    if (!read_block(slice.stream, slice.header, at, block)) {
      return false;
    }
    at = block.data_at + block.len;
  } while (block.sdna != type);
  if (!bindings.scene_key(block.old, &layer) || block.len != sizeof(ViewLayer) || block.nr != 1) {
    return false;
  }
  char data[sizeof(ViewLayer)];
  if (!slice.stream.read(block.data_at, data, sizeof(data))) {
    return false;
  }
  memcpy(&slice.custom, data + offsetof(ViewLayer, id_properties), sizeof(void *));
  memcpy(&slice.system, data + offsetof(ViewLayer, system_properties), sizeof(void *));
  if (!slice.locate_roots(at)) {
    error = "ViewLayer properties: " + slice.error;
    return false;
  }
  for (const size_t off :
       {offsetof(ViewLayer, id_properties), offsetof(ViewLayer, system_properties)})
  {
    const int64_t begin = block.data_at + int64_t(off);
    run.ranges.push_back({begin, begin + int64_t(sizeof(void *)), true});
  }
  if (slice.end != slice.begin) {
    run.ranges.push_back({slice.begin, slice.end, false});
  }
  at = slice.end;
  return true;
}

static const char *plan_layers(Scene &scene,
                               const PropertySlice &source,
                               const PropertySlice &target,
                               StrippedRun &left,
                               StrippedRun &right,
                               PropertyPlan &plan,
                               bool &edit)
{
  int64_t a = source.end, b = target.end;
  const int type = DNA_struct_find_index_without_alias(DNA_sdna_current_get(), "ViewLayer");
  for (ViewLayer &layer : scene.view_layers) {
    PropertySlice before(source.stream, source.header), after(target.stream, target.header);
    std::string error = "ViewLayer identity";
    if (!layer_slice(layer, type, a, before, left, error) ||
        !layer_slice(layer, type, b, after, right, error))
    {
      return plan.fail(scene.id, error);
    }
    if (before.has_links || after.has_links) {
      PropertyPatch prior(&scene.id, &layer);
      if (const char *why = plan.read(scene.id, before, prior)) {
        return why;
      }
    }
    if (before.equals(after)) {
      continue;
    }
    if (const char *why = plan.stage(scene.id, before, after, &layer)) {
      return why;
    }
    edit = true;
  }
  return nullptr;
}

}  // namespace blender::undo_tabs
