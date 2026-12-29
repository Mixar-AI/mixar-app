/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "graph_patch_properties.hh"
#include "graph_patch_prefetch.hh"

#include "BKE_idprop.hh"
#include "DNA_collection_types.h"
#include "DNA_layer_types.h"
#include "DNA_object_types.h"

namespace blender::deg::patch {

int PropertyWalk::push(ID &id, Kind kind, const void *data, const void *parent)
{
  const int i = s.rows.size();
  s.index.add(&id, i);
  s.rows.append(Row{&id, {id.session_uid, kind, data, parent}});
  return i;
}

void PropertyWalk::walk(
    ID &owner, IDProperty *root, IDProperty &p, const PropertyPath *parent, int index)
{
  if (!ELEM(p.type, IDP_GROUP, IDP_IDPARRAY, IDP_ID))
    return;
  if (error)
    return;
  if (depth >= 128 || (!(visits++ & 127) && s.expired())) {
    error = depth >= 128 ? "property_depth" : "budget";
    s.blame(&owner);
    return;
  }
  ++depth;
  const PropertyPath path{parent, p.name, int(p.type), index};
  if (p.type == IDP_GROUP) {
    for (IDProperty &child : p.data.group)
      walk(owner, root, child, &path, -1);
  }
  else if (p.type == IDP_IDPARRAY) {
    IDProperty *array = IDP_property_array_get(&p);
    for (int i = 0; i < p.len && !error; ++i)
      walk(owner, root, array[i], &path, i);
  }
  else if (p.type == IDP_ID && p.data.pointer) {
    ID *id = static_cast<ID *>(p.data.pointer);
    s.flat_properties.add(root);
    path.link(s.links.lookup_or_add_default(&owner), id, id->session_uid);
    if (id->id_type() == ID_GR)
      collection(*id_cast<Collection *>(id), false, context_visible);
    else
      target(*id);
    if (!error && !s.find(id)) {
      s.blame(id);
      error = "property_root";
    }
  }
  --depth;
}

void PropertyWalk::property(ID &id, IDProperty *prop)
{
  if (!prop || error || s.flat_properties.contains(prop))
    return;
  walk(id, prop, *prop, nullptr, prop == id.properties ? 0 : 1);
}

void PropertyWalk::properties(ID &id)
{
  property(id, id.properties);
  property(id, id.system_properties);
}

void PropertyWalk::layers(LayerCollection &layer, ID *parent)
{
  Collection &c = *layer.collection;
  if (error || (c.flag & COLLECTION_HIDE_VIEWPORT))
    return;
  if (!(layer.flag & LAYER_COLLECTION_EXCLUDE)) {
    s.hierarchy.append_as(&c.id, parent);
    parent = &c.id;
    collection(c, true, true);
    if (!error)
      s.find(&c.id)->layer_member = true;
  }
  for (LayerCollection &child : layer.layer_collections)
    layers(child, parent);
}

void PropertyWalk::collection(Collection &c, bool shallow, bool parent_visible)
{
  if (error)
    return;
  if (depth >= 128 || s.expired()) {
    error = depth >= 128 ? "collection_depth" : "budget";
    s.blame(&c.id);
    return;
  }
  const bool visible = parent_visible && !(c.flag & COLLECTION_HIDE_VIEWPORT);
  Row *row = s.find(&c.id);
  if (!row) {
    const int i = push(c.id, Kind::Collection);
    s.rows[i].shape.visible = visible;
    const bool saved = context_visible;
    context_visible = parent_visible;
    properties(c.id);
    context_visible = saved;
    row = &s.rows[i];
  }
  if (error || shallow)
    return;
  /* When a residual builder visits this collection too, its certificate
   * pins membership and all those IDs. Record the direct walk independently
   * for visibility promotions and layer overlap. */
  /* An expansion after the shallow visit inherits the original node visibility.
   * Re-enter an invisible collection once to promote its members when necessary. */
  const bool first = !row->shape.expanded;
  if (!first && (!visible || row->shape.visible || !revisited.add(&c.id)))
    return;
  row->shape.expanded = true;
  const bool saved = context_visible;
  context_visible = visible;
  ++depth;
  ReadAhead<CollectionObject> future;
  if (first && s.base_rows.is_empty())
    future.start(c.gobject.first(), s);
  int n = 0;
  for (CollectionObject &member : c.gobject) {
    if (!(n++ & 127) && s.expired()) {
      error = "budget";
      s.blame(&c.id);
      break;
    }
    future.step(member.ob, s);
    Object &ob = *member.ob;
    /* An ordinal is only a hint. Check today's member pointer against an
     * already captured row. A reorder, undo remap or earlier expansion can
     * invalidate every hint without changing the result of the walk. */
    const int64_t offset = s.member_rows.size();
    int index = previous && offset < previous->member_rows.size() ? previous->member_rows[offset] :
                                                                    -1;
    if (index >= 0 && index < s.rows.size() && s.rows[index].id == &ob.id &&
        s.rows[index].shape.kind == Kind::Object && !s.rows[index].instances_collection)
      s.rows[index].shape.visible |= visible;
    else {
      index = object(ob, -1, 0, visible);
      if (error || index < 0) {
        if (!error)
          error = "missing_member";
        break;
      }
    }
    s.member_rows.append(index);
    Row *user = &s.rows[index];
    if (first) {
      /* A nested empty contributes the geometry of its referenced
       * collection even when hidden from the instancer's visible list. */
      if (user->shape.kind == Kind::Object ? user->instances_collection :
                                             ob.type == OB_EMPTY && ob.instance_collection)
        s.children.append_as(&c.id, &ob.instance_collection->id);
      if (!user->shape.deep)
        user->shape.deep = &c.id;
      else
        s.extra_deep.append_as(&ob.id, &c.id);
    }
  }
  for (CollectionChild &child : c.children) {
    if (error)
      break;
    if (first)
      s.children.append_as(&c.id, &child.collection->id);
    collection(*child.collection, false, visible);
  }
  context_visible = saved;
  --depth;
}

const char *property_changes(Snapshot &old, Snapshot &now)
{
  for (auto item : now.links.items()) {
    if (!old.find(item.key))
      continue;
    const auto *before = old.links.lookup_ptr(item.key);
    if (!before || *before != item.value) {
      now.blame(item.key);
      return "property_links";
    }
  }
  for (ID *owner : old.links.keys()) {
    if (now.find(owner) && !now.links.contains(owner)) {
      now.blame(owner);
      return "property_links";
    }
  }
  /* A new owner can bring its own roots. The ID difference checks
   * admission and the append pass dispatches all flat roots explicitly. */
  return nullptr;
}
}  // namespace blender::deg::patch
