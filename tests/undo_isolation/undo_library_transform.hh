/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

/* Walk both directions through the live proof and publisher. A linked
 * reference and its local override survive a move of an appended owner. */
static void library_transform_checks()
{
  Main main;
  Scene scene;
  Scene::Master master;
  ViewLayer layer;
  scene.master_collection = &master;
  scene.view_layers = {&layer, &layer + 1};
  main.scenes = {&scene, &scene + 1};
  graph = {&main, true};
  Library lib;
  main.libraries = {&lib, &lib + 1};
  ID link{42, 0, true};
  link.lib = &lib;
  strcpy(link.name, "OBRef");
  Object local{ID(43)}, over{ID(44)};
  ID *reference = &link;
  int weak = 18;
  local.id.library_weak_reference = &weak;
  over.id.override_library = &reference;
  main.ids = {&scene.id, &local.id, &over.id, &lib.id, &link};
  FileGlobal fg;
  auto global = encode(fg), sc = encode_id(scene), li = encode_id(lib), ref = encode(link);
  int code = BLO_CODE_GLOB, placeholder = ID_LINK_PLACEHOLDER, type = sizeof(ID);
  memcpy(global.data(), &code, 4);
  memcpy(ref.data(), &placeholder, 4);
  memcpy(ref.data() + 4, &type, 4);
  auto before = encode_id(local), original = encode_id(over);
  auto weak_data = encode(weak), override_data = encode(reference);
  local.loc[0] = 7;
  auto after = encode_id(local);
  Chunk chunks[] = {{nullptr, 0, global.data(), global.size()},
                    {nullptr, 69, sc.data(), sc.size()},
                    {nullptr, 43, before.data(), before.size()},
                    {nullptr, 43, weak_data.data(), weak_data.size()},
                    {nullptr, 44, original.data(), original.size()},
                    {nullptr, 44, override_data.data(), override_data.size()},
                    {nullptr, 40, li.data(), li.size()},
                    {nullptr, 42, ref.data(), ref.size()},
                    {nullptr, 0, "DNA1", 4}};
  std::vector<Chunk> live(std::begin(chunks), std::end(chunks));
  auto wire = [](auto &list) {
    for (size_t i = 1; i < std::size(list); ++i) {
      list[i - 1].next = &list[i];
      list[i].prev = &list[i - 1];
    }
  };
  wire(live);
  wire(chunks);
  MemFile target{{chunks}};
  main.file.chunks.head = live.data();
  UndoOwnerMap map{69, 0};
  UndoStack stack{{{&main.file, &map}, {&target, &map}, {&target, &map}}};
  stack.mixar_reuse_source = &stack.steps[0];
  auto walk = [&](bool undo, bool pass) {
    g_partial = {};
    g_partial.step_owners = &map;
    auto &reuse = g_partial.reuse;
    reuse.prepare(stack, &stack.steps[1], &map, 69, [](const UndoStep *s) { return s->file; });
    for (ID *id : {&scene.id, &local.id, &over.id}) {
      reuse.walk.entries.push_back({id->session_uid, id});
    }
    reuse.walk.linked_ids.append(&link);
    link.recalc_after_undo_push = 1;
    BKE_undo_tabs_verify_live(&main);
    assert(reuse.ready && !reuse.membership);
    bool metadata = false;
    assert(!BKE_undo_tabs_partial_try_reuse(link, link, metadata));
    const float x = local.loc[0];
    assert(BKE_undo_tabs_try_translation(&main, &stack.steps[1], undo) == pass);
    if (pass) {
      assert(reuse.batch_dense.empty() && reuse.batch.is_empty());
    }
    else {
      assert(reuse.batch.size() == 5 && reuse.batch[0] == &lib.id && reuse.batch[1] == &link);
    }
    assert(local.loc[0] == (pass ? (undo ? 0 : 7) : x));
    assert(link.recalc_after_undo_push == (pass ? 0 : 1));
    assert(reference == &link && link.lib == &lib && over.id.override_library == &reference);
    assert(local.id.library_weak_reference == &weak && weak == 18);
    if (pass) {
      assert(!stack.steps[1].mixar_declined && reuse.reused >= 2);
    }
  };
  live[2].buf = after.data();
  auto changed = original;
  changed[32 + offsetof(Object, loc)] ^= 1;
  live[4].buf = changed.data();
  walk(true, false);
  assert(!strcmp(stack.steps[1].mixar_declined, "library override"));
  live[4].buf = original.data();
  auto edit = override_data;
  edit[32] ^= 1;
  live[5].buf = edit.data();
  walk(true, false);
  live[5].buf = override_data.data();
  auto diff = weak_data;
  diff[32] ^= 1;
  live[3].buf = diff.data();
  walk(true, false);
  live[3].buf = weak_data.data();
  changed = original;
  changed[32 + offsetof(ID, recalc_up_to_undo_push)] ^= 1;
  live[4].buf = changed.data();
  walk(true, true);
  std::swap(live[2].buf, chunks[2].buf);
  walk(false, true);
  /* The reader relocated the render list. The source and destination
   * retain the old keys. No datamap entry survives in this fixture. */
  auto &bindings = undo_tabs::bindings;
  bindings = {};
  bindings.scene = 69;
  std::vector<Chunk> previous(std::begin(chunks), std::end(chunks));
  wire(previous);
  MemFile dictionary{{previous.data()}};
  stack.steps[0].file = &dictionary;
  int views[] = {11, 12}, old_views[] = {11, 12};
  scene.r.views = {old_views, old_views + 2};
  auto old_scene = encode_id(scene);
  auto old_data = encode(old_views);
  old_scene.insert(old_scene.end(), old_data.begin(), old_data.end());
  scene.r.views = {views, views + 2};
  auto output = encode_id(scene);
  auto data = encode(views);
  output.insert(output.end(), data.begin(), data.end());
  auto fresh = output;
  previous[1].buf = chunks[1].buf = old_scene.data();
  previous[1].size = chunks[1].size = live[1].size = output.size();
  live[1].buf = fresh.data();
  auto capture = std::make_shared<MemFile>();
  Chunk post{nullptr, 69, output.data(), output.size()};
  capture->chunks.head = &post;
  auto pin = [&] { bindings.merge(capture, 1); };
  pin();
  for (int i = 0; i < 4; ++i) {
    std::swap(live[2].buf, chunks[2].buf);
    walk(i % 2 == 0, true);
    assert(g_partial.reuse.witnessed.contains(69));
  }
  fresh.back() ^= 1;
  walk(true, false);
  fresh.back() ^= 1;
  pin();
  auto silent = old_scene;
  silent.back() ^= 1;
  previous[1].buf = silent.data();
  walk(true, false);
  previous[1].buf = old_scene.data();
  pin();
  auto different = ref;
  different[8] ^= 1;
  previous[7].buf = different.data();
  walk(true, false);
  pin();
  different = ref;
  different[32 + offsetof(ID, flag)] ^= 1;
  previous[7].buf = different.data();
  walk(true, false);
  bindings = {};
  /* Ordinary placeholders retain live direction. Only full packed IDs take
   * the target word, with the traversed interval selected by direction. */
  UndoWalkIDs walk_ids;
  Object packed{ID(45, 0, true)};
  walk_ids.linked_ids = {&link, &packed.id};
  walk_ids.packed.append({&packed.id, 8, 2});
  link.recalc_up_to_undo_push = 32;
  for (bool undo : {true, false}) {
    packed.id.recalc = 0;
    packed.id.recalc_up_to_undo_push = 4;
    undo_tabs::restore_library_tags(main, walk_ids, undo);
    assert(packed.id.recalc == (undo ? 12u : 10u));
    assert(packed.id.recalc_up_to_undo_push == 2 && !packed.id.recalc_after_undo_push);
    assert(link.recalc_up_to_undo_push == 32);
  }
  g_partial = {};
}
