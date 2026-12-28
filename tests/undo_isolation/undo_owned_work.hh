/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

static void owned_checks(int h, auto block)
{
  using namespace blender;
  using namespace undo_tabs;
  auto &dna = *const_cast<SDNA *>(DNA_sdna_current_get());
  static SDNA::Struct scene_layout{}, prop_layout{};
  dna.structs.resize(sizeof(Scene) + 1);
  auto install = [&](SDNA::Struct &layout, const char *name, int size) {
    layout.type_index = int(dna.types_size.size());
    dna.structs[size] = &layout;
    dna.types_size.push_back(size);
    dna.types.resize(layout.type_index + 1);
    dna.types[layout.type_index] = name;
  };
  install(scene_layout, "Scene", sizeof(Scene));
  install(prop_layout, "IDProperty", sizeof(IDProperty));
  Scene scene{};
  Object camera{ID(9)}, other{ID(11)};
  struct Data {
    IDProperty root{}, group{}, label{}, link{}, array{}, child{};
    IDProperty *items[1]{};
    char text[128] = "payload";
    int ui = 10, view = 6;
  } old{}, live{};
  memcpy(&live, &old, sizeof(old));
  auto encode = [&](Data &d, Object *target, int capacity) {
    scene.id.properties = &d.root;
    scene.r.views = {&d.view, &d.view};
    d.root.type = d.group.type = d.child.type = IDP_GROUP;
    d.root.data.group = {&d.group, &d.group};
    d.group.data.group = {&d.label, &d.array};
    d.label.type = IDP_STRING;
    d.label.len = 128;
    d.label.totallen = capacity;
    d.label.data.pointer = d.text;
    d.label.ui_data = reinterpret_cast<IDPropertyUIData *>(&d.ui);
    d.label.next = &d.link;
    d.link.type = IDP_ID;
    d.link.data.pointer = target;
    d.link.next = &d.array;
    d.array.type = IDP_ARRAY;
    d.array.subtype = IDP_GROUP;
    d.array.len = d.array.totallen = 1;
    d.array.data.pointer = d.items;
    d.items[0] = &d.child;
    auto bytes = block(ID_SCE, scene);
    const int offset = h == 32 ? 4 : 16, size = sizeof(Scene);
    memcpy(bytes.data() + offset, &size, 4);
    auto append = [&](auto &value, int type = 0) {
      auto data = block(BLO_CODE_DATA, value);
      memcpy(data.data() + offset, &type, 4);
      bytes.insert(bytes.end(), data.begin(), data.end());
    };
    append(d.root, sizeof(IDProperty));
    append(d.group, sizeof(IDProperty));
    append(d.label, sizeof(IDProperty));
    append(d.text);
    append(d.ui);
    append(d.link, sizeof(IDProperty));
    append(d.array, sizeof(IDProperty));
    append(d.items);
    append(d.child, sizeof(IDProperty));
    append(d.view);
    return bytes;
  };
  auto saved = encode(old, &camera, 512);
  bindings.put(scene.id.session_uid, uint64_t(&live.root), uint64_t(&old.root));
  auto equal = [&](Object *target) {
    auto fresh = encode(live, target, 128);
    auto original = fresh;
    Chunk a{nullptr, scene.id.session_uid, fresh.data(), fresh.size()};
    Chunk b{nullptr, scene.id.session_uid, saved.data(), saved.size()};
    UndoTabReuse::Projection out;
    const bool mapped = project_owned(scene.id, {&a, &b}, sizeof(Scene), 2, out);
    assert(fresh == original);
    return mapped && out.saved == out.live;
  };
  assert(equal(&camera));
  assert(!equal(&other));
  live.text[3]++;
  assert(!equal(&camera));
  live.text[3]--;
  live.ui++;
  assert(!equal(&camera));
  live.ui--;
  live.view++;
  assert(!equal(&camera));
  live.view--;
  live.child.flag++;
  assert(!equal(&camera));
  bindings = {};

  DataPairs ids;
  Vector<UndoWalkIDs::Recalc> tags;
  MoveComparison comparison(ids, tags, scene.id);
  auto empty = [&](auto &left, auto &right) {
    comparison.x.resize(sizeof(left));
    comparison.y.resize(sizeof(right));
    memcpy(comparison.x.data(), &left, sizeof(left));
    memcpy(comparison.y.data(), &right, sizeof(right));
    return comparison.owned_fields(sizeof(left), 0) && comparison.x == comparison.y;
  };
  NodesModifierData a{}, b{};
  memcpy(&b, &a, sizeof(a));
  a.bakes = &live;
  assert(empty(a, b));
  a.bakes_num = b.bakes_num = 1;
  assert(!empty(a, b));
  bNodeTree x{}, y{};
  memcpy(&y, &x, sizeof(x));
  x.nested_node_refs = &live;
  assert(empty(x, y));
  x.nested_node_refs_num = y.nested_node_refs_num = 1;
  assert(!empty(x, y));

  /* A packed tree in the walking tab must prove the complete interface,
   * even if every private key moved and the raw arrays have the same size. */
  static SDNA::Struct tree_layout{};
  install(tree_layout, "bNodeTree", sizeof(bNodeTree));
  Library archive{};
  archive.flag = LIBRARY_FLAG_IS_ARCHIVE;
  bNodeTree tree{};
  tree.id = ID(87, 0, true, ID_NT);
  tree.id.lib = &archive;
  tree.id.flag = ID_FLAG_LINKED_AND_PACKED;
  struct Interface {
    void *items[2]{};
    uint64_t first = 1, last = 2;
  } before{}, after{};
  auto packed = [&](Interface &d, bool swap) {
    d.items[swap] = &d.first;
    d.items[!swap] = &d.last;
    tree.tree_interface.root_panel = {d.items, 2};
    auto bytes = block(ID_NT, tree);
    const int size = sizeof(tree);
    memcpy(bytes.data() + (h == 32 ? 4 : 16), &size, 4);
    for (const auto &data : {block(BLO_CODE_DATA, d.items), block(BLO_CODE_DATA, d.first),
                             block(BLO_CODE_DATA, d.last)}) {
      bytes.insert(bytes.end(), data.begin(), data.end());
    }
    return bytes;
  };
  auto record = packed(before, false);
  auto same = [&](bool swap) {
    auto fresh = packed(after, swap);
    Chunk a{nullptr, 87, fresh.data(), fresh.size()}, b{nullptr, 87, record.data(), record.size()};
    return same_library_body(tree.id, {&a, &b}, sizeof(tree)) &&
           same_library_body(tree.id, {&b, &a}, sizeof(tree));
  };
  assert(same(false) && !same(true));
  after.first++;
  assert(!same(false));
}
