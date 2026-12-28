/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

namespace blender::deg::patch {
bool independent_output(const Relation &, const Snapshot &) { return false; }

struct Item {
  bNodeTree storage{};
  ID &id = storage.id;
  IDNode node{};
  ComponentNode component{};
  OperationNode op{};
  Item(uint32_t uid, int type = ID_OB, OperationCode code = OperationCode::OTHER)
  {
    id.type = type;
    node.id_orig = &id;
    node.id_type = type;
    node.id_orig_session_uid = uid;
    node.components[0] = &component;
    component.owner = &node;
    component.operations.append(&op);
    op.owner = &component;
    op.opcode = code;
  }
  Row &insert(Snapshot &s, Kind kind, bool arriving = false)
  {
    s.index.add(&id, s.rows.size());
    s.rows.append({&id, {node.id_orig_session_uid, kind}, arriving ? nullptr : &node});
    Row &row = s.rows.last();
    row.copy = CopyState::Clean;
    row.rebuilding = arriving;
    return row;
  }
};

struct Case {
  Snapshot old, now;
  Plan plan;
  Depsgraph graph;
  std::deque<Relation> pool;
  Case()
  {
    old.reset(1600);
    old.operations = 10000;
    now.reset(1600);
    now.probe = std::make_unique<Depsgraph>();
  }
  Relation *link(Item &a, Item &b, const char *label, int flag = 0)
  {
    pool.push_back({&a.op, &b.op, label, flag});
    a.op.outlinks.append(&pool.back());
    b.op.inlinks.append(&pool.back());
    return &pool.back();
  }
};

void bases(int retained, int count, int dependencies)
{
  Case c;
  Item scene(1, ID_GR, OperationCode::VIEW_LAYER_EVAL);
  Item fresh(1, ID_GR, OperationCode::VIEW_LAYER_EVAL);
  scene.insert(c.old, Kind::Root);
  scene.insert(c.now, Kind::Root);
  c.now.probe->id_hash[&scene.id] = &fresh.node;
  const char *base = "View Layer flags to Object";
  const char *end = "View Layer -> Scene Eval";
  std::deque<Item> items;
  for (int i = 0; i < retained + count; ++i) {
    Item &it = items.emplace_back(i + 2, ID_OB, OperationCode::OBJECT_FROM_LAYER_ENTRY);
    bool added = i >= retained;
    bool unit = added && i == retained;
    Row &row = it.insert(c.now, unit ? Kind::Opaque : Kind::Object, added);
    if (!added) {
      it.insert(c.old, Kind::Object).base = row.old_base = i;
      c.old.bases.append(&it.id);
      c.link(scene, it, base);
    }
    if (unit) {
      c.plan.arriving.add(row.shape.uid);
      c.now.probe->id_hash[&it.id] = &it.node;
      c.link(fresh, it, base);
    }
  }
  for (int i = 0; i < retained + count; ++i) {
    int j = count == 1 ? i : (i + retained) % (retained + count);
    c.now.base_rows.append(j + 1);
    c.now.rows[j + 1].base = i;
    c.now.bases.append(&items[j].id);
    if (j == retained)
      c.now.residual_bases.append(i);
  }
  // Dependencies enter the same unit, but only its object owns a base.
  for (int i = 0; i < dependencies; ++i) {
    Item &data = items.emplace_back(2000 + i, ID_ME);
    data.insert(c.now, Kind::Opaque, true);
    c.plan.arriving.add(data.node.id_orig_session_uid);
    c.now.probe->id_hash[&data.id] = &data.node;
  }
  Relation *terminator = c.link(scene, scene, end);
  c.link(fresh, fresh, end);
  c.plan.order_bases = true;
  assert(!plan_layer_order(c.old, c.now, c.plan));
  assert(c.plan.view_slots.last() == terminator);
  for (int j = retained + count; j-- > retained;) {
    const int slot = c.now.find(&items[j].id)->base;
    assert(!c.plan.view_slots[slot]);
    c.plan.view_slots[slot] = c.link(scene, items[j], base);
  }
  scene.op.outlinks = std::move(c.plan.view_slots);
  for (int i : c.now.bases.index_range())
    assert(scene.op.outlinks[i]->to == &items[c.now.base_rows[i] - 1].op);
  assert(scene.op.outlinks.last() == terminator);
}

void collections()
{
  Case c;
  Item parent(1, ID_GR), child(2, ID_GR), a(3), b(4);
  Row &p = parent.insert(c.now, Kind::Collection);
  child.insert(c.now, Kind::Collection);
  a.insert(c.now, Kind::Opaque);
  Row &q = b.insert(c.now, Kind::Object, true);
  const char *name = "Collection -> Object hierarchy";
  auto *last = c.link(parent, child, "Collection hierarchy", RELATION_CHECK_BEFORE_ADD);
  c.link(parent, a, name);
  c.link(parent, a, name);
  for (int i = 0; i < 2; ++i) {
    c.now.layer_order.append_as(&parent.id, &b.id);
    c.now.layer_order.append_as(&parent.id, &a.id);
    c.plan.links.append({&p, &q, LinkKind::Member});
  }
  c.now.layer_order.append_as(&parent.id, &child.id);
  assert(!plan_layer_order(c.old, c.now, c.plan));
  for (auto &link : c.plan.links)
    link.edge = c.link(parent, b, name);
  q.node = &b.node;
  publish_layer_order(c.plan);
  for (int i = 0; i < 4; ++i)
    assert(parent.op.outlinks[i]->to == (i % 2 ? &a.op : &b.op));
  assert(parent.op.outlinks.last() == last);
  assert(a.op.inlinks.first() == parent.op.outlinks[1]);
  Plan missing;
  q.node = &b.node;
  c.now.layer_order.append_as(&parent.id, &a.id);
  assert(STREQ(plan_layer_order(c.old, c.now, missing), "layer_overlap"));
}

void owners(bool material)
{
  Case c;
  int type = material ? ID_MA : ID_OB;
  auto code = material ? OperationCode::MATERIAL_UPDATE : OperationCode::OTHER;
  const char *name = material ? "Material -> Owner Shading" : "Parent";
  Item source(1, type, code), probe(1, type, code), target(2), shared(3), user(4);
  source.insert(c.now, Kind::Opaque);
  target.insert(c.now, Kind::Opaque);
  shared.insert(c.now, Kind::Opaque);
  user.insert(c.now, Kind::Object);
  c.now.records[&target.id];
  c.now.records[&shared.id];
  c.now.probe->id_hash[&source.id] = &probe.node;
  auto *fixed = c.link(source, source, "fixed");
  c.now.records[&source.id];
  c.link(probe, source, "fixed");
  c.link(probe, target, name);
  c.link(probe, target, "sync");
  c.link(probe, shared, name);
  c.link(source, target, name);
  auto *sync = c.link(source, target, "sync");
  c.link(source, shared, name);
  if (material) {
    c.link(source, shared, name);
    c.now.visits.append({&source.id, &shared.id, &user.id, 1});
  }
  std::deque<Item> added;
  for (int i = 0; i < 108; ++i) {
    auto &item = added.emplace_back(5 + i);
    item.insert(c.now, Kind::Object, true);
    c.now.visits.append({&source.id, &item.id, &item.id, 2});
  }
  assert(!plan_owners(c.old, c.now, c.plan));
  assert(plan_outputs(c.graph, c.now, c.plan, probe.op, source.op));
  for (auto &item : added)
    c.link(source, item, name);
  publish_owners(c.plan);
  assert(source.op.outlinks.first() == fixed);
  if (material)
    assert(source.op.outlinks[1]->to == &shared.op);
  assert(source.op.outlinks[1 + material]->to == &target.op);
  for (int i = 0; i < 108; ++i)
    assert(source.op.outlinks[2 + material + i]->to == &added[i].op);
  assert(source.op.outlinks[110 + material] == sync);
  assert(source.op.outlinks.last()->to == &shared.op);
  Plan extra;
  c.link(source, target, name);
  assert(STREQ(plan_owners(c.old, c.now, extra), "owner_count"));
}

/* The early object shares a material with a later object. Losing just
 * that first owner moves a surviving group user from index 3 to 12.
 * Residual trees emit into the probe, direct trees leave visit offsets. */
void groups(bool returning, bool mixed)
{
  Case c;
  auto &s = c.now;
  Depsgraph &probe = *s.probe;
  DepsgraphBuilderCache cache;
  Relations relations(probe, cache, s);
  constexpr auto output = OperationCode::NTREE_OUTPUT;
  Item group(1, ID_NT, output), fresh(1, ID_NT, output);
  group.insert(s, Kind::Opaque);
  fresh.node.id_orig = &group.id;
  probe.id_hash[&group.id] = &fresh.node;
  probe.id_nodes.append(&fresh.node);
  std::deque<Item> trees, materials, meshes, probes;
  std::deque<Object> objects;
  const char *name = "Group Node";
  for (int i = 0; i < 15; ++i) {
    auto &tree = trees.emplace_back(10 + i, ID_NT, output);
    auto &ma = materials.emplace_back(30 + i, ID_MA, OperationCode::MATERIAL_UPDATE);
    if (mixed && (i == 4 || i == 12)) {
      ma.insert(s, Kind::Material).shape.data = &tree.id;
      Shape &shape = tree.insert(s, Kind::Shader).shape;
      shape.first = s.slots.size();
      shape.count = 1;
      s.slots.append(&group.id);
    }
    else {
      ma.insert(s, Kind::Opaque);
      tree.insert(s, Kind::Opaque);
      auto &material_probe = probes.emplace_back(30 + i, ID_MA, OperationCode::MATERIAL_UPDATE);
      probe.id_hash[&ma.id] = &material_probe.node;
    }
  }
  Vector<int> built;
  probe.on_build = [&](ID *id) {
    if (id == &group.id)
      return;
    for (int i = 0; i < 15; ++i)
      if (id == &materials[i].id) {
        built.append(i);
        c.link(fresh, trees[i], name);
        return;
      }
    assert(false);
  };
  auto order = [](bool early) {
    Vector<int> indices;
    for (int i = 0; i < 15; ++i) {
      if (early && i == 3)
        indices.append(12);
      if (!early || i != 12)
        indices.append(i);
    }
    return indices;
  };
  for (int i : order(!returning))
    c.link(group, trees[i], name);
  auto owner = [&](int index, bool arriving) {
    Object &ob = objects.emplace_back();
    auto &mesh = meshes.emplace_back(50 + int(meshes.size()), ID_ME);
    ob.data = &mesh.id;
    s.index.add(&ob.id, s.rows.size());
    s.rows.append({&ob.id, {100 + uint32_t(objects.size()), Kind::Object},
                   arriving ? nullptr : &mesh.node});
    Shape &shape = mesh.insert(s, Kind::Mesh, arriving).shape;
    shape.first = s.slots.size();
    shape.count = 1;
    s.slots.append(&materials[index].id);
    if (!arriving)
      c.link(materials[index], mesh, "Material -> Owner Shading");
    relations.build_object(&ob);
  };
  for (int i = 0; i < 15; ++i) {
    if (returning && i == 3)
      owner(12, true);
    owner(i, false);
  }
  Vector<int> residual;
  for (int i : order(returning))
    if (!mixed || (i != 4 && i != 12))
      residual.append(i);
  assert(built == residual);
  assert(!plan_owners(c.old, s, c.plan));
  if (returning)
    c.link(materials[12], meshes[3], "Material -> Owner Shading");
  publish_owners(c.plan);
  assert(group.op.outlinks.size() == 15);
  int position = 0;
  for (int i : order(returning)) {
    Relation *edge = group.op.outlinks[position++];
    assert(edge->to == &trees[i].op && edge == trees[i].op.inlinks.first());
  }
  Plan flags, missing, unknown;
  Item extra(90, ID_NT, output);
  c.link(group, extra, name);
  assert(STREQ(plan_owners(c.old, s, unknown), "group_target"));
  group.op.outlinks.pop_last();
  group.op.outlinks.first()->flag = 1;
  assert(STREQ(plan_owners(c.old, s, flags), "owner_flags"));
  group.op.outlinks.first()->flag = 0;
  group.op.outlinks.pop_last();
  assert(STREQ(plan_owners(c.old, s, missing), "owner_count"));
}

void nested_group()
{
  Case c;
  auto &s = c.now;
  DepsgraphBuilderCache cache;
  Relations relations(*s.probe, cache, s);
  Item group(1, ID_NT, OperationCode::NTREE_OUTPUT), inner(2, ID_NT, OperationCode::NTREE_OUTPUT);
  Item outer(3, ID_NT, OperationCode::NTREE_OUTPUT), ma(4, ID_MA), mesh(5, ID_ME);
  group.insert(s, Kind::Shader);
  inner.insert(s, Kind::Shader).shape.count = 2;
  Shape &shape = outer.insert(s, Kind::Shader).shape;
  shape.first = 2;
  shape.count = 2;
  ma.insert(s, Kind::Material).shape.data = &outer.id;
  Shape &data = mesh.insert(s, Kind::Mesh).shape;
  data.first = 4;
  data.count = 2;
  s.slots = {&group.id, &group.id, &inner.id, &group.id, &ma.id, &ma.id};
  Object user;
  user.data = &mesh.id;
  s.index.add(&user.id, s.rows.size());
  s.rows.append({&user.id, {6, Kind::Object}, &mesh.node});
  relations.build_object(&user);
  assert(relations.ordered_groups());
  for (int i = 0; i < 2; ++i)
    c.link(ma, mesh, "Material -> Owner Shading");
  c.link(group, outer, "Group Node");
  c.link(group, inner, "Group Node");
  c.link(group, inner, "Group Node");
  c.link(inner, outer, "Group Node");
  assert(!plan_owners(c.old, s, c.plan));
  publish_owners(c.plan);
  assert(group.op.outlinks.size() == 3);
  assert(group.op.outlinks.first()->to == &inner.op && group.op.outlinks[1]->to == &inner.op);
  assert(group.op.outlinks.first() != group.op.outlinks[1]);
  assert(group.op.outlinks.last()->to == &outer.op);
  c.link(group, ma, "Material's NTree");
  Plan ambiguous;
  assert(STREQ(plan_owners(c.old, s, ambiguous), "group_order"));
}

void unplaced_group()
{
  Case c;
  DepsgraphBuilderCache cache;
  Relations relations(*c.now.probe, cache, c.now);
  bNodeTree group, user;
  bNode node{&group.id};
  user.nodes.append(&node);
  c.now.rows.append({&user.id, {1, Kind::Opaque}});
  assert(!relations.ordered_groups());
  Item light(2, ID_LA);
  light.insert(c.now, Kind::Opaque);
  c.now.probe->id_hash[&light.id] = &light.node;
  c.now.probe->on_build = [&](ID *id) {
    assert(id == &light.id);
    relations.build_nodetree(&user);
  };
  IDProperty prop{{&light.id}};
  c.now.flat_properties.add(&prop);
  relations.build_idproperties(&prop);
  assert(relations.ordered_groups());
}

void link_data(bool reverse)
{
  Case c;
  Item user(1), donor(2, ID_ME), leaf(3, ID_ME), other(4);
  auto state = [&](Snapshot &s, bool linked) {
    user.insert(s, Kind::Object).shape.data = linked ? &donor.id : &leaf.id;
    other.insert(s, Kind::Object).shape.data = &donor.id;
    donor.insert(s, Kind::Mesh).shape.mesh_user = true;
    if (!linked)
      leaf.insert(s, Kind::Mesh, &s == &c.now).shape.mesh_user = true;
  };
  state(c.old, reverse);
  state(c.now, !reverse);
  assert(!difference(c.old, c.now, c.plan));
  assert(c.plan.removed.size() == 2 - int(reverse));
  assert(c.plan.added.size() == 1 + int(reverse));
  assert(c.now.find(&donor.id)->node == &donor.node);
  assert(!c.now.find(&user.id)->node);
  assert(c.now.find(&other.id)->node == &other.node);
  // A different builder kind is not a plain object-data replacement.
  c.now.find(&donor.id)->shape.kind = Kind::Opaque;
  Plan bad;
  assert(STREQ(difference(c.old, c.now, bad), "identity"));
}

/* One live and one omitted call to the same mesh. A residual unit crosses
 * the producer boundary on the other side of that pair in either direction. */
void units(bool remove)
{
  Case c;
  Item source(1, ID_MA, OperationCode::MATERIAL_UPDATE);
  Item fresh(1, ID_MA, OperationCode::MATERIAL_UPDATE);
  Item shared(2, ID_ME), flat(3);
  source.insert(c.now, Kind::Opaque);
  shared.insert(c.now, Kind::Opaque);
  flat.insert(c.now, Kind::Object);
  c.now.probe->id_hash[&source.id] = &fresh.node;
  c.now.records[&shared.id];
  const char *name = "Material -> Owner Shading";
  c.link(source, shared, name);
  c.link(source, shared, name);
  c.link(fresh, shared, name);
  c.now.visits.append({&source.id, &shared.id, &flat.id, 1});
  std::deque<Item> users;
  for (uint32_t uid = 4; uid < 112; ++uid) {
    Item &owner = users.emplace_back(uid);
    if (remove) {
      c.link(source, owner, name);
      c.plan.departing.add(uid);
    }
    else {
      owner.insert(c.now, Kind::Opaque, true);
      c.plan.arriving.add(uid);
      c.link(fresh, owner, name);
    }
  }
  // One more flat user leaves its shared mesh in the graph.
  c.plan.extra_edges.append(c.link(source, shared, name));
  assert(!plan_owners(c.old, c.now, c.plan));
  assert(plan_outputs(c.graph, c.now, c.plan, fresh.op, source.op));
  assert(c.plan.fanouts.first().order.size() == (remove ? 1 : 109));
  c.plan.extra_edges.clear();
  assert(!plan_outputs(c.graph, c.now, c.plan, fresh.op, source.op));
}
}  // namespace blender::deg::patch
int main()
{
  using namespace blender::deg::patch;
  bases(1003, 1, 2);
  bases(1004, 1, 0);
  bases(1003, 1, 5);
  bases(1003, 300, 0);
  collections();
  unplaced_group();
  nested_group();
  for (bool mixed : {false, true}) {
    groups(false, mixed);
    groups(true, mixed);
  }
  units(false);
  units(true);
  owners(false);
  owners(true);
  link_data(false);
  link_data(true);
}
