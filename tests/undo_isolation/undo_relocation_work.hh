/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

{
  /* Embedded owners have no run for the tree. Descend anyway and reject
   * a missing external dependency, including on an address collision. */
  auto check_owner = [&](auto owner, int type) {
    owner.id.type = type;
    owner.id.session_uid = 555555;
    auto raw = encode_id(owner);
    Chunk a{&chunks[5], owner.id.session_uid, raw.data(), raw.size()};
    Chunk b{&other[5], owner.id.session_uid, raw.data(), raw.size()};
    r.membership = std::make_unique<UndoTabReuse::Membership>();
    r.membership->rebound = true;
    assert(r.membership->a.build(&a) && r.membership->b.build(&b));
    bool metadata;
    external = &objects[0].id;
    assert(BKE_undo_tabs_partial_try_reuse(owner.id, owner.id, metadata));
    assert(!BKE_undo_tabs_partial_try_reuse(owner.id, owner.id, metadata, nullptr, "name"));
    external = &scene.id;
    assert(!BKE_undo_tabs_partial_try_reuse(owner.id, owner.id, metadata));
    external = nullptr;
    auto copy = raw;
    b.buf = copy.data();
    copy[32 + offsetof(ID, recalc)] ^= 1;
    assert(BKE_undo_tabs_partial_try_reuse(owner.id, owner.id, metadata) && metadata);
    copy[32 + offsetof(ID, flag)] ^= 1;
    assert(!BKE_undo_tabs_partial_try_reuse(owner.id, owner.id, metadata));
  };
  check_owner(Collection{}, ID_GR);
  for (int type : {int(ID_MA), int(ID_WO), int(ID_LA), int(ID_IM)}) {
    check_owner(Image{}, type);
  }

  /* Exercise node.cc's two loopbacks and both external node edges. The
   * Scene itself always needs native preserve. Check its legacy embedded
   * projection directly, and the modern compositor group as a root NT. */
  for (int type : {int(ID_MA), int(ID_LA), int(ID_WO), int(ID_SCE), int(ID_NT)}) {
    Image owner, image, removed;
    owner.id.type = type;
    owner.id.session_uid = 10001;
    image.id.session_uid = 10002;
    removed.id.session_uid = 10003;
    bNodeTree tree, group;
    group.id.type = tree.id.type = ID_NT;
    group.id.session_uid = 10004;
    ID &root = type == ID_NT ? tree.id : owner.id;
    tree.owner_id = type == ID_NT ? nullptr : &root;
    bNode nodes[] = {{"Group", {}, &group.id, &tree.id}, {"Image", {}, &image.id, &tree.id}};
    tree.nodes = {nodes, nodes + 2};
    test_tree = &tree;
    auto raw = type == ID_NT ? encode_id(tree) : encode_id(owner);
    auto pixels = encode_id(image), old = encode_id(removed), group_data = encode_id(group);
    Chunk g{nullptr, group.id.session_uid, group_data.data(), group_data.size()};
    Chunk im{&g, image.id.session_uid, pixels.data(), pixels.size()};
    Chunk code{&im, root.session_uid, raw.data(), raw.size()};
    r.membership = std::make_unique<UndoTabReuse::Membership>();
    auto &index = *r.membership;
    assert(index.a.build(&code) && index.b.build(&code));
    assert(undo_tabs_links_match(root, index));
    bool metadata;
    assert(BKE_undo_tabs_partial_try_reuse(root, root, metadata) == (type != ID_SCE));
    nodes[1].cached_tree = reinterpret_cast<ID *>(uintptr_t(1));
    const char *reason = nullptr;
    assert(!undo_tabs_links_match(root, index, &reason)); /* never follow a stale cache */
    assert(!strcmp(reason, "node owner cache"));
    nodes[1].cached_tree = &group.id;
    assert(!undo_tabs_links_match(root, index)); /* even a valid run is the wrong tree */
    nodes[1].cached_tree = &tree.id;
    tree.owner_id = &group.id;
    assert(!undo_tabs_links_match(root, index, &reason));
    assert(!strcmp(reason, "tree owner"));
    tree.owner_id = type == ID_NT ? nullptr : &root;
    Chunk gone{&g, removed.id.session_uid, old.data(), old.size()};
    Chunk previous{&gone, root.session_uid, raw.data(), raw.size()};
    index.b = {};
    assert(index.b.build(&previous));
    assert(!undo_tabs_links_match(root, index));
    assert(!BKE_undo_tabs_partial_try_reuse(root, root, metadata));
    test_tree = nullptr;
  }

  /* Reproduce both directions of the material/light/world fan-out. The
   * preview and socket payloads must be compared, even past a chunk split. */
  for (int type : {ID_MA, ID_LA, ID_WO}) {
    Image owner;
    owner.id.type = type;
    owner.id.session_uid = 555556;
    strcpy(owner.id.name, type == ID_MA ? "MAPaint" : type == ID_WO ? "WOSky" : "LALamp");
    r.profiled_refusals = {};
    bNodeTree tree;
    tree.id.recalc_after_undo_push = 4;
    test_tree = &tree;
    auto first = encode_id(owner);
    auto node = typed(tree);
    int code = BLO_CODE_DATA;
    memcpy(node.data(), &code, 4);
    first.insert(first.end(), node.begin(), node.end());
    auto preview = encode(std::array<uint32_t, 16>{});
    first.insert(first.end(), preview.begin(), preview.end());
    auto saved = first;
    const size_t embedded = 32 + sizeof(owner) + 32;
    saved[embedded + offsetof(ID, recalc_up_to_undo_push)] = 7;
    saved[embedded + offsetof(ID, recalc_after_undo_push)] = 0;
    saved[32 + offsetof(ID, recalc)] = 1;
    const size_t split = embedded + offsetof(ID, recalc) + 1;
    Chunk tail{nullptr, owner.id.session_uid, first.data() + split, first.size() - split};
    Chunk a{&tail, owner.id.session_uid, first.data(), split};
    Chunk b{nullptr, owner.id.session_uid, saved.data(), saved.size()};
    for (bool membership : {true, false}) {
      r.membership.reset();
      r.aligned = !membership;
      if (membership) {
        r.membership = std::make_unique<UndoTabReuse::Membership>();
        assert(r.membership->a.build(&a) && r.membership->b.build(&b));
      }
      r.changed.add_overwrite(owner.id.session_uid, {&a, &b});
      bool metadata;
      UndoTreeRecalc tags;
      const int count_before = r.reused;
      for (int i = 0; i < 823; ++i) {
        assert(BKE_undo_tabs_partial_try_reuse(owner.id, owner.id, metadata, &tags));
        assert(metadata && tags.live == &tree.id && tags.up_to == 7);
      }
      assert(r.reused == count_before + 823 && tree.id.recalc_after_undo_push == 4);
      for (size_t offset : {embedded + offsetof(ID, flag), saved.size() - 1}) {
        saved[offset] ^= 1;
        assert(!BKE_undo_tabs_partial_try_reuse(owner.id, owner.id, metadata, &tags));
        saved[offset] ^= 1;
      }
    }
    /* Reverse direction. No pending tree flag, but restore the target's
     * recalc words even when the outer ID has no pending work. */
    tree.id.recalc_after_undo_push = 0;
    tree.id.recalc_up_to_undo_push = 7;
    r.changed.add_overwrite(owner.id.session_uid, {&b, &a});
    UndoTreeRecalc reverse;
    bool metadata;
    assert(BKE_undo_tabs_partial_try_reuse(owner.id, owner.id, metadata, &reverse));
    assert(metadata && reverse.live == &tree.id && reverse.up_to == 0);
    test_tree = nullptr;
  }
  {
    Object ob{ID(456700)};
    auto live = encode_id(ob), target = live;
    target[32 + offsetof(Object, base_flag)] ^= BASE_SELECTED;
    Chunk a{nullptr, ob.id.session_uid, live.data(), live.size()};
    Chunk b{nullptr, ob.id.session_uid, target.data(), target.size()};
    r.membership.reset();
    r.aligned = true;
    r.changed.add_overwrite(ob.id.session_uid, {&a, &b});
    bool metadata;
    const char *selection = nullptr;
    assert(BKE_undo_tabs_partial_try_reuse(ob.id, ob.id, metadata, nullptr, nullptr, &selection));
    assert(metadata && selection == b.buf + 32 && !ob.base_flag);
    r.changed.remove(ob.id.session_uid);
  }
  {
    Mesh mesh;
    Key key;
    mesh.key = &key;
    key.from = &mesh.id;
    auto me = encode_id(mesh), ke = encode_id(key), prior_me = me, prior_ke = ke;
    const uint64_t m = 0x12300, k = 0x45600;
    memcpy(prior_me.data() + 8, &m, 8);
    memcpy(prior_me.data() + 32 + offsetof(Mesh, key), &k, 8);
    memcpy(prior_ke.data() + 8, &k, 8);
    memcpy(prior_ke.data() + 32 + offsetof(Key, from), &m, 8);
    Chunk p{nullptr, key.id.session_uid, ke.data(), ke.size()};
    Chunk q{nullptr, key.id.session_uid, prior_ke.data(), prior_ke.size()};
    Chunk a{&p, mesh.id.session_uid, me.data(), me.size()};
    Chunk b{&q, mesh.id.session_uid, prior_me.data(), prior_me.size()};
    r.membership = std::make_unique<UndoTabReuse::Membership>();
    assert(r.membership->a.build(&a) && r.membership->b.build(&b));
    bool meta;
    auto keep = [&]() { return BKE_undo_tabs_partial_try_reuse(mesh.id, mesh.id, meta) && meta; };
    assert(!keep());
    r.witnessed.add(mesh.id.session_uid);
    assert(keep());
    for (char *slot : {prior_me.data() + 32 + offsetof(Mesh, key),
                       prior_ke.data() + 32 + offsetof(Key, from), prior_ke.data() + 8}) {
      *slot ^= 1;
      assert(!keep());
      *slot ^= 1;
    }
    key.from = nullptr;
    assert(!keep());
    key.from = &mesh.id;
    r.witnessed = {};
    r.leaf_only.add(mesh.id.session_uid);
    auto third = prior_ke;
    Chunk t{nullptr, key.id.session_uid, third.data(), third.size()};
    Chunk v{&t, mesh.id.session_uid, prior_me.data(), prior_me.size()};
    r.membership->previous = std::make_unique<undo_tabs::Cursor>();
    assert(r.membership->previous->build(&v) && keep());
    third[32 + offsetof(Key, from)] ^= 1;
    assert(!keep());
    r.leaf_only = {};
  }
  /* A witness proves bytes only. Keep the owner through a relocated
   * material array, but still reject a replaced material. */
  for (bool object : {false, true}) {
    Material paint;
    Material *slots[] = {&paint}, *old_slots[] = {&paint};
    Mesh mesh;
    Object ob{ID(456788)};
    mesh.mat = ob.mat = slots;
    mesh.totcol = ob.totcol = 1;
    ID &owner = object ? ob.id : mesh.id;
    auto live = object ? encode_id(ob) : encode_id(mesh);
    mesh.mat = ob.mat = old_slots;
    auto saved = object ? encode_id(ob) : encode_id(mesh);
    mesh.mat = ob.mat = slots;
    auto material = encode_id(paint), prior = material;
    Chunk current{nullptr, paint.id.session_uid, material.data(), material.size()};
    Chunk old{nullptr, paint.id.session_uid, prior.data(), prior.size()};
    Chunk a{&current, owner.session_uid, live.data(), live.size()};
    Chunk b{&old, owner.session_uid, saved.data(), saved.size()};
    r.membership = std::make_unique<UndoTabReuse::Membership>();
    assert(r.membership->a.build(&a) && r.membership->b.build(&b));
    r.witnessed.add(owner.session_uid);
    bool metadata;
    assert(BKE_undo_tabs_partial_try_reuse(owner, owner, metadata) && metadata);
    prior[8] ^= 1;
    assert(!BKE_undo_tabs_partial_try_reuse(owner, owner, metadata));
    r.witnessed = {};
  }
  {
    Mesh mesh;
    Object ob{ID(456789)};
    ob.data = &mesh.id;
    auto live_object = encode_id(ob), live_mesh = encode_id(mesh);
    auto old_object = live_object, old_mesh = live_mesh;
    uint64_t old_key = uint64_t(&scene);
    memcpy(old_mesh.data() + 8, &old_key, 8);
    memcpy(old_object.data() + 32 + offsetof(Object, data), &old_key, 8);
    old_object[8] ^= 1;
    Chunk ma{nullptr, mesh.id.session_uid, live_mesh.data(), live_mesh.size()};
    Chunk mb{nullptr, mesh.id.session_uid, old_mesh.data(), old_mesh.size()};
    Chunk a{&ma, ob.id.session_uid, live_object.data(), live_object.size()};
    Chunk b{&mb, ob.id.session_uid, old_object.data(), old_object.size()};
    r.membership = std::make_unique<UndoTabReuse::Membership>();
    r.membership->rebound = true;
    assert(r.membership->a.build(&a) && r.membership->b.build(&b));
    bool metadata;
    assert(BKE_undo_tabs_partial_try_reuse(mesh.id, mesh.id, metadata) && metadata);
    assert(BKE_undo_tabs_partial_try_reuse(ob.id, ob.id, metadata) && metadata);
    const char *selection = nullptr;
    auto batch = [&] {
      return BKE_undo_tabs_partial_try_reuse(ob.id, ob.id, metadata, nullptr, nullptr, &selection);
    };
    old_object[32 + offsetof(Object, flag)] ^= OB_SELECT;
    old_object[32 + offsetof(Object, base_flag)] ^= BASE_SELECTED;
    assert(!BKE_undo_tabs_partial_try_reuse(ob.id, ob.id, metadata));
    assert(batch() && metadata && selection == b.buf + 32 && !ob.flag && !ob.base_flag);
    old_mesh[8] ^= 1;
    assert(!batch() && !selection);
    old_mesh[8] ^= 1;
    old_object[32 + offsetof(Object, flag)] ^= 2;
    assert(!batch() && !selection);
    old_object[32 + offsetof(Object, flag)] ^= 2;
    old_object[32 + offsetof(Object, loc)] ^= 1;
    assert(!batch() && !selection);
    old_object[32 + offsetof(Object, flag)] ^= OB_SELECT;
    old_object[32 + offsetof(Object, base_flag)] ^= BASE_SELECTED;
    assert(!BKE_undo_tabs_partial_try_reuse(ob.id, ob.id, metadata));
    old_object[32 + offsetof(Object, loc)] ^= 1;
    // The narrower witness also needs actual slot correspondence on
    // address reuse, even when both pairs of encoded runs matched.
    r.leaf_only.add(ob.id.session_uid);
    assert(BKE_undo_tabs_partial_try_reuse(ob.id, ob.id, metadata) && metadata);
    old_mesh[8] ^= 1;
    assert(!BKE_undo_tabs_partial_try_reuse(ob.id, ob.id, metadata));
  }
}
