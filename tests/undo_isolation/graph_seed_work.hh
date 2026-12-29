/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

/* Supply the node scan's rows and residual nodes. The production capture,
 * base dispatch, relation traversal and audited lookup run together. */
#define FOREACH_COLLECTION_VISIBLE_OBJECT_RECURSIVE_BEGIN(collection, ob, mode) \
  for (auto [ob] : (collection)->gobject)
#define FOREACH_COLLECTION_VISIBLE_OBJECT_RECURSIVE_END

namespace blender::deg::patch {
struct Scan {
  Depsgraph &graph;
  Snapshot &snapshot;
  Vector<Object *> indirect;
  Vector<ID *> residual_roots;
  const char *error = nullptr;
  Scan(Depsgraph &g, DepsgraphBuilderCache &, Snapshot &s, const Snapshot *)
      : graph(g), snapshot(s) {}
  void begin_build() {}
  void build_view_layer(Scene *, ViewLayer *layer, int) { layer->scan(graph, snapshot); }
  void drain() {}
  void upgrade_bases() {}
};

const char *seal(Depsgraph &probe, Snapshot &)
{
  assert(!probe.patch_probe);
  return nullptr;
}

void seed(bool extended)
{
  Main main;
  Scene scene;
  ViewLayer layer;
  Depsgraph graph(&main, &scene, &layer, 0);
  Snapshot s;
  Object cube, light, camera, instancer, grandparent, parent, other, outside;
  ID material{ID_MA}, mesh{ID_ME}, lamp{ID_LA}, lens{ID_CA};
  cube.data = &mesh;
  light.data = &lamp;
  camera.data = &lens;
  scene.camera = &camera;
  Collection root, group;
  root.gobject = {{&cube}, {&light}, {&camera}};
  IDProperty extra{{&outside.id}};
  if (extended) {
    cube.parent = other.parent = outside.parent = &parent;
    parent.parent = &grandparent;
    other.data = &mesh;
    group.gobject = {{&other}, {&cube}};
    group.id.properties = &extra;
    instancer.instance_collection = &group;
    root.gobject = {{&instancer}, {&light}, {&camera}, {&parent}, {&grandparent}};
    root.children = {{&group}};
  }

  std::deque<IDNode> nodes;
  layer.scan = [&](Depsgraph &probe, Snapshot &snapshot) {
    nodes.clear();
    auto add = [&](ID &id, Kind kind, bool base = false) -> Row & {
      const int index = snapshot.rows.size();
      snapshot.index.add(&id, index);
      snapshot.rows.append({&id, {uint32_t(index + 1), kind}});
      Row &row = snapshot.rows.last();
      if (base) {
        row.base = snapshot.bases.size();
        snapshot.bases.append(&id);
        snapshot.base_rows.append(index);
      }
      if (kind == Kind::Opaque) {
        IDNode &node = nodes.emplace_back();
        node.id_orig = &id;
        node.id_type = id.id_type();
        node.has_base = base;
        probe.id_hash[&id] = &node;
        probe.id_nodes.append(&node);
      }
      return row;
    };
    add(scene.id, Kind::Opaque);
    add(root.id, Kind::Collection);
    snapshot.hierarchy.append_as(&root.id, &scene.id);
    if (extended) {
      add(instancer.id, Kind::Object, true);
      snapshot.instances[&instancer.id] = {&group.id};
      Row &row = add(group.id, Kind::Collection);
      row.layer_member = row.shape.expanded = true;
      snapshot.flat_properties.add(&extra);
      snapshot.hierarchy.append_as(&group.id, &root.id);
      snapshot.hierarchy.append_as(&group.id, &root.id);
      add(outside.id, Kind::Object);
    }
    add(light.id, Kind::Opaque, true);
    add(lamp, Kind::Opaque);
    add(cube.id, Kind::Object, true);
    add(mesh, Kind::Mesh).shape.count = extended ? 3 : 1;
    add(material, Kind::Material);
    snapshot.slots.append(&material);
    add(camera.id, Kind::Opaque, true);
    add(lens, Kind::Opaque);
    if (extended) {
      add(parent.id, Kind::Object, true);
      add(grandparent.id, Kind::Object, true);
      Row &user = add(other.id, Kind::Object, true);
      user.shape.first = 3;
      user.shape.count = 1;
      user.shape.deep = snapshot.find(&cube.id)->shape.deep = &group.id;
      snapshot.slots = {&material, nullptr, &material, &material};
    }
  };

  graph.id_nodes.resize(extended ? 15 : 9);
  const char *error = capture(graph, s);
  for (const Row &row : s.rows)
    assert(row.unresolved == 0);
  assert(!error && s.find(&cube.id) && s.find(&material));
  assert((s.probe->flag_users == Vector<ID *>{&light.id, &camera.id}));
  if (extended) {
    const Vector<OwnerVisit> owners{
        {&grandparent.id, &parent.id, &parent.id, -1},
        {&parent.id, &outside.id, &outside.id, -1},
        {&parent.id, &other.id, &other.id, -1},
        {&material, &other.id, &other.id, -1},
        {&material, &mesh, &other.id, -1}, {&material, &mesh, &other.id, -1},
        {&parent.id, &cube.id, &cube.id, -1},
        {&material, &mesh, &cube.id, -1}, {&material, &mesh, &cube.id, -1}};
    assert(s.visits.as_span() == owners.as_span());
    using Pair = std::pair<ID *, ID *>;
    Vector<Pair> expected{{&group.id, &other.id}, {&group.id, &cube.id}};
    for (auto member : root.gobject)
      expected.append_as(&root.id, &member.ob->id);
    expected.append_as(&scene.id, &root.id);
    expected.append_as(&group.id, &other.id);
    expected.append_as(&group.id, &cube.id);
    expected.append_as(&root.id, &group.id);
    assert(s.layer_order.as_span() == expected.as_span());
  }
  else {
    assert((s.visits == Vector<OwnerVisit>{{&material, &mesh, &cube.id, -1}}));
  }

  // A real residual dependency on the omitted cube must still fail.
  layer.missing_input = &cube.id;
  error = capture(graph, s);
  assert(error && STREQ(error, "opaque_lookup") && s.blocker == &cube.id);
  assert(s.find(&cube.id)->unresolved == 1);
}
}  // namespace blender::deg::patch

int main()
{
  blender::deg::patch::seed(false);
  blender::deg::patch::seed(true);
}
