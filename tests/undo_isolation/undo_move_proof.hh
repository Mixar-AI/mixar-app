/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

static void relocation_checks(int h, auto block)
{
  using namespace blender;
  using namespace undo_tabs;
  auto &dna = *const_cast<SDNA *>(DNA_sdna_current_get());
  const int sc = dna::sdna_struct_id_get<Scene>(), ob = dna::sdna_struct_id_get<Object>();
  static SDNA::Struct scene_layout{7, 0, {}}, object_layout{8, 0, {}};
  dna.structs.resize(std::max(sc, ob) + 1);
  dna.structs[sc] = &scene_layout;
  dna.structs[ob] = &object_layout;
  dna.types.resize(9);
  dna.types[7] = "Scene";
  dna.types[8] = "Object";
  dna.types_size.resize(9);
  dna.types_size[7] = sizeof(Scene);
  dna.types_size[8] = sizeof(Object);
  auto encode = [&](int code, const auto &item) {
    auto bytes = block(code, item);
    const int type = sizeof(item);
    memcpy(bytes.data() + (h == 32 ? 4 : 16), &type, 4);
    return bytes;
  };

  Scene scene{};
  scene.id.session_uid = 7;
  Object obj{ID(10)}, camera{ID(11)};
  scene.camera = &camera;
  int edits[2] = {12, 12};
  auto scene_bytes = [&](int &value) {
    scene.ed = &value;
    auto bytes = encode(ID_SCE, scene);
    auto data = block(BLO_CODE_DATA, value);
    bytes.insert(bytes.end(), data.begin(), data.end());
    return bytes;
  };
  auto saved = scene_bytes(edits[0]), live = scene_bytes(edits[1]);
  auto old = encode(ID_OB, obj);
  obj.loc[0] = 2;
  auto fresh = encode(ID_OB, obj);
  Chunk a{nullptr, 10, fresh.data(), fresh.size()}, b{nullptr, 10, old.data(), old.size()};
  Chunk x{&a, 7, live.data(), live.size()}, y{&b, 7, saved.data(), saved.size()};
  MemFile probe{{&x}}, target{{&y}};
  UndoOwnerMap map{7, 7};
  g_partial.step_owners = &map;
  auto check = [&](bool expected, bool object_changed = false) {
    UndoTabReuse reuse;
    reuse.walk.entries = {{7, &scene.id}, {10, &obj.id}};
    reuse.live_map = reuse.source_map = &map;
    reuse.from = &probe;
    reuse.dictionary = reuse.to = &target;
    reuse.aligned = true;
    reuse.compare_live(probe, 7);
    assert(reuse.ready && reuse.changed.size() == 2);
    const auto runs = reuse.changed.lookup(7);
    SelectionPlan plan;
    assert(same_scene_data(scene, runs, h, plan, 2) == expected);
    {
      UndoTabReuse aligned;
      aligned.multi = aligned.aligned = true;
      aligned.walk.entries = reuse.walk.entries;
      aligned.changed.add(7, runs);
      project_owners(aligned);
      assert(aligned.changed.is_empty() == expected);
    }
    assert(same_brush_input(reuse, scene.id, runs, h) == expected);
    reuse.walk.delta = reuse.walk.entries;
    assert(relocated_move(reuse, 7) == (expected && !object_changed));
    assert(reuse.transforms.contains(10) == (expected && !object_changed));
    reuse.walk.delta.clear();
    assert(relocated_move(reuse, 7) == (expected && !object_changed));
  };
  check(true);
  {
    /* A relocated Scene plus a material cannot publish a transform. */
    ID material(12, 0, false, ID_MA);
    auto prior = block(ID_MA, material);
    material.flag = 1;
    auto modified = block(ID_MA, material);
    Chunk before{nullptr, 12, prior.data(), prior.size()};
    Chunk after{nullptr, 12, modified.data(), modified.size()};
    UndoTabReuse reuse;
    reuse.walk.delta = {{7, &scene.id}, {12, &material}};
    reuse.changed.add(7, {&x, &y});
    reuse.changed.add(12, {&after, &before});
    reuse.live_map = reuse.source_map = &map;
    assert(!relocated_move(reuse, 7) && reuse.transforms.is_empty());
  }
  live.back() ^= 1;
  check(false);
  live.back() ^= 1;
  Object *other = &obj;
  memcpy(live.data() + h + offsetof(Scene, camera), &other, 8);
  check(false);
  memcpy(live.data() + h + offsetof(Scene, camera), &scene.camera, 8);
  check(true);
  fresh[h + offsetof(Object, visibility)] ^= 1;
  check(true, true);

  /* Active selection must resolve to a paired live Base. */
  static SDNA::Struct layer_layout{9, 0, {}}, base_layout{10, 0, {}};
  dna.structs[sizeof(ViewLayer)] = &layer_layout;
  dna.structs[sizeof(Base)] = &base_layout;
  dna.types.push_back("ViewLayer");
  dna.types.push_back("Base");
  dna.types_size.push_back(sizeof(ViewLayer));
  dna.types_size.push_back(sizeof(Base));
  Bases bases;
  bases.push_back({&camera});
  bases.push_back({&obj});
  /* The comparison includes padding, so copy the entire serialized representation. */
  Base previous[2];
  memcpy(previous, bases.data(), sizeof(previous));
  ViewLayer layer{};
  layer.list = &bases;
  scene.view_layers = {&layer, &layer + 1};
  auto with_bases = [&](Base *list, Base *active) {
    layer.basact = active;
    auto bytes = encode(ID_SCE, scene);
    auto append = [&](auto &value) {
      auto part = encode(BLO_CODE_DATA, value);
      bytes.insert(bytes.end(), part.begin(), part.end());
    };
    append(layer);
    append(list[0]);
    append(list[1]);
    return bytes;
  };
  auto current = with_bases(bases.data(), &bases[0]);
  {
    /* Only the second Base needs work. Verification must first skip the
     * first Base, then visit it after the changed one for comparison. */
    auto changed = current;
    changed[changed.size() - sizeof(Base) + offsetof(Base, flag)] ^= 1;
    Chunk l{nullptr, 7, current.data(), current.size()}, r{nullptr, 7, changed.data(), changed.size()};
    DataPairs ids;
    RunComparison probe(ids);
    assert(probe.load({&l, &r}, h));
    std::vector<uint64_t> visits;
    assert(probe.compare([&](const WrittenBlock &p, int64_t at) {
      if (p.sdna == dna::sdna_struct_id_get<Base>()) {
        visits.push_back(p.old);
        probe.x[at + offsetof(Base, flag)] = probe.y[at + offsetof(Base, flag)];
      }
      return true;
    }, [] { return true; }));
    const char *policy = std::getenv("MIXAR_UNDO_SPARSE_PLAN");
    const char *verify = std::getenv("MIXAR_UNDO_VERIFY");
    std::vector<uint64_t> expected{uint64_t(&bases[1])};
    if (policy && STREQ(policy, "0")) {
      expected.insert(expected.begin(), uint64_t(&bases[0]));
    }
    else if (verify && STREQ(verify, "1")) {
      expected.push_back(uint64_t(&bases[0]));
    }
    assert(visits == expected);
  }
  {
    /* Identical Base bytes cannot hide an allocation rebinding at the
     * object slot. Force both directions of a colliding address pair. */
    auto append_token = [&](uint64_t token) {
      auto bytes = current;
      auto extra = block(BLO_CODE_DATA, edits[0]);
      memcpy(extra.data() + 8, &token, sizeof(token));
      bytes.insert(bytes.end(), extra.begin(), extra.end());
      return bytes;
    };
    auto clean = append_token(uint64_t(&edits[0]));
    auto conflict = append_token(uint64_t(&camera));
    Chunk left{nullptr, 7, clean.data(), clean.size()};
    Chunk right{nullptr, 7, conflict.data(), conflict.size()};
    SelectionPlan plan;
    assert(same_scene_data(scene, {&left, &left}, h, plan, 2));
    assert(!same_scene_data(scene, {&left, &right}, h, plan, 2));
    assert(!same_scene_data(scene, {&right, &left}, h, plan, 2));
  }
  auto select = [&](Base *active, bool ok) {
    auto bytes = with_bases(previous, active);
    layer.basact = &bases[0];
    Chunk l{nullptr, 7, current.data(), current.size()}, r{nullptr, 7, bytes.data(), bytes.size()};
    DataPairs ids;
    Vector<UndoWalkIDs::Recalc> tags;
    MoveComparison check(ids, tags, scene.id);
    Vector<Base *> toggles;
    check.toggles = &toggles;
    assert(check.matches({&l, &r}, h) == ok);
    if (ok) {
      assert(check.active_base == &bases[1]);
    }
    assert(layer.basact == &bases[0]);
  };
  select(&previous[1], true);
  select(reinterpret_cast<Base *>(&previous[1].next), false);
  previous[1].flag = BASE_HIDDEN;
  auto restricted = with_bases(previous, &previous[0]);
  layer.basact = &bases[0];
  Chunk before_hide{nullptr, 7, current.data(), current.size()};
  Chunk after_hide{nullptr, 7, restricted.data(), restricted.size()};
  SelectionPlan hide;
  assert(same_scene_data(scene, {&before_hide, &after_hide}, h, hide, 2));
  assert(hide.restrictions.size() == 1 && hide.restrictions[0].base == &bases[1]);
  bases[1].flag = BASE_SELECTED;
  assert(!same_scene_data(scene, {&before_hide, &after_hide}, h, hide, 2));
  bases[1].flag = previous[1].flag = 0;
  previous[1].object = &camera;
  select(&previous[1], false);

  /* A large Scene still compares the last byte. */
  constexpr size_t size = 8u << 20;
  auto extra = block(BLO_CODE_DATA, obj);
  const size_t length = h == 32 ? 16 : 4;
  memcpy(extra.data() + length, &size, h == 32 ? 8 : 4);
  extra.resize(h + size);
  auto other_data = extra;
  Chunk left{nullptr, 7, extra.data(), extra.size()};
  Chunk right{nullptr, 7, other_data.data(), other_data.size()};
  x.next = &left;
  y.next = &right;
  SelectionPlan plan;
  assert(!same_scene_data(scene, {&x, &y}, h, plan, 0));
  assert(undo_encode::restored_limit == size);
  {
    undo_encode::CaptureLimit limit(60000);
    assert(undo_encode::restored_limit > size + live.size() + h);
    assert(same_scene_data(scene, {&x, &y}, h, plan, 60000));
  }
  assert(undo_encode::restored_limit == size);
  {
    undo_encode::CaptureLimit large(100000);
    assert(undo_encode::restored_limit == undo_encode::run_limit(100000));
    {
      undo_encode::CaptureLimit capped(SIZE_MAX);
      assert(undo_encode::restored_limit == (40u << 20));
    }
    assert(undo_encode::restored_limit == undo_encode::run_limit(100000));
  }
  assert(undo_encode::restored_limit == size);
  extra.back() ^= 1;
  assert(!same_scene_data(scene, {&x, &y}, h, plan, 60000));
  g_partial = {};
}

static void pointer_slot_checks(int h, auto block)
{
  using namespace blender;
  using namespace undo_tabs;
  auto &dna = *const_cast<SDNA *>(DNA_sdna_current_get());
  const int prop = dna::sdna_struct_id_get<IDProperty>();
  static SDNA::Struct bevel{11, 1, {{3, 0}}}, point{12, 2, {{4, 0}, {5, 1}}}, property{13, 0, {}};
  dna.structs[11] = &bevel;
  dna.structs[12] = &point;
  dna.structs[prop] = &property;
  dna.types.insert(dna.types.end(), {"BevelModifierData", "CurveProfilePoint", "IDProperty"});
  dna.types_size.insert(dna.types_size.end(), {8, 16, sizeof(IDProperty)});
  dna.members.insert(dna.members.end(), {"*custom_profile", "*profile", "*opaque"});
  dna.members_array_num.insert(dna.members_array_num.end(), {1, 1, 1});

  Object owner{ID(77)};
  auto encode = [&](int code, const auto &item, int type) {
    auto bytes = block(code, item);
    memcpy(bytes.data() + (h == 32 ? 4 : 16), &type, 4);
    return bytes;
  };
  auto run = [&]() { return encode(ID_OB, owner, dna::sdna_struct_id_get<Object>()); };
  auto append = [&](auto &bytes, const auto &item, int type) {
    auto part = encode(BLO_CODE_DATA, item, type);
    bytes.insert(bytes.end(), part.begin(), part.end());
  };
  DataPairs ids;
  auto matches = [&](const auto &live, const auto &saved) {
    Chunk a{nullptr, 77, live.data(), live.size()}, b{nullptr, 77, saved.data(), saved.size()};
    Vector<UndoWalkIDs::Recalc> tags;
    MoveComparison check(ids, tags, owner.id);
    return check.matches({&a, &b}, h);
  };
  ID peer{78}, previous{78}, other{79};
  assert(ids.add(uint64_t(&peer), uint64_t(&previous), sizeof(ID)));
  IDProperty link{};
  link.type = IDP_ID;
  owner.id.properties = &link;
  auto linked = [&](ID *target) {
    link.data.pointer = target;
    auto bytes = run();
    append(bytes, link, prop);
    return bytes;
  };
  const auto saved = linked(&previous);
  assert(matches(linked(&peer), saved));
  assert(!matches(linked(&other), saved));
  assert(!matches(linked(&previous), saved));

  /* The profile owns its path. Only the point's back-pointer is derived. */
  struct Profile {
    void *table, *path;
  } profiles[2]{};
  struct Point {
    Profile *profile;
    void *opaque;
  } points[2]{};
  Profile *custom_profile;
  owner.id.properties = nullptr;
  owner.modifier = &custom_profile;
  auto beveled = [&](int i, void *opaque) {
    custom_profile = &profiles[i];
    profiles[i].path = &points[i];
    points[i] = {custom_profile, opaque};
    auto bytes = run();
    append(bytes, custom_profile, 11);
    append(bytes, profiles[i], 2);
    append(bytes, points[i], 12);
    return bytes;
  };
  assert(matches(beveled(0, nullptr), beveled(1, nullptr)));
  assert(!matches(beveled(0, &profiles[1]), beveled(1, &profiles[1])));
}

static void interior_checks(int h, auto block)
{
  using namespace blender;
  using namespace undo_tabs;
  struct Body {
    ID id{77};
    void *first, *second, *inside;
    uint64_t scalar;
  } body{};
  alignas(8) char data[3][24]{};
  auto encode = [&](int first, int second, void *ptr, bool raw) {
    body.first = data[first];
    body.second = data[second];
    body.inside = raw ? nullptr : ptr;
    auto bytes = block(ID_OB, body);
    const int type = 4;
    memcpy(bytes.data() + (h == 32 ? 4 : 16), &type, 4);
    auto append = [&](const auto &item) {
      auto part = block(BLO_CODE_DATA, item);
      bytes.insert(bytes.end(), part.begin(), part.end());
    };
    append(data[first]);
    append(data[second]);
    if (raw) {
      append(ptr);
    }
    return bytes;
  };
  pair_offsets = {offsetof(Body, first), offsetof(Body, second), offsetof(Body, inside)};
  for (bool raw : {false, true}) {
    for (void *ptr : {static_cast<void *>(nullptr),
                      static_cast<void *>(data[0] + 8),
                      static_cast<void *>(data[1] + 23),
                      static_cast<void *>(data[2] + 1)})
    {
      auto saved = encode(0, 1, ptr, raw), live = encode(2, 0, ptr, raw);
      Chunk a{nullptr, 77, live.data(), live.size()}, b{nullptr, 77, saved.data(), saved.size()};
      DataPairs ids;
      Vector<UndoWalkIDs::Recalc> tags;
      for (UndoTabReuse::Runs pair : {UndoTabReuse::Runs{&a, &b}, UndoTabReuse::Runs{&b, &a}}) {
        MoveComparison check(ids, tags, body.id);
        assert(check.matches(pair, h) == (ptr == nullptr));
      }
    }
  }
  pair_offsets.clear();
}

static void brush_gate_checks(auto block)
{
  using namespace blender;
  Library lib;
  ID brush(61823, 0, true, ID_BR);
  brush.lib = &lib;
  Main main;
  main.libraries = {&lib, &lib + 1};
  auto saved = block(ID_LI, lib), placeholder = block(ID_LINK_PLACEHOLDER, brush);
  Chunk library{nullptr, 40, saved.data(), saved.size()};
  MemFile dictionary{{&library}};
  UndoOwnerMap map{7, 7};
  auto &reuse = g_partial.reuse;
  reuse.dictionary = &dictionary;
  reuse.live_map = &map;
  reuse.walk.linked_ids.append(&brush);
  reuse.aligned = true;
  reuse.source_serial = 1;
  reuse.target_serial = 2;
  const MemFileChunk *suffix = nullptr;
  assert(undo_tabs::brush_source(main, reuse, suffix) && suffix == &library);
  Chunk orphan{nullptr, 61823, placeholder.data(), placeholder.size()};
  MemFile target{{&orphan}};
  reuse.to = &target;
  const int before = calls;
  undo_tabs_capture_live(&main);
  assert(calls == before && !reuse.brush && STREQ(reuse.declined, "orphan placeholder"));
  orphan.size = 8;
  undo_tabs_capture_live(&main);
  assert(calls == before && !reuse.brush && STREQ(reuse.declined, "missing ID header"));
  g_partial = {};
}
