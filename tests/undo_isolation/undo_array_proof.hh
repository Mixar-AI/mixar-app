/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

static void array_checks(int h, auto block)
{
  using namespace blender;
  using namespace undo_tabs;
  DataPairs ids;
  Vector<UndoWalkIDs::Recalc> tags;
  ID owner(77, 0, false, ID_AC);
  int64_t elements[4]{};
  void *slots[] = {elements, elements + 1};
  void *saved[] = {elements + 2, elements + 3};
  auto array = [&](auto &value, auto **&field, int &length) {
    using T = std::remove_reference_t<decltype(value)>;
    auto test = [&](int count, bool wrong, bool missing) {
      MoveComparison check(ids, tags, owner);
      field = slots;
      length = count;
      check.x.resize(sizeof(T) + sizeof(slots));
      memcpy(check.x.data(), &value, sizeof(T));
      memcpy(check.x.data() + sizeof(T), slots, sizeof(slots));
      check.y = check.x;
      memcpy(check.y.data() + sizeof(T), saved, sizeof(saved));
      assert(check.data.add(uint64_t(slots), uint64_t(saved), sizeof(slots)));
      assert(check.data.add(uint64_t(slots[0]), uint64_t(saved[wrong]), 8));
      if (!missing) {
        assert(check.data.add(uint64_t(slots[1]), uint64_t(saved[!wrong]), 8));
      }
      check.blocks.append({sizeof(T), BLO_CODE_DATA, 0, uint64_t(slots), sizeof(slots), 1});
      return check.action_arrays(dna::sdna_struct_id_get<T>(), 0) &&
             check.arrays.contains(uint64_t(slots)) && check.compare_arrays();
    };
    assert(test(2, false, false));
    assert(!test(1, false, false));
    assert(!test(2, true, false));
    assert(!test(2, false, true));
    length = 0;
    field = nullptr;
  };
  bAction action{};
  ActionLayer layer{};
  ActionStripKeyframeData keys{};
  ActionChannelbag bag{};
  array(action, action.layer_array, action.layer_array_num);
  array(action, action.slot_array, action.slot_array_num);
  array(action, action.strip_keyframe_data_array, action.strip_keyframe_data_array_num);
  array(layer, layer.strip_array, layer.strip_array_num);
  array(keys, keys.channelbag_array, keys.channelbag_array_num);
  array(bag, bag.group_array, bag.group_array_num);
  array(bag, bag.fcurve_array, bag.fcurve_array_num);

  /* Slot array ownership and the identities of its contents are independent. */
  Object object{ID(77)};
  ID paint(85), prior(85), other(86);
  assert(ids.add(uint64_t(&paint), uint64_t(&prior), sizeof(ID)));
  auto encode = [&](void **storage, ID *material) {
    storage[0] = material;
    storage[1] = nullptr;
    object.mat = reinterpret_cast<Material **>(storage);
    object.totcol = 2;
    auto raw = block(ID_OB, object);
    const int type = dna::sdna_struct_id_get<Object>();
    memcpy(raw.data() + (h == 32 ? 4 : 16), &type, 4);
    auto data = block(BLO_CODE_DATA, *reinterpret_cast<void *(*)[2]>(storage));
    raw.insert(raw.end(), data.begin(), data.end());
    return raw;
  };
  pair_offsets = {offsetof(Object, mat)};
  auto a = encode(slots, &paint);
  auto compare = [&](ID *material) {
    auto b = encode(saved, material);
    Chunk left{nullptr, 77, a.data(), a.size()}, right{nullptr, 77, b.data(), b.size()};
    MoveComparison check(ids, tags, object.id);
    return check.matches({&left, &right}, h);
  };
  assert(compare(&prior));
  assert(!compare(&other));
  assert(!compare(nullptr));
  pair_offsets.clear();

  /* Identical wrappers cannot prove a pin that is absent or has a different owner. */
  ID image(89, 0, false, ID_IM);
  MoveComparison check(ids, tags, image);
  PackedFile file{elements, reinterpret_cast<const ImplicitSharingInfo *>(slots), 16};
  check.x.resize(sizeof(file));
  memcpy(check.x.data(), &file, sizeof(file));
  check.blocks.append({0, BLO_CODE_DATA, dna::sdna_struct_id_get<PackedFile>(),
                       uint64_t(&file), sizeof(file), 1});
  Storage storage;
  MemFile target{{nullptr}, &storage};
  auto valid = [&] { return check.image_source(target, reinterpret_cast<const char *>(&image)); };
  assert(!valid());
  const auto key = uint64_t(elements);
  storage.sharing_info_by_address_id.add(key, {elements, file.sharing_info});
  storage.size_by_address_id.add(key, 16);
  assert(valid());
  image.recalc_after_undo_push = ID_RECALC_SOURCE;
  assert(!valid());
  image.recalc_after_undo_push = 0;
  storage.size_by_address_id.add_overwrite(key, 15);
  assert(!valid());
  storage.size_by_address_id.add_overwrite(key, 16);
  storage.sharing_info_by_address_id.add_overwrite(key, {elements, nullptr});
  assert(!valid());

  /* Omit only an intact raw payload borrowed from the pinned target.
   * Check both ends of the range and the data after it. */
  std::vector<char> payload(undo_encode::run_limit(), 0);
  const size_t bytes = payload.size();
  const uint64_t address = uint64_t(payload.data());
  auto header = block(BLO_CODE_DATA, slots);
  header.resize(size_t(h));
  memcpy(header.data() + 8, &address, 8);
  memcpy(header.data() + (h == 32 ? 16 : 4), &bytes, h == 32 ? 8 : 4);
  auto first = block(ID_IM, image);
  first.insert(first.end(), header.begin(), header.end());
  auto last = block(BLO_CODE_DATA, slots);
  auto end = last;
  Chunk tail{nullptr, 89, last.data(), last.size()}, saved_tail{nullptr, 89, end.data(), end.size()};
  Chunk second{&tail, 89, payload.data() + bytes / 2, bytes / 2};
  Chunk saved_second{&saved_tail, 89, second.buf, second.size};
  Chunk part{&second, 89, payload.data(), bytes / 2};
  Chunk saved_part{&saved_second, 89, part.buf, part.size};
  Chunk live{&part, 89, first.data(), first.size()};
  Chunk stored{&saved_part, 89, first.data(), first.size()};
  auto equal = [&] {
    RunComparison run(ids);
    return run.load({&live, &stored}, h, 0, &target) && run.x == run.y;
  };
  assert(!equal());
  storage.sharing_info_by_address_id.add(address, {payload.data(), file.sharing_info});
  storage.size_by_address_id.add(address, bytes - 1);
  assert(!equal());
  storage.size_by_address_id.add_overwrite(address, bytes);
  assert(equal());
  part.buf = second.buf;
  assert(!equal());
  part.buf = saved_part.buf;
  second.buf = payload.data();
  assert(!equal());
  second.buf = saved_second.buf;
  last.back() ^= 1;
  assert(!equal());
}

static void clean_mesh_checks(int h, auto block)
{
  using namespace blender;
  using namespace undo_tabs;
  Mesh mesh{ID(41, 0, false, ID_ME)};
  UndoOwnerMap owners{7, 7};
  auto &dna = *const_cast<SDNA *>(DNA_sdna_current_get());
  const int type = dna::sdna_struct_id_get<Mesh>();
  static SDNA::Struct layout{0, 0, {}};
  layout = {int(dna.types.size()), 0, {}};
  dna.types.push_back("Mesh");
  dna.types_size.push_back(sizeof(Mesh));
  if (int(dna.structs.size()) <= type) {
    dna.structs.resize(type + 1);
  }
  dna.structs[type] = &layout;
  auto live = block(ID_ME, mesh);
  memcpy(live.data() + (h == 32 ? 4 : 16), &type, 4);
  auto saved = live;
  Chunk a{nullptr, 41, live.data(), live.size()}, b{nullptr, 41, saved.data(), saved.size()};
  auto check = [&](bool adjacent, bool identical) {
    UndoTabReuse reuse;
    reuse.ready = reuse.aligned = true;
    reuse.adjacent = adjacent;
    reuse.live_map = &owners;
    reuse.walk.entries = {{41, &mesh.id}};
    if (!identical) {
      reuse.changed.add(41, {&a, &b});
    }
    undo_tabs_note_equal_runs(reuse);
    return reuse.clean_meshes.contains(41);
  };
  assert(check(true, true) && check(true, false));
  {
    UndoTabReuse reuse;
    reuse.ready = reuse.aligned = reuse.adjacent = true;
    reuse.live_map = &owners;
    std::vector<ID> others(300);
    for (uint32_t i = 0; i < others.size(); ++i) {
      others[i].session_uid = 1000 + i;
      reuse.walk.entries.push_back({1000 + i, &others[i]});
    }
    others[1].recalc_after_undo_push = 1;
    reuse.walk.entries.push_back({41, &mesh.id});
    saved[h + offsetof(Mesh, texspace_flag)] ^= 1;
    reuse.changed.add(41, {&a, &b});
    undo_tabs_prepare_reader_tags(reuse);
    if (reuse.deferred_equal) {
      assert(reuse.equal_ids.is_empty());
    }
    reuse.changed.remove(41);
    undo_tabs_finish_reader_tags(reuse, 7);
    assert(reuse.equal_ids.size() == 299 && !reuse.equal_ids.contains(1001));
    assert(!reuse.clean_meshes.contains(41) && !reuse.equal_ids.contains(41));
    saved[h + offsetof(Mesh, texspace_flag)] ^= 1;
  }
  assert(!check(false, true));
  mesh.id.recalc_after_undo_push = 1;
  assert(!check(true, true));
  mesh.id.recalc_after_undo_push = 0;
  for (auto offset : {offsetof(ID, recalc), offsetof(ID, recalc_up_to_undo_push),
                      offsetof(Mesh, texspace_flag)}) {
    saved[h + offset] ^= 1;
    assert(!check(true, false));
    saved[h + offset] ^= 1;
  }
}
