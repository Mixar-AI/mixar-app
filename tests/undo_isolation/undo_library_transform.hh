/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

/* Walk both directions through the live proof and publisher. A linked
 * reference and its local override survive a move of an appended owner. */
static void library_transform_checks()
{
  layout_checks();
  queued_property_checks();
  Main main;
  Scene scene;
  Scene::Master master;
  ViewLayer layers[2];
  scene.master_collection = &master;
  scene.view_layers = {layers, layers + 2};
  main.scenes = {&scene, &scene + 1};
  graph = {&main, true};
  bool pending = false;
  graph.ready = false;
  assert(!undo_tabs::graph_check(main, scene, layers, pending) && pending);
  relations_pending = true;
  assert(!strcmp(undo_tabs::graph_check(main, scene, layers, pending), "graph relations pending"));
  graph.ready = true;
  hidden_graph = {&main, false};
  pending = false;
  assert(!undo_tabs::graph_check(main, scene, layers, pending) && pending);
  assert(!strcmp(undo_tabs::graph_check(main, scene, nullptr, pending), "graph relations pending"));
  assert(!hidden_graph.ready);
  relations_pending = false;
  hidden_graph = {};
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
  {
    /* A failed library proof must isolate the local reader. Both indexes
     * resolve the same linked address, which by itself cannot certify it. */
    g_partial = {};
    g_partial.step_owners = &map;
    auto &reuse = g_partial.reuse;
    reuse.prepare(stack, &stack.steps[1], &map, 69, [](const UndoStep *s) { return s->file; });
    reuse.library_mismatch = reuse.local_reader = true;
    reuse.membership = std::make_unique<UndoTabReuse::Membership>();
    assert(reuse.membership->a.build(live.data()) && reuse.membership->b.build(chunks));
    assert(reuse.membership->a.compatible(reuse.membership->b, true));
    bool metadata;
    assert(BKE_undo_tabs_partial_try_reuse(local.id, local.id, metadata));
    assert(!BKE_undo_tabs_partial_try_reuse(over.id, over.id, metadata));
    auto &dna = *const_cast<SDNA *>(DNA_sdna_current_get());
    static SDNA::Struct layout{};
    layout.type_index = int(dna.types_size.size());
    const int size = sizeof(Object);
    dna.structs.resize(size + 1);
    dna.structs[size] = &layout;
    dna.types_size.push_back(size);
    dna.types.resize(layout.type_index + 1);
    dna.types[layout.type_index] = "Object";
    int moved = weak;
    auto saved = encode_id(local);
    local.id.library_weak_reference = &moved;
    auto current = encode_id(local), data = encode(moved), previous = encode(weak);
    const int code = BLO_CODE_DATA;
    memcpy(previous.data(), &code, 4);
    memcpy(data.data(), &code, 4);
    memcpy(saved.data() + 4, &size, 4);
    memcpy(current.data() + 4, &size, 4);
    chunks[2].buf = saved.data();
    live[2].buf = current.data();
    chunks[3].buf = previous.data();
    live[3].buf = data.data();
    assert(BKE_undo_tabs_partial_try_reuse(local.id, local.id, metadata));
    data.back() ^= 1;
    assert(!BKE_undo_tabs_partial_try_reuse(local.id, local.id, metadata));
    live[3].buf = chunks[3].buf = weak_data.data();
    local.id.library_weak_reference = &weak;
    local.data = &link;
    auto referencing = encode_id(local);
    live[2].buf = chunks[2].buf = referencing.data();
    assert(!BKE_undo_tabs_partial_try_reuse(local.id, local.id, metadata));
    local.data = nullptr;
    live[2].buf = chunks[2].buf = before.data();
  }
  auto walk = [&](bool undo, bool pass, bool unchanged = false) {
    g_partial = {};
    g_partial.step_owners = &map;
    auto &reuse = g_partial.reuse;
    reuse.prepare(stack, &stack.steps[1], &map, 69, [](const UndoStep *s) { return s->file; });
    for (ID *id : {&scene.id, &local.id, &over.id}) {
      reuse.walk.entries.push_back({id->session_uid, id});
    }
    reuse.walk.linked_ids.append(&link);
    reuse.context_layer = layers;
    link.recalc_after_undo_push = 1;
    undo_tabs_capture_live(&main);
    assert(reuse.ready && !reuse.membership);
    bool metadata = false;
    assert(!BKE_undo_tabs_partial_try_reuse(link, link, metadata));
    /* The batch owns the intact layers. Only a raw matching Scene may stay. */
    const char *selection = nullptr;
    reuse.batch_scene = &scene;
    assert(!BKE_undo_tabs_partial_try_reuse(scene.id, scene.id, metadata));
    assert(BKE_undo_tabs_partial_try_reuse(scene.id, scene.id, metadata, nullptr, nullptr, &selection));
    assert(metadata && !selection);
    scene.view_layers.finish--;
    assert(BKE_undo_tabs_partial_try_reuse(scene.id, scene.id, metadata, nullptr, nullptr, &selection));
    scene.view_layers.finish++;
    auto changed_scene = sc;
    changed_scene.back() ^= 1;
    Chunk edited{nullptr, 69, changed_scene.data(), changed_scene.size()};
    reuse.changed.add(69, {&live[1], &edited});
    assert(!BKE_undo_tabs_partial_try_reuse(scene.id, scene.id, metadata, nullptr, nullptr, &selection));
    reuse.changed.remove(69);
    const float x = local.loc[0];
    const int published = tags, relations = relation_updates;
    bool cursor_only = false;
    assert(BKE_undo_tabs_try_translation(&main, &stack.steps[1], undo, nullptr, &cursor_only) == pass);
    assert(cursor_only == unchanged);
    if (unchanged) {
      assert(tags == published && relation_updates == relations);
      assert(reuse.reused == 3);
      assert(reuse.library_ids.is_empty());
    }
    if (pass) {
      assert(reuse.batch_dense.empty() && reuse.batch.is_empty());
    }
    else {
      assert(reuse.batch.size() == 5 && reuse.batch[0] == &lib.id && reuse.batch[1] == &link);
    }
    assert(local.loc[0] == (pass && !unchanged ? (undo ? 0 : 7) : x));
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
  /* An empty push and a recalc-only interval must advance without tagging. */
  live[2].buf = chunks[2].buf;
  live[4].buf = original.data();
  walk(true, true, true);
  walk(false, true, true);
  /* Switching the writer layer changes the Object cache independently
   * of the selection saved on each Base. Both layers remain resident. */
  Bases displayed, other;
  displayed.push_back({&local});
  other.push_back({&local});
  layers[0].list = &displayed;
  layers[1].list = &other;
  auto cache = after;
  auto writer = global;
  auto *alternate = layers + 1;
  memcpy(writer.data() + 32 + offsetof(FileGlobal, cur_view_layer), &alternate, sizeof(alternate));
  chunks[0].buf = writer.data();
  chunks[2].buf = cache.data();
  for (short selected : {0, 1}) {
    displayed[0].flag = local.base_flag = selected;
    other[0].flag = selected ^ BASE_SELECTED;
    auto current = encode_id(local);
    live[2].buf = current.data();
    memcpy(cache.data() + 32 + offsetof(Object, base_flag), &other[0].flag, sizeof(short));
    walk(true, true, true);
    walk(false, true, true);
    assert(local.base_flag == selected && displayed[0].flag == selected);
    undo_tabs::Translation move;
    assert(undo_tabs::prove_translation(live[2], chunks[2], local, move) && move.selection);
    undo_tabs::TransformPlan plan;
    plan.scene = &scene;
    plan.moves.append(move);
    assert(plan.selection_unchanged(layers));
    assert(!plan.selection_unchanged(nullptr) && !plan.selection_unchanged(alternate));
    plan.selection.toggle.append(&displayed[0]);
    assert(!plan.selection_unchanged(layers));
    plan.selection.toggle.clear();
    cache[32 + offsetof(Object, flag)] ^= OB_SELECT;
    assert(!plan.selection_unchanged(layers));
    cache[32 + offsetof(Object, flag)] ^= OB_SELECT;
    other[0].flag = selected;
    assert(!plan.selection_unchanged(layers));
  }
  for (bool undo : {true, false}) {
    displayed[0].flag = local.base_flag = BASE_SELECTABLE | BASE_ENABLED_VIEWPORT;
    other[0].flag = BASE_HIDDEN | BASE_ENABLED_VIEWPORT;
    auto current = encode_id(local);
    auto destination = undo ? before : after;
    memcpy(destination.data() + 32 + offsetof(Object, base_flag), &other[0].flag, sizeof(short));
    live[2].buf = current.data();
    chunks[2].buf = destination.data();
    walk(undo, true);
    assert(local.base_flag == displayed[0].flag && other[0].flag & BASE_HIDDEN);
    destination[32 + offsetof(Object, base_flag) + 1] ^= 0x40;
    undo_tabs::Translation rejected;
    undo_tabs::TransformPlan plan;
    size_t bad = SIZE_MAX;
    assert(!plan.prove_move(live[2], chunks[2], local, rejected, bad, layers));
    assert(bad == offsetof(Object, base_flag));
  }
  local.base_flag = 0;
  layers[0].list = layers[1].list = nullptr;
  chunks[0].buf = global.data();
  live[2].buf = chunks[2].buf = after.data();
  over.id.recalc = 4;
  over.id.recalc_up_to_undo_push = 1;
  over.id.recalc_after_undo_push = 8;
  live[4].buf = changed.data();
  walk(true, true, true);
  assert(over.id.recalc == 4 && !over.id.recalc_up_to_undo_push && !over.id.recalc_after_undo_push);
  std::swap(live[4].buf, chunks[4].buf);
  walk(false, true, true);
  assert(over.id.recalc == 4 && over.id.recalc_up_to_undo_push == 1);
  live[5].buf = edit.data();
  walk(true, false);
  /* Reusing image pixels requires more than equal source DNA. */
  Image image;
  undo_tabs::TransformPlan plan;
  undo_tabs::TransformPlan::Recalc source;
  source.id = &image.id;
  plan.recalc.append(source);
  assert(!plan.reload_image());
  image.id.recalc_after_undo_push = ID_RECALC_SOURCE;
  assert(plan.reload_image());
  image.id.recalc_after_undo_push = 0;
  plan.recalc[0].target_tags = ID_RECALC_SOURCE;
  assert(plan.reload_image());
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
