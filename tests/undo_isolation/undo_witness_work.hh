/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* Included in undo_proof_work.cc for both native BHead layouts. Model two
 * successive reader batches, then unrelated walks over the same meshes. */
{
  constexpr int n = 201;
  struct Data {
    ID *materials[2];
    int index;
  };
  struct Runs {
    std::vector<Mesh> owners;
    std::vector<Data> arrays;
    std::vector<std::vector<char>> bytes;
    std::vector<Chunk> chunks;
    Runs() : owners(n), arrays(n), bytes(n * 2), chunks(n * 2) {}
  } history, restored, target, probe;
  auto encode = [&](Runs &out, Runs &addresses, Chunk *end) {
    for (int i = 0; i < n; ++i) {
      auto &mesh = addresses.owners[i];
      mesh.id = ID(100 + i, 0, false, ID_ME);
      addresses.arrays[i] = {{&mat, nullptr}, 1};
      mesh.mat = addresses.arrays[i].materials;
      out.bytes[i * 2] = block(ID_ME, mesh);
      out.bytes[i * 2 + 1] = block(BLO_CODE_DATA, addresses.arrays[i]);
      for (int j : {2 * i, 2 * i + 1}) {
        out.chunks[j] = {j + 1 < n * 2 ? &out.chunks[j + 1] : end,
                         mesh.id.session_uid,
                         out.bytes[j].data(),
                         out.bytes[j].size()};
      }
    }
  };
  encode(history, history, nullptr);
  encode(target, history, &footer);
  encode(probe, restored, &tail);
  encode(restored, restored, nullptr);
  // The active graph runs between the reader capture and the first live proof.
  for (int i = 0; i < n; ++i) {
    probe.bytes[i * 2][h + offsetof(Mesh, texspace_flag)] |= ME_TEXSPACE_FLAG_AUTO_EVALUATED;
  }
  restored.chunks[399].next = nullptr;
  bindings.scene = 7;
  auto capture = [&](int first, size_t size) {
    auto pin = std::make_shared<MemFile>();
    pin->size = size;
    pin->chunks.head = &restored.chunks[first * 2];
    bindings.merge(pin, first ? 1 : 200);
    return std::weak_ptr<MemFile>(pin);
  };
  auto original = capture(0, 4096);
  Chunk prefix = g;
  prefix.next = target.chunks.data();
  l.next = probe.chunks.data();
  MemFile prior{{history.chunks.data()}}, destination{{&prefix}};
  auto walk = [&]() {
    reuse = {};
    reuse.live_map = reuse.source_map = &map;
    reuse.dictionary = &prior;
    reuse.to = &destination;
    for (Mesh &mesh : restored.owners) {
      reuse.walk.entries.push_back({mesh.id.session_uid, &mesh.id});
    }
    undo_tabs_capture_live(&main);
    assert(reuse.ready && reuse.membership && !reuse.membership->rebound);
  };
  walk();
  assert(reuse.witnessed.size() == 200);
  bindings.retain(reuse.witnessed, reuse.leaf_only);
  auto later = capture(200, 64);
  for (int i = 0; i < 20; ++i) {
    walk();
    assert(reuse.witnessed.size() == n);
    bindings.retain(reuse.witnessed, reuse.leaf_only);
    assert(!original.expired() && !later.expired());
  }
  auto &flag = probe.bytes[0][h + offsetof(Mesh, texspace_flag)];
  flag ^= ME_TEXSPACE_FLAG_AUTO;
  walk();
  assert(!reuse.witnessed.contains(100));
  flag ^= ME_TEXSPACE_FLAG_AUTO;
  // Silent edit (including cancellation after a partial write), changed
  // destination, or a foreign owner must all break the proof.
  for (auto *runs : {&probe, &target}) {
    for (size_t offset : {offsetof(Data, materials), offsetof(Data, index)}) {
      auto &byte = runs->bytes[3][h + offset];
      byte ^= 1;
      walk();
      assert(reuse.witnessed.size() == 200 && !reuse.witnessed.contains(101));
      byte ^= 1;
    }
  }
  UndoOwnerMap foreign;
  foreign.owner = 8;
  g_partial.step_owners = &foreign;
  walk();
  assert(reuse.witnessed.is_empty());
  g_partial.step_owners = &map;
  // Replacement and eviction release pins for the entire older batch.
  bindings.after.remove(300);
  assert(later.expired() && !original.expired());
  auto large = capture(200, 8u << 20);
  assert(original.expired() && bindings.after.size() == 1);
  bindings = {};
  assert(large.expired());
}
/* A layered original changed allocation on the previous read. A selection
 * delta belongs to the swap, but an actual channel or private edit must not. */
{
  Object prior{ID(65)}, current{ID(65)};
  auto history_bytes = block(ID_OB, prior);
  auto destination_bytes = history_bytes;
  destination_bytes[h + offsetof(Object, flag)] ^= OB_SELECT;
  auto captured = block(ID_OB, current), encoded = captured;
  Chunk history{nullptr, 65, history_bytes.data(), history_bytes.size()};
  Chunk destination{nullptr, 65, destination_bytes.data(), destination_bytes.size()};
  Chunk post{nullptr, 65, captured.data(), captured.size()};
  Chunk fresh{nullptr, 65, encoded.data(), encoded.size()};
  MemFile previous{{&history}}, next{{&destination}}, probe{{&fresh}};
  bindings.scene = 7;
  auto file = std::make_shared<MemFile>();
  file->chunks.head = &post;
  bindings.merge(file, 1);
  auto compare = [&]() {
    reuse = {};
    reuse.adjacent = true;
    reuse.dictionary = &previous;
    reuse.from = &probe;
    reuse.to = &next;
    reuse.source_map = reuse.live_map = &map;
    reuse.walk.entries.push_back({65, &current.id});
    reuse.membership = std::make_unique<UndoTabReuse::Membership>();
    assert(reuse.membership->a.build(&fresh) && reuse.membership->b.build(&destination));
    reuse.changed.add(65, {&fresh, &destination});
    compare_restored(reuse);
    return reuse.paired_layers.contains(65);
  };
  assert(compare() && reuse.witnessed.is_empty() && reuse.history_identical.is_empty());
  encoded[h + offsetof(Object, loc)] ^= 1;
  assert(!compare());
  encoded[h + offsetof(Object, loc)] ^= 1;
  Chunk private_edit{nullptr, 65, "x", 1};
  fresh.next = &private_edit;
  assert(!compare());
  fresh.next = nullptr;
  destination.buf = history.buf;
  assert(!compare() && reuse.witnessed.contains(65) && reuse.history_identical.contains(65));
  bindings = {};
  reuse = {};
}
