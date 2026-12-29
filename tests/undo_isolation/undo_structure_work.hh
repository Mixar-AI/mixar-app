/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

static void structure_checks()
{
  using namespace undo_tabs;
  Main main;
  Object child{ID(7)}, parent{ID(8)};
  main.ids = {&child.id, &parent.id};
  UndoOwnerMap owners{69};
  g_partial.reuse.live_map = &owners;
  auto a = encode_id(child);
  child.parent = &parent;
  child.parentinv[1][1] = 42;
  auto b = encode_id(child);
  child.parent = nullptr;
  child.parentinv[1][1] = 0;
  auto p = encode_id(parent);
  Chunk before{nullptr, 7, a.data(), a.size()}, after{nullptr, 7, b.data(), b.size()};
  Chunk link{nullptr, 8, p.data(), p.size()};
  MemFile file{{&link}};
  auto try_parent = [&](bool cycle, bool rebound) {
    StructurePlan plan;
    PropertyPlan props;
    std::vector<char> scratch;
    auto copy = after;
    parent.parent = cycle ? &child : nullptr;
    assert(plan.prepare(main, child, {&before, &after}, 32, props, copy, scratch) == !cycle);
    if (cycle)
      return;
    Translation move;
    assert(prove_translation(before, copy, child, move));
    link.id_session_uid = rebound ? 99 : 8;
    assert(bool(props.validate(main, file)) == rebound);
    assert(!child.parent && child.parentinv[1][1] == 0);
    if (!rebound)
      plan.publish();
  };
  try_parent(true, false);
  try_parent(false, true);
  try_parent(false, false);
  assert(child.parent == &parent && child.parentinv[1][1] == 42);

  /* Empty <-> Solidify. The serialized list stores first and last.
   * The fixture uses a half-open range to iterate the live list. */
  SolidifyModifierData solid;
  a = encode_id(child);
  child.modifiers = {&solid.modifier, &solid.modifier};
  b = encode_id(child);
  child.modifiers = {};
  auto data = typed(solid);
  b.insert(b.end(), data.begin(), data.end());
  before = {nullptr, 7, a.data(), a.size()};
  Chunk last{nullptr, 7, b.data() + b.size() - 3, 3};
  after = {&last, 7, b.data(), b.size() - 3};
  auto stack = [&](bool add, bool reject) {
    StructurePlan plan;
    auto &src = add ? before : after;
    auto &dst = add ? after : before;
    assert(plan.prepare_stack(child, {&src, &dst}, 32, src.buf + 32, dst.buf + 32) != reject);
    assert(!child.modifiers.first() == add);
    if (!reject)
      plan.publish();
  };
  b[32 + sizeof(Object) + 4] ^= 1;
  stack(true, true);
  b[32 + sizeof(Object) + 4] ^= 1;
  stack(true, false);
  assert(child.modifiers.first() && child.modifiers.first() != &solid.modifier);
  stack(false, false);
  assert(!child.modifiers.first());
  bindings = {};
  g_partial.reuse = {};
  releases = 0;
}

static void assignment_checks()
{
  using namespace undo_tabs;
  Material paint, second;
  second.id.session_uid++;
  second.id.us = 1;
  Mesh mesh;
  Object ob{ID(7)};
  ob.data = &mesh.id;
  Main main;
  main.ids = {&ob.id, &mesh.id, &paint.id, &second.id};
  UndoOwnerMap owners{69};
  g_partial.reuse.live_map = &owners;
  mesh.totcol = ob.totcol = 1;
  mesh.mat = MEM_new_array_zeroed<Material *>(1, "");
  mesh.mat[0] = &paint;
  ob.mat = MEM_new_array_zeroed<Material *>(1, "");
  ob.matbits = MEM_new_array_zeroed<char>(1, "");
  auto capture = [](const auto &owner) {
    auto bytes = encode_id(owner);
    auto array = [&](const void *arr, int64_t len) {
      uint64_t key = uint64_t(arr), nr = 1;
      const auto at = bytes.size();
      bytes.resize(at + 32 + len);
      memcpy(bytes.data() + at + 8, &key, 8);
      memcpy(bytes.data() + at + 16, &len, 8);
      memcpy(bytes.data() + at + 24, &nr, 8);
      memcpy(bytes.data() + at + 32, arr, len);
    };
    array(owner.mat, owner.totcol * 8);
    if constexpr (requires { owner.matbits; })
      array(owner.matbits, owner.totcol);
    return bytes;
  };
  auto ma = capture(mesh), oa = capture(ob);
  Material *mat[] = {&paint, &second}, *empty[2]{};
  char bits[2]{};
  auto saved = mesh;
  auto other = ob;
  mesh.mat = mat;
  ob.mat = empty;
  ob.matbits = bits;
  ob.totcol = mesh.totcol = 2;
  auto mb = capture(mesh), obb = capture(ob);
  mesh = saved;
  ob = other;
  auto apply = [&](bool grow, bool reject) {
    SlotPatch slots;
    auto strip = [&](ID &id, auto &before, auto &after, size_t size) {
      Chunk a{nullptr, id.session_uid, before.data(), before.size()};
      Chunk b{nullptr, id.session_uid, after.data(), after.size()};
      const auto ca = run_chunks(&a), cb = run_chunks(&b);
      IdStream sa(ca), sb(cb);
      PropertySlice x(sa, 32), y(sb, 32);
      StrippedRun left, right;
      assert(x.locate(a.buf + 32, size) && y.locate(b.buf + 32, size));
      if (!slots.strip(id, a.buf + 32, b.buf + 32, x, y, left, right))
        return false;
      assert(left.head == right.head && left.parts.size() == 1 && right.parts.size() == 1);
      return true;
    };
    assert(strip(ob.id, grow ? oa : obb, grow ? obb : oa, sizeof(ob)) != reject);
    if (reject)
      return;
    assert(strip(mesh.id, grow ? ma : mb, grow ? mb : ma, sizeof(mesh)));
    PropertyPlan props;
    assert(slots.validate(main, props));
    slots.publish();
    assert(mesh.totcol == ob.totcol && ob.totcol == (grow ? 2 : 1));
    assert(mesh.mat[0] == &paint && (!grow || mesh.mat[1] == &second));
    assert(second.id.us == (grow ? 2 : 1));
  };
  obb.back() = 1;
  apply(true, true);
  obb.back() = 0;
  apply(true, false);
  apply(false, false);
  MEM_delete(mesh.mat);
  MEM_delete(ob.mat);
  MEM_delete(ob.matbits);
  bindings = {};
  g_partial.reuse = {};
  releases = 0;
}

/* Exercise the publisher too. A material permutation has no changed
 * membership and no user delta, but must refresh the ordered baseline. */
static void ordered_links_checks()
{
  using namespace undo_tabs;
  Main main;
  graph.main = &main;
  Scene scene;
  Collection root;
  ViewLayer layer;
  ToolSettings tools{};
  scene.master_collection = &root;
  scene.toolsettings = &tools;
  scene.view_layers = {&layer, &layer + 1};
  main.scenes = {&scene, &scene + 1};
  Mesh mesh;
  Material x, y;
  y.id.session_uid++;
  Material *array[] = {&x, &y};
  mesh.mat = array;
  mesh.totcol = 2;
  main.ids = {&scene.id, &mesh.id, &x.id, &y.id};
  auto a = encode_id(scene), view = encode(layer);
  view[4] = 6;
  a.insert(a.end(), view.begin(), view.end());
  auto b = encode_id(mesh);
  auto raw = encode(array);
  b.insert(b.end(), raw.begin(), raw.end());
  auto c = b;
  std::swap_ranges(c.end() - 16, c.end() - 8, c.end() - 8);
  Chunk src{nullptr, 55, b.data(), b.size()}, dst{nullptr, 55, c.data(), c.size()};
  Chunk sc{&src, 69, a.data(), a.size()}, other{&dst, 69, a.data(), a.size()};
  MemFile from{{&sc}}, to{{&other}};
  UndoOwnerMap owners{69};
  UndoStack stack{{{&from, &owners}, {&to, &owners}, {&to, &owners}}};
  for (int i : {1, 0}) {
    stack.mixar_reuse_source = &stack.steps[1 - i];
    auto *step = &stack.steps[i];
    g_partial.reuse = {};
    g_partial.reuse.prepare(stack, step, &owners, 69, [](const UndoStep *s) { return s->file; });
    g_partial.reuse.compare_live(*g_partial.reuse.dictionary, 69);
    for (ID *id : main.ids) {
      g_partial.reuse.walk.entries.push_back({id->session_uid, id});
    }
    assert(BKE_undo_tabs_try_translation(&main, step, i == 0));
    assert(step->mixar_last_translation && !step->mixar_declined);
    assert(array[0] == (i ? &y : &x));
  }
  assert(owner_updates == 2 && relation_updates == 0);
  /* A name edit alone can use the main name index. A fake user or
   * unrelated change in the same run still disqualifies the shortcut. */
  c = b;
  dst.buf = c.data();
  strcpy(mesh.id.name, "MEold");
  strcpy(b.data() + 32 + offsetof(ID, name), "MEold");
  strcpy(c.data() + 32 + offsetof(ID, name), "MEnew");
  for (int i : {1, 0}) {
    stack.mixar_reuse_source = &stack.steps[1 - i];
    auto *step = &stack.steps[i];
    auto run = [&]() {
      g_partial.reuse = {};
      g_partial.reuse.prepare(stack, step, &owners, 69, [](const UndoStep *s) { return s->file; });
      g_partial.reuse.compare_live(*g_partial.reuse.dictionary, 69);
      for (ID *id : main.ids) {
        g_partial.reuse.walk.entries.push_back({id->session_uid, id});
      }
      return BKE_undo_tabs_try_translation(&main, step, i == 0);
    };
    c[32 + offsetof(ID, flag)] ^= 1;
    assert(!run());
    c[32 + offsetof(ID, flag)] ^= 1;
    assert(run());
    assert(!strcmp(mesh.id.name, i ? "MEnew" : "MEold"));
  }
  g_partial.reuse = {};
  graph.main = nullptr;
  tags = 0;
}

static void stable_row_checks()
{
  undo_tabs::TransformPlan plan;
  Object owner{};
  assert(plan.stable_rows());
  {
    /* Tag-only objects do not consume base entries. A large selection
     * can still supply a complete set on a single synchronized layer. */
    Main main;
    Scene scene;
    ViewLayer layer;
    Bases bases;
    Object objects[32]{};
    scene.view_layers = {&layer, &layer + 1};
    layer.list = &bases;
    undo_tabs::TransformPlan move;
    move.scene = &scene;
    for (auto &ob : objects) {
      bases.push_back({&ob});
      undo_tabs::Translation entry;
      entry.object = &ob;
      move.moves.append(entry);
    }
    assert(!move.tag_selection(main, ID_RECALC_SELECT));
    assert(move.tag_selection(main, ID_RECALC_SELECT, &layer));
    move.selection.active.append({&layer, &bases[1]});
    assert(move.tag_selection(main, move.scene_flags()));
    move.selection.active.clear();
    for (Base &base : bases) {
      move.selection.toggle.append(&base);
    }
    move.moves[0].transform = true;
    assert(move.tag_selection(main, move.scene_flags()));
    Base foreign{&objects[0]};
    move.selection.toggle.append(&foreign);
    assert(!move.tag_selection(main, move.scene_flags()));
    tags = 0;
  }
  for (bool array : {true, false}) {
    IDProperty root, child;
    int values[] = {5, 6};
    root.type = IDP_GROUP;
    root.len = 1;
    root.data.group = {&child, &child + 1};
    owner.id.properties = &root;
    if (array) {
      child.type = IDP_ARRAY;
      child.subtype = IDP_INT;
      child.len = 2;
      child.data.pointer = values;
    }
    else {
      child.type = IDP_DOUBLE;
    }
    int &number = array ? values[1] : child.data.val2;
    auto run = [&](int n) {
      number = n;
      auto bytes = typed(root);
      auto data = typed(child);
      bytes.insert(bytes.end(), data.begin(), data.end());
      if (array) {
        data = encode(values);
        bytes.insert(bytes.end(), data.begin(), data.end());
      }
      return bytes;
    };
    auto saved = run(10), live = run(20);
    Chunk a{nullptr, 1, live.data(), live.size()}, b{nullptr, 1, saved.data(), saved.size()};
    auto ac = undo_tabs::run_chunks(&a), bc = undo_tabs::run_chunks(&b);
    IdStream sa(ac), sb(bc);
    undo_tabs::PropertySlice x(sa, 32), y(sb, 32);
    x.custom = y.custom = &root;
    assert(x.locate_roots(0) && y.locate_roots(0));
    undo_tabs::TransformPlan edit;
    assert(!edit.properties.stage(owner.id, x, y) && edit.stable_rows() && number == 20);
    undo_tabs::PropertyPatch bad(&owner.id);
    saved[32 + offsetof(IDProperty, flag)] ^= 1;
    assert(!bad.numeric_only(x, y));
    saved[32 + offsetof(IDProperty, flag)] ^= 1;
    edit.properties.patches.front()->publish(true);
    assert(owner.id.properties == &root && number == 10 && !bad.numeric_only(x, y));
    owner.id.properties = nullptr;
  }
  plan.rename = &owner.id;
  assert(!plan.stable_rows());
  plan.rename = nullptr;
  plan.structure.stack_owner = &owner;
  assert(!plan.stable_rows());
  plan.structure.stack_owner = nullptr;
  plan.slots.size = 1;
  assert(!plan.stable_rows());
  plan.slots.size = 0;
  plan.values.reordered = true;
  assert(!plan.stable_rows());
  plan.values.reordered = false;
  plan.visibility.add(&owner);
  assert(!plan.stable_rows());
}
