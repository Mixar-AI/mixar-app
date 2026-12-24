/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* Join the live encoder boundary, the witness proof and the actual reader
 * decision. Each owner and its private slot array move independently. */
namespace blender {
constexpr int BLO_CODE_GLOB = 26, ID_LINK_PLACEHOLDER = 27;
constexpr int ME_TEXSPACE_FLAG_AUTO = 1, ME_TEXSPACE_FLAG_AUTO_EVALUATED = 2;
constexpr int PTCACHE_SIMULATION_VALID = 4;
struct FileGlobal {
  char colorspace_scene_linear_name[64]{};
  float colorspace_scene_linear_to_xyz[3][3]{};
  void *curscene{}, *cur_view_layer{};
  int globalf{}, fileflags{};
};
bool BLO_undo_capture_live(
    Main *main, const MemFile *, MemFile *out, Vector<MemFileChunk> &, const Vector<ID *> &,
    const Vector<ID *> &)
{
  *out = main->file;
  return true;
}
bool struct_is_id(int type)
{
  return type == 2;
}
namespace undo_tabs {
const std::vector<int> &pointer_offsets(int, bool = false)
{
  static std::vector<int> offsets{offsetof(Mesh, mat)};
  return offsets;
}
}  // namespace undo_tabs
const IDTypeInfo *BKE_idtype_get_info_from_idcode(short code)
{
  static IDTypeInfo mesh{sizeof(Mesh)}, object{sizeof(Object)};
  return code == ID_ME ? &mesh : &object;
}
int DNA_struct_find_index_without_alias(const SDNA *dna, const std::string &name)
{
  return DNA_struct_find_index_without_alias(dna, name.c_str());
}
#define STREQ(x, y) (!strcmp(x, y))
#include "undo_tabs_proof.hh"
#undef STREQ
}  // namespace blender

static void recreate_checks(int n, bool duplicate = false)
{
  using namespace undo_tabs;
  Main main;
  g_partial = {};
  UndoOwnerMap map;
  map.owner = map.single_scene = g_partial.tab;
  g_partial.step_owners = &map;
  auto &dna = *const_cast<SDNA *>(DNA_sdna_current_get());
  static SDNA::Struct mesh_layout{0, 0, {}};
  static SDNA::Struct attribute_layout{1, 0, {}}, array_layout{2, 0, {}};
  dna.structs.resize(sizeof(AttributeArray) + 1);
  dna.structs[sizeof(Attribute)] = &attribute_layout;
  dna.structs[sizeof(AttributeArray)] = &array_layout;
  dna.structs[2] = &mesh_layout;
  dna.types = {"Mesh", "Attribute", "AttributeArray"};
  dna.types_size = {int(sizeof(Mesh)), int(sizeof(Attribute)), int(sizeof(AttributeArray))};
  Material paint;
  auto mat = encode_id(paint), prior_mat = mat;
  Material old_paint;
  const uint64_t old_paint_key = uint64_t(&old_paint);
  memcpy(prior_mat.data() + 8, &old_paint_key, 8);
  FileGlobal fg;
  auto global = encode(fg);
  int code = BLO_CODE_GLOB;
  memcpy(global.data(), &code, 4);
  Mesh old_mesh;
  std::vector<Mesh> meshes(n);
  std::vector<Material *> slots(n, &paint), old_slots(n, &paint);
  std::vector<std::vector<char>> history(n), post(n), probe(n);
  std::vector<Chunk> saved(n), capture(n), live(n);
  Chunk footer{nullptr, 0, "DNA1", 4}, tail = footer;
  Chunk material{&footer, paint.id.session_uid, mat.data(), mat.size()}, current = material;
  material.buf = prior_mat.data();
  current.next = &tail;
  footer.prev = &material;
  tail.prev = &current;
  Object changed{ID(99)};
  auto before = encode_id(changed);
  changed.loc[0] = 9;
  auto after = encode_id(changed);
  Chunk first{saved.data(), 99, before.data(), before.size()}, second = first;
  second.buf = after.data();
  Chunk a{&first, 0, global.data(), global.size()}, b = a;
  b.next = &second;
  MemFile endpoints[] = {{{&a}}, {{&b}}};
  Chunk edited{live.data(), 99, after.data(), after.size()};
  Chunk prefix{&edited, 0, global.data(), global.size()};
  main.file.chunks.head = &prefix;
  std::vector<Mesh> sources(n);
  std::vector<std::string> prior_names(n, "position");
  std::vector<std::vector<char>> originals(n);
  std::vector<Chunk> original_saved(n), original_live(n);
  std::vector<ImplicitSharingInfo> owners(n);
  std::vector<std::vector<char>> full(n);
  Storage storage;
  auto data_block = [](auto &run, auto block) {
    int data_code = BLO_CODE_DATA;
    memcpy(block.data(), &data_code, 4);
    run.insert(run.end(), block.begin(), block.end());
  };
  constexpr size_t slot_at = 32 + sizeof(Mesh) + 32;
  bindings = {};
  bindings.scene = g_partial.tab;
  bindings.start_reader();
  Set<uint32_t> recreated;
  for (int i = 0; i < n; ++i) {
    Mesh &mesh = meshes[i];
    mesh.id.session_uid = 100 + i;
    mesh.mat = &slots[i];
    mesh.totcol = 1;
    auto &out = post[i];
    out = encode_id(mesh);
    int type = 2;
    memcpy(out.data() + 4, &type, 4);
    auto array = encode(slots[i]);
    code = BLO_CODE_DATA;
    memcpy(array.data(), &code, 4);
    out.insert(out.end(), array.begin(), array.end());
    full[i] = out;
    if (duplicate) {
      /* The source pins positions first in a full file. A capture of just the
       * restored copies pins them itself, so it omits the inline DATA. */
      Mesh &source = sources[i];
      source.points.push_back({1, 2, 3});
      source.id.session_uid = 100 + n + i;
      auto &points = source.points[0];
      storage.sharing_info_by_address_id.add(uint64_t(&points), {&points, &owners[i]});
      storage.size_by_address_id.add(uint64_t(&points), sizeof(points));
      source.attribute_storage.array = mesh.attribute_storage.array = {&points, 1, {&owners[i]}};
      AttributeArray array{&points, &owners[i], 1};
      auto attr = [&](auto &run, const char *name, bool inline_data) {
        uint32_t owner;
        memcpy(&owner, run.data() + 32 + offsetof(ID, session_uid), 4);
        const uint64_t generated = uint64_t(owner) << 20;
        Attribute dna_attr{name, 0, &array};
        auto attributes = typed(dna_attr);
        memcpy(attributes.data() + 8, &generated, 8);
        data_block(run, attributes);
        char label[] = "position";
        auto bytes = encode(label);
        memcpy(bytes.data() + 8, &name, 8);
        data_block(run, bytes);
        if (inline_data) {
          data_block(run, encode(points));
        }
        data_block(run, typed(array));
      };
      auto &original = originals[i];
      original = encode_id(source);
      attr(original, source.attribute_storage.name().c_str(), false);
      original_saved[i] = {i + 1 == n ? saved.data() : &original_saved[i + 1],
                           source.id.session_uid, original.data(), original.size()};
      original_live[i] = original_saved[i];
      original_live[i].next = i + 1 == n ? live.data() : &original_live[i + 1];
      attr(out, mesh.attribute_storage.name().c_str(), false);
      attr(full[i], mesh.attribute_storage.name().c_str(), true);
      history[i] = std::vector<char>(out.begin(), out.begin() + slot_at + 8);
      attr(history[i], prior_names[i].c_str(), true);
      // The reader bound the temporary string, not the attribute's final storage.
      BKE_undo_tabs_record_data_address(
          mesh.id.session_uid, uint64_t(prior_names[i].c_str()), 4);
    }
    else {
      history[i] = out;
    }
    // The next allocation recycles another owner's numeric address.
    const uint64_t key = n == 1 ? uint64_t(&old_mesh) : uint64_t(&meshes[(i + 1) % n]);
    const uint64_t data = uint64_t(&old_slots[i]);
    memcpy(history[i].data() + 8, &key, 8);
    memcpy(history[i].data() + 32 + offsetof(Mesh, mat), &data, 8);
    memcpy(history[i].data() + 32 + sizeof(Mesh) + 8, &data, 8);
    memcpy(history[i].data() + slot_at, &old_paint_key, 8);
    history[i][32 + offsetof(Mesh, texspace_flag)] |= ME_TEXSPACE_FLAG_AUTO_EVALUATED;
    recreated.add(mesh.id.session_uid);
    BKE_undo_tabs_record_data_address(mesh.id.session_uid, data, uint64_t(mesh.mat));
    saved[i] = {i + 1 == n ? &material : &saved[i + 1], mesh.id.session_uid,
                history[i].data(), history[i].size()};
    capture[i] = {i + 1 == n ? nullptr : &capture[i + 1], mesh.id.session_uid,
                  out.data(), out.size()};
  }
  bindings.finish_reader(true, recreated);
  assert(bindings.count == n * (duplicate ? 2 : 1));
  bindings.start_reader();
  BKE_undo_tabs_record_data_address(100, uint64_t(&old_slots[0]), 4);
  bindings.finish_reader(false, recreated);
  assert(bindings.matches(100, uint64_t(&old_slots[0]), uint64_t(&slots[0])));
  auto file = std::make_shared<MemFile>();
  file->chunks.head = capture.data();
  if (duplicate) {
    first.next = second.next = original_saved.data();
    edited.next = original_live.data();
    file->shared_storage = main.file.shared_storage = &storage;
    endpoints[0].shared_storage = endpoints[1].shared_storage = &storage;
  }
  bindings.merge(file, n);
  assert(bindings.after.is_empty() == (n > 2048));
  auto walk = [&](int step, bool silent, bool replaced_material = false, int corrupt = 0) {
    auto &reuse = g_partial.reuse;
    reuse = {};
    reuse.live_map = reuse.source_map = &map;
    const int from = step % 2;
    reuse.dictionary = &endpoints[from];
    reuse.to = &endpoints[1 - from];
    changed.loc[0] = from ? 9 : 0;
    auto active = encode_id(changed);
    edited.buf = active.data();
    reuse.walk.entries.push_back({99, &changed.id});
    if (duplicate) {
      for (Mesh &source : sources) {
        reuse.walk.entries.push_back({source.id.session_uid, &source.id});
      }
    }
    for (int i = 0; i < n; ++i) {
      Mesh &mesh = meshes[i];
      probe[i] = full[i];
      if (i == 0 && corrupt) {
        const size_t name = slot_at + 8 + 32 + sizeof(Attribute) + 32;
        probe[i][corrupt == 1 ? name : name + 9 + 32] ^= 1;
      }
      probe[i][32 + offsetof(Mesh, texspace_flag)] |= ME_TEXSPACE_FLAG_AUTO_EVALUATED;
      if (!i && silent) {
        slots[i] = nullptr;
        memset(probe[i].data() + slot_at, 0, 8);
      }
      live[i] = {i + 1 == n ? &current : &live[i + 1], mesh.id.session_uid,
                 probe[i].data(), probe[i].size()};
      reuse.walk.entries.push_back({mesh.id.session_uid, &mesh.id});
    }
    BKE_undo_tabs_verify_live(&main);
    assert(reuse.ready && reuse.membership && reuse.membership->rebound == (n > 1));
    bool tags_only = false;
    int reads = !BKE_undo_tabs_partial_try_reuse(changed.id, changed.id, tags_only);
    assert(reads == 1);
    for (Mesh &mesh : meshes) {
      bool metadata = false;
      reads += !BKE_undo_tabs_partial_try_reuse(mesh.id, mesh.id, metadata);
    }
    if (duplicate) {
      for (Mesh &source : sources) {
        assert(BKE_undo_tabs_partial_try_reuse(source.id, source.id, tags_only));
      }
    }
    assert(reads == 1 + int(silent || replaced_material || corrupt));
    assert(reuse.reused == n * (duplicate ? 2 : 1) + 1 - reads);
    bindings.retain(reuse.witnessed, reuse.leaf_only);
    bindings.start_reader();
    Set<uint32_t> replaced;
    replaced.add(99);
    bindings.finish_reader(true, replaced);
  };
  for (int step = 0; step < 12; ++step) {
    walk(step, false);
  }
  if (n == 1) {
    // Same numeric material key in the target, different UID.
    material.id_session_uid++;
    memcpy(prior_mat.data() + 32 + offsetof(ID, session_uid), &material.id_session_uid, 4);
    walk(12, false, true);
    material.id_session_uid--;
    memcpy(prior_mat.data() + 32 + offsetof(ID, session_uid), &material.id_session_uid, 4);
  }
  if (duplicate && n == 1) {
    walk(12, false, false, 1);
    walk(13, false, false, 2);
  }
  walk(12, true);
  bindings.start_reader();
  bindings.finish_reader(true, recreated);
  assert(!bindings.count && bindings.entries.is_empty());
  bindings = {};
  g_partial = {};
}
