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
    BKE_undo_tabs_verify_live(&main);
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
