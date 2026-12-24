/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

/* Exercise the live proof after handlers with two independently encoded
 * streams. UID 61823 is unowned in the fixture, like a foreign brush. */
static void library_checks(int h, auto block)
{
  using namespace blender;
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
    BKE_undo_tabs_verify_live(&main);
    assert(reuse.ready == pass);
    assert(!reuse.try_reuse(lib.id, &map, 7) && !reuse.try_reuse(link, &map, 7));
    assert(reuse.try_reuse(local.id, &map, 7) == pass);
    if (pass) {
      assert(reuse.changed.is_empty());
      if (indexed) {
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
  archive.archive_parent_library = nullptr;
  verify(false);
  g_partial = {};
}
