/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "graph_patch.hh"
#include "graph_patch_boundary.hh"

#include "ANIM_action.hh"
#include "BKE_idprop.hh"
#include "BKE_modifier.hh"
#include "DNA_anim_types.h"
#include "DNA_collection_types.h"
#include "DNA_key_types.h"
#include "DNA_layer_types.h"
#include "DNA_modifier_types.h"
#include "DNA_object_types.h"
#include "DNA_scene_types.h"

namespace blender::deg::patch {

/* An allocated container alone emits no animation or driver component. */
bool animation(const AnimData *adt)
{
  return adt && (adt->action || !adt->drivers.is_empty() || !adt->nla_tracks.is_empty());
}

bool has_links(IDProperty *properties)
{
  bool found = false;
  if (properties) {
    IDP_foreach_property(properties, IDP_TYPE_FILTER_ID, [&](IDProperty *prop) {
      found |= prop->data.pointer != nullptr;
    });
  }
  return found;
}

namespace {
template<class T> void append(std::string &out, const T &value)
{
  static_assert(std::is_trivially_copyable_v<T>);
  out.append(reinterpret_cast<const char *>(&value), sizeof(value));
}

/* Follow exactly the channelbags visited by build_animdata_action_targets.
 * Accept only local transform, visibility and resolved shape value channels. */
bool local_action(AnimData &adt, std::string &out, Snapshot &s, const Key *key)
{
  if (!adt.drivers.is_empty() || !adt.nla_tracks.is_empty())
    return false;
  if (!adt.action)
    return true;
  animrig::Action &action = adt.action->wrap();
  for (TimeMarker &marker : action.markers) {
    if (has_links(marker.prop))
      return false;
  }
  append(out, adt.action->id.session_uid);
  append(out, adt.slot_handle);
  append(out, action.is_empty());
  animrig::Slot *slot = action.slot_for_handle(adt.slot_handle);
  if (!slot)
    return false;
  for (animrig::Layer *layer : action.layers()) {
    for (animrig::Strip *strip : layer->strips()) {
      if (strip->type() != animrig::Strip::Type::Keyframe)
        return false;
      auto *channels = strip->data<animrig::StripKeyframeData>(action).channelbag_for_slot(*slot);
      if (!channels)
        continue;
      for (FCurve *curve : channels->fcurves()) {
        const StringRefNull path = curve->rna_path();
        if (s.expired())
          return false;
        if (key) {
          if (curve->array_index != 0 || !key_channel(key->block, path.c_str()))
            return false;
        }
        else if (!ELEM(path,
                  "location",
                  "rotation_euler",
                  "rotation_quaternion",
                  "rotation_axis_angle",
                  "scale",
                  "delta_location",
                  "delta_rotation_euler",
                  "delta_rotation_quaternion",
                  "delta_scale",
                  "hide_viewport",
                  "hide_render"))
          return false;
        append(out, curve->array_index);
        out.append(path.c_str(), path.size() + 1);
      }
    }
  }
  return true;
}
}  // namespace

/* The action is an ordinary boundary input. The mesh owns the Key
 * operations, including the links from its individual named blocks. */
bool local_key(Key &key, Snapshot &s, std::string &channels)
{
  return !animation(key.adt) ||
         (key.adt->action && !key.adt->action->id.lib && !key.adt->action->id.override_library &&
          local_action(*key.adt, channels, s, &key));
}

bool stack_inputs(Object &ob, Snapshot &s, std::string &out);

bool local_stack(Object &ob, Snapshot &s)
{
  /* Finish screening the action before publishing any stack links. */
  std::string out, channels;
  if (ob.adt && (!ob.adt->nla_tracks.is_empty() ||
                 (ob.adt->action && !local_action(*ob.adt, channels, s, nullptr))))
    return false;
  if (!ob.modifiers.is_empty() || !ob.constraints.is_empty() ||
      (ob.adt && !ob.adt->drivers.is_empty()))
  {
    if (!stack_inputs(ob, s, out))
      return false;
  }
  if (!channels.empty() || !out.empty()) {
    /* The trailing length makes the pair unambiguous. */
    out.append(channels);
    append(out, channels.size());
  }
  if (!out.empty())
    s.stacks.add_new(&ob.id, std::move(out));
  return true;
}

bool stack_changes(Snapshot &old, Snapshot &now, Plan &plan)
{
  auto changed = [&](ID *id) {
    Row *before = old.find(id);
    Row *after = now.find(id);
    if (!replaceable(before->shape, after->shape)) {
      now.blame(id);
      return true;
    }
    if (after->node) {
      after->node = nullptr;
      plan.removed.append(before);
      plan.added.append(after);
    }
    return false;
  };
  for (auto item : now.instances.items()) {
    const auto *previous = old.instances.lookup_ptr(item.key);
    if (old.find(item.key) && (!previous || previous->as_span() != item.value.as_span()) &&
        changed(item.key))
      return true;
  }
  for (ID *id : old.instances.keys()) {
    if (now.find(id) && !now.instances.contains(id) && changed(id))
      return true;
  }
  for (auto entry : now.stacks.items()) {
    if (!old.find(entry.key))
      continue;
    const auto *prior = old.stacks.lookup_ptr(entry.key);
    if (!prior || *prior != entry.value) {
      if (changed(entry.key))
        return true;
    }
  }
  for (ID *id : old.stacks.keys()) {
    if (now.find(id) && !now.stacks.contains(id)) {
      if (changed(id))
        return true;
    }
  }
  return false;
}

const char *memberships(Snapshot &s)
{
  Set<ID *> visited;

  for (auto [id, parent] : s.hierarchy) {
    if (!visited.add(id))
      continue;
    /* Expanded memberships are already in the flat rows. Do not revisit their DNA. */
    if (s.find(id)->shape.expanded)
      continue;
    int i = 0;
    for (CollectionObject &member : id_cast<Collection *>(id)->gobject) {
      if ((i++ & 255) == 0 && s.expired())
        return "budget";
      Row *row = s.find(&member.ob->id);
      if (!row)
        continue;
      if (row->shape.collection)
        s.memberships.append_as(row->id, id);
      else
        row->shape.collection = id;
    }
  }
  for (auto [object, collection] : s.extra_deep) {
    if (visited.contains(collection)) {
      Row &row = *s.find(object);
      if (row.shape.collection)
        s.memberships.append_as(object, collection);
      else
        row.shape.collection = collection;
    }
  }
  return nullptr;
}

}  // namespace blender::deg::patch
