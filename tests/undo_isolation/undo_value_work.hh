/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* Run the production block proof with fragmented inputs. Only the native
 * allocator and the RNA notification callbacks are stubbed. */
template<typename T> static std::vector<char> typed(const T &value)
{
  auto data = encode(value);
  int sdna = dna::sdna_struct_id_get<T>();
  memcpy(data.data() + 4, &sdna, 4);
  return data;
}

static void value_checks()
{
  using namespace undo_tabs;
  Main main;
  auto stage = [&](ValuePlan &plan, ID &id, const auto &a, const auto &b) {
    const size_t n = b.size() - 1;
    Chunk last{nullptr, id.session_uid, b.data() + n, 1};
    Chunk src{nullptr, id.session_uid, a.data(), a.size()},
        dst{&last, id.session_uid, b.data(), n};
    return plan.stage(id, {&src, &dst}, 32);
  };
  auto append = [](auto &v, const auto &data) { v.insert(v.end(), data.begin(), data.end()); };
  auto simple = [&](auto &owner, float &value) {
    auto src = typed(owner);
    value = 3;
    auto dst = typed(owner);
    value = 0;
    /* Out of memory: decline the edit and leave the live value to the full reader. */
    refuse_read = true;
    ValuePlan no_memory;
    assert(!stage(no_memory, owner.id, src, dst) && no_memory.writes.empty() && value == 0);
    refuse_read = false;
    ValuePlan plan;
    assert(stage(plan, owner.id, src, dst) && value == 0 && plan.writes.size() == 1);
    plan.publish(main);
    assert(value == 3);
    ValuePlan stale;
    assert(!stage(stale, owner.id, src, dst));
    ValuePlan undo;
    assert(stage(undo, owner.id, dst, src));
    undo.publish(main);
    assert(value == 0);
  };
  {
    Object ob{ID(128)};
    ClothModifierData cloth;
    PointCache cache;
    cloth.ptcaches = {&cache, &cache + 1};
    ob.modifiers = {&cloth.modifier, &cloth.modifier + 1};
    auto run = [&](int flags) {
      cache.flag = flags;
      auto bytes = encode_id(ob);
      append(bytes, typed(cache));
      return bytes;
    };
    auto clean = run(0);
    for (int flags : {PTCACHE_OUTDATED, PTCACHE_FRAMES_SKIPPED}) {
      auto dirty = run(flags);
      ValuePlan plan;
      assert(stage(plan, ob.id, dirty, clean) && cache.flag == flags);
      plan.publish(main);
      assert(!cache.flag);
      ValuePlan reverse;
      assert(stage(reverse, ob.id, clean, dirty));
      reverse.publish(main);
      assert(cache.flag == flags);
      cache.last_exact = 4;
      ValuePlan frames;
      assert(!stage(frames, ob.id, dirty, clean));
      cache.last_exact = 0;
    }
    for (int flags : {1, 8, 64, 512, 1024, 2048, 4096, 8192, 32768}) {
      auto dirty = run(flags);
      ValuePlan stored;
      assert(!stage(stored, ob.id, dirty, clean));
    }
  }
  {
    Object ob{ID(129)};
    DriverVar var{};
    ChannelDriver driver{{&var, &var + 1}};
    FCurve curve{"location", &driver};
    AnimData adt{{&curve, &curve + 1}};
    ob.adt = &adt;
    auto run = [&]() {
      auto bytes = encode_id(ob);
      append(bytes, typed(driver));
      append(bytes, typed(var));
      return bytes;
    };
    auto clean = run();
    driver.curval = var.curval = 3;
    auto live = run();
    ValuePlan plan;
    assert(stage(plan, ob.id, live, clean) && plan.writes.size() == 2);
    assert(driver.curval == 3 && var.curval == 3);
    plan.publish(main);
    assert(!driver.curval && !var.curval && curve.driver == &driver);
    driver.flag = 1;
    ValuePlan bad;
    assert(!stage(bad, ob.id, run(), live));
    driver.flag = 0;
    ob.adt = nullptr;
    assert(!stage(bad, ob.id, clean, live));
  }
  Camera camera;
  Material mat;
  Light light;
  World world;
  simple(camera, camera.lens);
  simple(mat, mat.roughness);
  simple(light, light.energy);
  {
    PreviewImage preview;
    light.preview = &preview;
    auto before = encode_id(light), after = before;
    append(before, typed(preview));
    preview.changed_timestamp[1] = 5;
    append(after, typed(preview));
    ValuePlan plan;
    assert(stage(plan, light.id, after, before));
    assert(plan.preview_writes == 1 && plan.owners.is_empty());
    auto pixels = before;
    pixels.back() ^= 1;
    ValuePlan changed;
    assert(!stage(changed, light.id, after, pixels));
    assert(preview.changed_timestamp[1] == 5);
    UndoTabReuse reuse;
    reuse.ready = reuse.aligned = true;
    auto reader = [&](const auto &target) {
      Chunk a{nullptr, light.id.session_uid, after.data(), after.size()};
      Chunk b{nullptr, light.id.session_uid, target.data(), target.size()};
      return reader_preview(reuse, light.id, {&a, &b}, sizeof(light), nullptr, nullptr);
    };
    assert(!reader(pixels) && reuse.previews.empty());
    assert(reader(before) && preview.changed_timestamp[1] == 5);
    Set<uint32_t> reread;
    reread.add(light.id.session_uid);
    publish_previews(reuse, reread);
    assert(preview.changed_timestamp[1] == 5 && reuse.previews.empty());
    assert(reader(before));
    publish_previews(reuse, {});
    assert(!preview.changed_timestamp[1]);
    preview.changed_timestamp[1] = 5;
    plan.publish(main);
    assert(!preview.changed_timestamp[1]);
    preview.flag[0] = PRV_RENDERING;
    ValuePlan pending;
    assert(!stage(pending, light.id, before, after));
    light.preview = nullptr;
  }
  simple(world, world.horr);
  auto dim = typed(light);
  light.energy = light.energy_deprecated = 8;
  auto bright = typed(light);
  light.energy = 0;
  light.energy_deprecated = -1;
  ValuePlan lamp;
  assert(stage(lamp, light.id, dim, bright));
  lamp.publish(main);
  assert(light.energy == 8 && light.energy_deprecated == -1);
  Mesh mesh;
  {
    mesh.points.resize(1);
    std::array<float, 3> moved{1, 2, 3};
    ImplicitSharingInfo owner;
    AttributeArray a{mesh.points.data(), &owner, 1}, b;
    memcpy(&b, &a, sizeof(a));
    b.data = moved.data();
    const char *name = mesh.attribute_storage.name().c_str();
    Chunk label{nullptr, 55, name, 9};
    Vector<const Chunk *> chunks;
    chunks.append(&label);
    IdStream stream(chunks);
    WrittenBlock block{0, 0, 0, uint64_t(name), 9, 1};
    Storage pins;
    MemFile file{{nullptr}, &pins};
    ValuePlan positions;
    auto test = [&] {
      return PositionPatch::stage(positions.positions, mesh, stream, block, file,
                                  reinterpret_cast<char *>(&a), reinterpret_cast<char *>(&b));
    };
    assert(!test());
    const uint64_t key = uint64_t(b.data);
    pins.sharing_info_by_address_id.add(key, {moved.data(), &owner});
    pins.size_by_address_id.add(key, 11);
    assert(!test());
    pins.size_by_address_id.add_overwrite(key, sizeof(moved));
    block.old++;
    assert(!test());
    block.old--;
    assert(test() && !mesh.dirty && owner.users == 1);
    positions.publish(main);
    assert(mesh.attribute_storage.array.data == moved.data() && mesh.dirty == 2 && owner.users == 2);
  }
  Material second;
  Material *materials[] = {&mat, &second};
  mesh.mat = materials;
  mesh.totcol = 2;
  auto mesh_data = [&]() {
    auto data = typed(mesh);
    append(data, encode(materials));
    return data;
  };
  auto original = mesh_data();
  std::swap(materials[0], materials[1]);
  auto swapped = mesh_data();
  materials[0] = &mat;
  auto duplicate = mesh_data();
  materials[1] = &second;
  ValuePlan permutation;
  assert(!stage(permutation, mesh.id, original, duplicate));
  assert(stage(permutation, mesh.id, original, swapped));
  permutation.publish(main);
  assert(materials[0] == &second && materials[1] == &mat);

  bNodeSocketValueFloat val{0.5f};
  bNodeSocket sock{SOCK_FLOAT, "Roughness", &val};
  bNode node{"ShaderNodeBsdfPrincipled", {&sock, &sock + 1}};
  bNodeTree tree;
  tree.nodes = {&node, &node + 1};
  test_tree = &tree;
  auto src = typed(mat);
  append(src, typed(tree));
  append(src, typed(val));
  auto dst = typed(mat);
  tree.id.recalc_up_to_undo_push = 7;
  append(dst, typed(tree));
  val.value = 0.75f;
  append(dst, typed(val));
  val.value = 0.5f;
  {
    bNodeSocketValueFloat replacement = val;
    sock.default_value = &replacement;
    ValuePlan unknown, relocated;
    assert(!stage(unknown, mat.id, src, dst));
    bindings.put(mat.id.session_uid, uint64_t(&val), uint64_t(&replacement));
    assert(stage(relocated, mat.id, src, dst));
    bindings = {};
    sock.default_value = &val;
  }
  ValuePlan node_edit;
  assert(stage(node_edit, mat.id, src, dst) && node_edit.trees.size() == 1);
  assert(node_edit.trees[0].target_tags == 7 && socket_tags == 0);
  auto invalid = dst;
  invalid[32 + offsetof(Material, mode)] ^= 1;
  ValuePlan bad;
  assert(!stage(bad, mat.id, src, invalid));
  sock.identifier = "Unknown";
  assert(!stage(bad, mat.id, src, dst));
  sock.identifier = "Roughness";
  assert(BKE_undo_tabs_restore_flags(mat.id) & ID_RECALC_SHADING);
  assert(BKE_undo_tabs_restore_flags(ID(900, 0, false, ID_NT)) & ID_RECALC_NTREE_OUTPUT);
  node_edit.publish(main);
  assert(val.value == 0.75f && socket_tags == 1);
  test_tree = nullptr;

  Object ob{ID(7)};
  BevelModifierData bevel;
  ob.modifiers = {&bevel.modifier, &bevel.modifier + 1};
  bConstraint con{CONSTRAINT_TYPE_LOCLIKE, 0.5f};
  ob.constraints = {&con, &con + 1};
  auto object = [&]() {
    auto data = typed(ob);
    append(data, typed(bevel));
    append(data, typed(con));
    return data;
  };
  src = object();
  bevel.value = 0;
  auto disabled = object();
  bevel.value = 2;
  con.enforce = 0.25f;
  dst = object();
  bevel.value = 1;
  con.enforce = 0.5f;
  ValuePlan rejected, ok;
  assert(!stage(rejected, ob.id, src, disabled));
  assert(stage(ok, ob.id, src, dst));
  assert(ok.writes.size() == 2 && bevel.value == 1);
  /* An unrelated tab has consumed both directional words. */
  assert(ok.owners.contains(&ob.id));
  assert(!ob.id.recalc_up_to_undo_push && !ob.id.recalc_after_undo_push);
  const unsigned required = ID_RECALC_GEOMETRY | ID_RECALC_TRANSFORM;
  assert((BKE_undo_tabs_restore_flags(ob.id) & required) == required);
  ok.publish(main);
  assert(bevel.value == 2 && con.enforce == 0.25f);

  Key key;
  KeyBlock kb;
  key.block = {&kb, &kb + 1};
  src = dst = typed(key);
  append(src, typed(kb));
  kb.curval = 0.25f;
  append(dst, typed(kb));
  kb.curval = 0;
  ValuePlan shape;
  assert(stage(shape, key.id, src, dst));
  shape.publish(main);
  assert(kb.curval == 0.25f);
  key.from = &mesh.id;
  mesh.id.recalc_after_undo_push = 0;
  BKE_undo_tabs_tag_key_owner(&main, key.id);
  assert(mesh.id.recalc_after_undo_push & ID_RECALC_GEOMETRY);

  src = encode_id(ob);
  ob.visibility_flag = OB_HIDE_CAMERA;
  dst = encode_id(ob);
  ob.visibility_flag = 0;
  Chunk one{nullptr, 7, src.data(), src.size()}, two{nullptr, 7, dst.data(), dst.size()};
  Translation ray;
  assert(prove_translation(one, two, ob, ray) && ray.rays);
  dst[32 + offsetof(Object, visibility_flag)] = 1;
  Translation visibility;
  assert(!prove_translation(one, two, ob, visibility));
  dst[32 + offsetof(Object, visibility_flag)] = OB_HIDE_VIEWPORT;
  ob.constinv[0][0] = 42;
  dst[32 + offsetof(Object, constinv)] ^= 1;
  assert(prove_translation(one, two, ob, visibility) && visibility.visibility);
  apply_translation(visibility);
  assert(ob.constinv[0][0] == 42 && ob.visibility_flag == OB_HIDE_VIEWPORT);
}

static void master_checks()
{
  using namespace undo_tabs;
  Scene scene;
  Collection master;
  scene.master_collection = &master;
  int member = 7;
  master.gobject = {&member, &member + 1};
  auto serialize = [&]() {
    auto data = encode_id(scene);
    for (auto &block : {typed(master), typed(member)}) {
      data.insert(data.end(), block.begin(), block.end());
    }
    return data;
  };
  auto src = serialize();
  master.id.recalc_up_to_undo_push = 19;
  auto dst = serialize();
  master.id.recalc_after_undo_push = 3;
  master.flag |= COLLECTION_FLAG_ALL_RUNTIME;
  const size_t split = 32 + sizeof(Scene) + 1;
  Chunk end{nullptr, 69, dst.data() + split, dst.size() - split};
  Chunk a{nullptr, 69, src.data(), src.size()}, b{&end, 69, dst.data(), split};
  auto ac = run_chunks(&a), bc = run_chunks(&b);
  IdStream sa(ac), sb(bc);
  PropertySlice x(sa, 32), y(sb, 32);
  assert(x.locate(a.buf + 32, sizeof(Scene)) && y.locate(b.buf + 32, sizeof(Scene)));
  SelectionPlan selection;

  assert(!prove_selection(scene, {&a, &b}, selection));
  assert(selection.tag_master && selection.master.target_tags == 19);
  src.back() ^= 1;  // Silent edit inside the embedded collection's child link.
  assert(prove_selection(scene, {&a, &b}, selection));
  src.back() ^= 1;
  dst[32 + sizeof(Scene) + 32 + offsetof(Collection, flag)] ^= 1;
  assert(prove_selection(scene, {&a, &b}, selection));
}
