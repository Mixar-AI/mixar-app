/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

/* Rebuilding a brush asset binding changes the private allocation keys.
 * Reject a changed value, a real ID edit or a missing allocation. */
static void sculpt_binding_checks(int h, auto block)
{
  using namespace blender;
  auto &dna = *const_cast<SDNA *>(DNA_sdna_current_get());
  static SDNA::Struct paint{5, 0, {}}, weak{6, 0, {}};
  dna.structs.resize(7);
  dna.types.resize(7);
  dna.types[5] = "Sculpt";
  dna.types[6] = "AssetWeakReference";
  dna.types_size.resize(7);
  dna.structs[5] = &paint;
  dna.structs[6] = &weak;
  dna.types_size[5] = sizeof(Sculpt);
  dna.types_size[6] = sizeof(AssetWeakReference);
  Scene scene{};
  Sculpt sculpt{};
  AssetWeakReference refs[4]{};
  char names[4][8] = {"brush", "brush", "brush", "brush"};
  ID brush{55};
  auto encode = [&](int index, bool swap = false) {
    auto bytes = block(ID_SCE, scene);
    auto append = [&](const auto &item, int type) {
      auto data = block(BLO_CODE_DATA, item);
      memcpy(data.data() + (h == 32 ? 4 : 16), &type, 4);
      bytes.insert(bytes.end(), data.begin(), data.end());
    };
    const int first = index + int(swap), second = index + int(!swap);
    sculpt.paint.brush_asset_reference = refs + first;
    sculpt.paint.tool_brush_bindings.main_brush_asset_reference = refs + second;
    append(sculpt, 5);
    for (int i : {first, second}) {
      refs[i].relative_asset_identifier = names[i];
      append(refs[i], 6);
      append(names[i], 0);
    }
    return bytes;
  };
  auto saved = encode(0);
  auto compare = [&](auto fresh, bool equal) {
    Chunk a{nullptr, 69, fresh.data(), fresh.size()}, b{nullptr, 69, saved.data(), saved.size()};
    undo_tabs::DataPairs ids;
    undo_tabs::RunComparison check(ids);
    const auto before = fresh;
    assert((check.load({&a, &b}, h) &&
            check.compare([](auto &, auto) { return true; }, [] { return true; })) == equal);
    assert(fresh == before);
  };
  compare(encode(2), true);
  compare(encode(0, true), true);
  for (auto **link : {&sculpt.paint.brush, &sculpt.paint.palette, &sculpt.gravity_object}) {
    *link = &brush;
    compare(encode(2), false);
    *link = nullptr;
  }
  names[3][0] = 'B';
  compare(encode(2), false);
  names[3][0] = 'b';
  auto wrong = encode(2);
  wrong[2 * h + sizeof(Scene) + sizeof(Sculpt) + 8] ^= 1;
  compare(wrong, false);
}

/* Exercise the live proof after handlers with two independently encoded
 * streams. UID 61823 is unowned in the fixture, like a foreign brush. */
static void library_checks(int h, auto block)
{
  using namespace blender;
  sculpt_binding_checks(h, block);
  Library libs[2];
  Library &lib = libs[0], &archive = libs[1];
  archive.id.session_uid = 41;
  archive.flag = LIBRARY_FLAG_IS_ARCHIVE;
  archive.archive_parent_library = &lib;
  ID link(42, 0, true), brush(61823, 0, true);
  link.lib = brush.lib = &lib;
  strcpy(link.name, "OBLink");
  link.tag = 3;
  Object packed{ID(43, 0, true)};
  packed.id.lib = &archive;
  packed.id.flag = ID_FLAG_LINKED_AND_PACKED;
  Object local{ID(44)};
  local.data = &link;
  FileGlobal fg;
  auto unused = [&](Library &candidate, bool extra) {
    auto bytes = block(ID_LI, candidate);
    const int type = dna::sdna_struct_id_get<Library>();
    memcpy(bytes.data() + (h == 32 ? 4 : 16), &type, 4);
    Chunk tail{nullptr, extra ? 42u : 0u, "DNA1", 4};
    Chunk start{&tail, candidate.id.session_uid, bytes.data(), bytes.size()};
    return undo_tabs::empty_library(&start);
  };
  assert(unused(lib, false));
  assert(!unused(lib, true) && !unused(archive, false));
  PackedFile file{};
  lib.packedfile = &file;
  assert(!unused(lib, false));
  lib.packedfile = nullptr;
  auto placeholder = [&](ID &id) {
    auto bytes = block(ID_LINK_PLACEHOLDER, id);
    const int type = dna::sdna_struct_id_get<ID>();
    memcpy(bytes.data() + (h == 32 ? 4 : 16), &type, 4);
    return bytes;
  };
  auto global = block(BLO_CODE_GLOB, fg), ob = block(ID_OB, local), li = block(ID_LI, lib);
  auto ref = placeholder(link), foreign = placeholder(brush);
  auto packed_lib = block(ID_LI, archive), body = block(ID_OB, packed);
  int value = 5;
  auto data = block(BLO_CODE_DATA, value);
  std::vector<Chunk> saved, live;
  auto append = [&](uint32_t uid, const auto &bytes) {
    saved.push_back({nullptr, uid, bytes.data(), bytes.size()});
  };
  append(0, global);
  append(44, ob);
  append(40, li);
  auto wire = [](auto &items) {
    items.push_back({nullptr, 0, "DNA1", 4});
    for (size_t i = 1; i < items.size(); i++) {
      items[i - 1].next = &items[i];
      items[i].prev = &items[i - 1];
    }
  };
  Main main;
  main.libraries = {libs, libs + 1};
  MemFile target{};
  auto reset = [&]() {
    live = saved;
    wire(live);
    auto copy = saved;
    wire(copy);
    saved.swap(copy);
    target.chunks.head = saved.data();
    main.file.chunks.head = live.data();
  };
  UndoOwnerMap map;
  UndoStack stack{{{&target, &map}, {&target, &map}, {&target, &map}}};
  stack.mixar_reuse_source = &stack.steps[0];
  auto &reuse = g_partial.reuse;
  Vector<ID *> links;
  auto verify = [&](bool pass, bool indexed = false) {
    reuse = {};
    g_partial.step_owners = &map;
    reuse.walk.entries.push_back({44, &local.id});
    reuse.walk.linked_ids = links;
    reuse.prepare(stack, &stack.steps[1], &map, 7, [](const UndoStep *s) { return s->file; });
    reuse.aligned = !indexed;
    undo_tabs_capture_live(&main);
    assert(reuse.ready == pass);
    assert(!reuse.try_reuse(lib.id, &map, 7) && !reuse.try_reuse(link, &map, 7));
    assert(reuse.try_reuse(local.id, &map, 7) == pass);
    if (pass) {
      assert(reuse.changed.is_empty());
      if (indexed) {
        assert(reuse.batch.size() == 4 && reuse.batch[0] == &lib.id &&
               reuse.batch[1] == &link && reuse.batch[2] == &brush && reuse.batch[3] == &local.id);
        assert(reuse.membership->a.matches(link) && reuse.membership->b.matches(link));
      }
      else {
        assert(!reuse.declined && !reuse.membership);
      }
    }
    else {
      assert(reuse.declined && !reuse.membership);
    }
  };

  reset();
  verify(true); /* An append can leave just a Library. */
  main.libraries = {};
  verify(false);
  main.libraries = {libs, libs + 1};
  saved[2].buf = ref.data();
  verify(false); /* A placeholder cannot precede its library. */
  saved[2].buf = li.data();
  saved.pop_back();
  append(42, ref);
  append(61823, foreign);
  links = {&link, &brush};
  reset();
  verify(true);
  verify(true, true);
  /* Placeholder order within a library does not change UID resolution. */
  std::swap(live[3].buf, live[4].buf);
  std::swap(live[3].id_session_uid, live[4].id_session_uid);
  verify(true);
  verify(true, true);
  live[4].id_session_uid = live[3].id_session_uid;
  verify(false);
  live[3] = saved[3];
  live[4] = saved[4];
  live[3].prev = &live[2];
  live[3].next = &live[4];
  live[4].prev = &live[3];
  live[4].next = &live[5];
  auto changed = ref;
  live[3].buf = changed.data();
  changed[h + offsetof(ID, recalc_up_to_undo_push)] ^= 1;
  verify(true);
  for (size_t at : {size_t(0),
                    size_t(8),
                    size_t(h) + offsetof(ID, lib),
                    h + offsetof(ID, name),
                    h + offsetof(ID, session_uid),
                    h + offsetof(ID, flag),
                    h + offsetof(ID, tag)})
  {
    changed[at] ^= 1;
    verify(false);
    changed[at] ^= 1;
  }
  live[3].buf = ref.data();
  /* A reload can preserve the name and either key independently. */
  ID replacement = link;
  links[0] = &replacement;
  auto replaced = placeholder(replacement);
  live[3].buf = replaced.data();
  verify(false);
  links[0] = &link;
  link.session_uid = live[3].id_session_uid = 45;
  auto new_uid = placeholder(link);
  live[3].buf = new_uid.data();
  verify(false);
  link.session_uid = live[3].id_session_uid = 42;
  live[3].buf = ref.data();
  auto other = foreign;
  live[4].buf = other.data();
  other[8] ^= 1;
  verify(false); /* Foreign replacement cannot hide behind the tab filter. */
  live[4].buf = foreign.data();
  live[4].id_session_uid++;
  verify(false);
  live[4].id_session_uid--;
  auto relocated = li;
  live[2].buf = relocated.data();
  for (size_t at : {size_t(8),
                    h + offsetof(Library, filepath),
                    h + offsetof(Library, undo_runtime_tag),
                    h + offsetof(Library, packedfile)})
  {
    relocated[at] ^= 1;
    verify(false);
    relocated[at] ^= 1;
  }
  live[2].buf = li.data();
  link.lib = &archive;
  verify(false);
  link.lib = &lib;
  links.pop_back();
  verify(false);
  links.append(&link);
  verify(false);
  links[1] = &brush;
  verify(true);
  UndoOwnerMap orphan{0};
  g_partial.step_owners = &orphan;
  assert(undo_tabs::check_libraries(main, reuse, main.file, &saved[2]));
  g_partial.step_owners = &map;
  assert(!undo_tabs::check_libraries(main, reuse, main.file, &saved[2]));

  /* A packed .blend keeps a shared allocation. Never read its bytes. */
  Storage pins;
  const auto *owner = reinterpret_cast<const ImplicitSharingInfo *>(2);
  PackedFile pf{reinterpret_cast<void *>(1), owner, 900000000};
  lib.packedfile = &pf;
  li = block(ID_LI, lib);
  live[2].buf = saved[2].buf = li.data();
  verify(false);
  target.shared_storage = &pins;
  pins.sharing_info_by_address_id.add(1, {pf.data, owner});
  pins.size_by_address_id.add(1, pf.size);
  verify(true);
  pf.size--;
  verify(false);
  pf.size++;
  pf.sharing_info = reinterpret_cast<const ImplicitSharingInfo *>(3);
  verify(false);
  lib.packedfile = nullptr;
  li = block(ID_LI, lib);
  saved[2].buf = li.data();

  /* Individually packed IDs have ordinary DNA and DATA in an archive. */
  main.libraries.finish++;
  links.append(&packed.id);
  saved.pop_back();
  append(41, packed_lib);
  append(43, body);
  append(43, data);
  reset();
  verify(true);
  auto edit = body;
  live[6].buf = edit.data();
  edit[h + offsetof(ID, recalc_up_to_undo_push)] ^= 1;
  verify(true);
  assert(reuse.walk.packed.size() == 1 && reuse.walk.packed[0].id == &packed.id);
  edit[h + offsetof(Object, loc)] ^= 1;
  verify(false);
  live[6].buf = body.data();
  auto extra = data;
  live[7].buf = extra.data();
  extra[h] ^= 1;
  verify(false);
  live[7].buf = nullptr;
  verify(false);
  live[7].buf = data.data();
  packed.id.flag |= ID_FLAG_FAKEUSER;
  verify(false);
  packed.id.flag &= ~ID_FLAG_FAKEUSER;
  /* A packed member has a complete typed body. Pair only its own DATA
   * and keep a changed payload distinguishable from a moved allocation. */
  auto &dna = *const_cast<SDNA *>(DNA_sdna_current_get());
  static SDNA::Struct layout{7, 0, {}};
  const int type = sizeof(Object);
  dna.structs.resize(type + 1);
  dna.structs[type] = &layout;
  dna.types.resize(8);
  dna.types[7] = "Object";
  dna.types_size.resize(8);
  dna.types_size[7] = sizeof(Object);
  undo_tabs::pair_offsets = {offsetof(Object, modifier)};
  int other_value = value;
  auto other_data = block(BLO_CODE_DATA, other_value);
  packed.modifier = &value;
  auto old_body = block(ID_OB, packed);
  packed.modifier = &other_value;
  auto new_body = block(ID_OB, packed);
  for (auto *buf : {&old_body, &new_body}) {
    memcpy(buf->data() + (h == 32 ? 4 : 16), &type, 4);
  }
  saved[6].buf = old_body.data();
  live[6].buf = new_body.data();
  live[7].buf = other_data.data();
  verify(true);
  other_data[h] ^= 1;
  verify(false);
  other_data[h] ^= 1;
  undo_tabs::pair_offsets.clear();
  live[6].buf = saved[6].buf = body.data();
  live[7].buf = data.data();
  packed.modifier = nullptr;
  /* Only a foreign Keep can skip a packed tree body. Shared restores and
   * the walking owner must still detect an edit. */
  packed.id.type = ID_NT;
  auto tree = block(ID_NT, packed);
  saved[6].buf = live[6].buf = tree.data();
  live[7].buf = extra.data();
  auto accepts = [&] {
    reuse.library_ids.clear();
    return !undo_tabs::check_libraries(main, reuse, main.file, &saved[2]);
  };
  assert(!accepts());
  map.owner = 8;
  assert(accepts());
  g_partial.restore.add(packed.id.session_uid);
  assert(!accepts());
  g_partial.restore.clear();
  map.owner = 7;
  live[7].buf = data.data();
  assert(accepts());
  archive.archive_parent_library = nullptr;
  verify(false);
  g_partial = {};
}
