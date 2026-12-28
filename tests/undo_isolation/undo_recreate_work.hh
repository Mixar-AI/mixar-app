/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* Join the live encoder boundary, the witness proof and the actual reader
 * decision. Each owner and its private slot array move independently. */
namespace blender {
constexpr int BLO_CODE_GLOB = 26, ID_LINK_PLACEHOLDER = 27;
constexpr int CU_TEXSPACE_FLAG_AUTO = 1, CU_TEXSPACE_FLAG_AUTO_EVALUATED = 2;
struct Curve { ID id; char texspace_flag; };
constexpr int ME_TEXSPACE_FLAG_AUTO = 1, ME_TEXSPACE_FLAG_AUTO_EVALUATED = 2;
constexpr int PTCACHE_SIMULATION_VALID = 4;
struct FileGlobal {
  char colorspace_scene_linear_name[64]{};
  float colorspace_scene_linear_to_xyz[3][3]{};
  void *curscreen{}, *curscene{}, *cur_view_layer{};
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
  return type == 2 || type == int(sizeof(Object)) || type == int(sizeof(Scene)) ||
         type == int(sizeof(Collection));
}
namespace undo_tabs {
const std::vector<int> &pointer_offsets(int type, bool links = false)
{
  static const std::vector<int> weak{offsetof(ID, library_weak_reference)}, none;
  if (type == int(sizeof(Object))) {
    return links ? none : weak;
  }
  if (type == int(sizeof(Collection))) {
    static const std::vector<int> collection{offsetof(ID, library_weak_reference),
                                             offsetof(Collection, gobject),
                                             offsetof(Collection, gobject) + 8};
    return links ? none : collection;
  }
  if (type == int(sizeof(Scene))) {
    static const std::vector<int> views{offsetof(Scene, ed),
                                        offsetof(Scene, r) + offsetof(RenderData, views),
                                        offsetof(Scene, r) + offsetof(RenderData, views) + 8};
    return links ? none : views;
  }
  if (type == 6) {
    return none;
  }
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
    undo_tabs_capture_live(&main);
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

/* A changed property subtree and a relocated render list have independent
 * proofs. A changed view payload still requires native linking. */
static void layout_checks()
{
  using namespace undo_tabs;
  Main main;
  Scene scene{};
  Scene::Master master;
  ViewLayer layer;
  scene.view_layers = {&layer, &layer + 1};
  scene.master_collection = &master;
  main.scenes = {&scene, &scene + 1};
  graph = {&main, true};
  auto &dna = *const_cast<SDNA *>(DNA_sdna_current_get());
  SDNA previous = dna;
  SDNA::Struct sc{0, 0, {}}, vl{1, 0, {}};
  dna.structs.resize(sizeof(Scene) + 1);
  dna.structs[sizeof(Scene)] = &sc;
  dna.structs[6] = &vl;
  dna.types = {"Scene", "ViewLayer"};
  dna.types_size = {int(sizeof(Scene)), int(sizeof(ViewLayer))};
  IDProperty root;
  root.type = IDP_GROUP;
  int old = 4, view = 4;
  strcpy(scene.id.name, "SCScene");
  auto encode_scene = [&](int &v, IDProperty *prop, bool render = true) {
    if (render) {
      scene.r.views = {&v, &v};
    }
    else {
      scene.r.views = {};
      scene.ed = &v;
    }
    scene.id.properties = prop;
    auto bytes = typed(scene);
    memcpy(bytes.data(), &scene.id.type, 4);
    auto append = [&](auto &value, int type) {
      auto data = encode(value);
      int code = BLO_CODE_DATA;
      memcpy(data.data(), &code, 4);
      memcpy(data.data() + 4, &type, 4);
      bytes.insert(bytes.end(), data.begin(), data.end());
    };
    if (prop) {
      append(*prop, sizeof(IDProperty));
    }
    append(v, 0);
    append(layer, 6);
    return bytes;
  };
  auto saved = encode_scene(old, nullptr), live = encode_scene(view, &root);
  Chunk a{nullptr, 69, live.data(), live.size()}, b{nullptr, 69, saved.data(), saved.size()};
  MemFile current{{&a}}, target{{&b}};
  UndoOwnerMap owners{69};
  g_partial = {};
  UndoTabReuse reuse;
  reuse.ready = reuse.aligned = true;
  reuse.from = &current;
  reuse.to = &target;
  reuse.live_map = &owners;
  reuse.walk.entries.push_back({69, &scene.id});
  reuse.changed.add(69, {&a, &b});
  for (bool same : {true, false}) {
    TransformPlan plan;
    assert((plan_translation(main, reuse, plan) == nullptr) == same);
    assert(!plan.render.changed && scene.r.views.first() == &view && scene.id.properties == &root);
    saved[32 + sizeof(Scene) + 32] ^= 1;
  }
  /* Pair private Scene allocations before proving a layer flag edit. */
  layer.flag = VIEW_LAYER_RENDER;
  saved = encode_scene(old, nullptr, false);
  layer.flag = 0;
  live = encode_scene(view, &root, false);
  a.buf = live.data();
  b.buf = saved.data();
  for (bool same : {true, false}) {
    TransformPlan plan;
    const char *why = plan_translation(main, reuse, plan);
    assert(same ? !why && plan.selection.render.size() == 1 :
                  why && strstr(why, " id=SCScene"));
    assert(scene.ed == &view && !layer.flag);
    saved[32 + sizeof(Scene) + 32] ^= 1;
  }
  /* The weak reference precedes ID properties, membership follows them.
   * Both allocations can move across a change in the property layout. */
  Collection group{};
  group.id.type = ID_GR;
  strcpy(group.id.name, "GRGroup");
  SDNA::Struct gr{2, 0, {}};
  dna.structs[sizeof(Collection)] = &gr;
  dna.types.push_back("Collection");
  dna.types_size.push_back(sizeof(Collection));
  int prior = 3, member = 3, old_path = 8, path = 8;
  auto encode_group = [&](int &item, int &weak, IDProperty *prop) {
    group.gobject = {&item, &item};
    group.id.library_weak_reference = &weak;
    group.id.properties = prop;
    auto bytes = typed(group);
    memcpy(bytes.data(), &group.id.type, 4);
    auto append = [&](auto &value) {
      auto data = encode(value);
      int code = BLO_CODE_DATA;
      memcpy(data.data(), &code, 4);
      bytes.insert(bytes.end(), data.begin(), data.end());
    };
    append(weak);
    if (prop) {
      append(*prop);
    }
    append(item);
    return bytes;
  };
  auto before = encode_group(prior, old_path, nullptr);
  auto now = encode_group(member, path, &root);
  Chunk src{nullptr, 2, now.data(), now.size()}, dst{nullptr, 2, before.data(), before.size()};
  reuse.changed = {};
  reuse.changed.add(2, {&src, &dst});
  reuse.walk.entries.push_back({2, &group.id});
  TransformPlan patch;
  assert(!plan_translation(main, reuse, patch) && !patch.cursor_only);
  assert(patch.properties.patches.size() == 1 && patch.recalc.size() == 1);
  for (size_t offset : {32 + sizeof(Collection) + 32, before.size() - 1}) {
    before[offset] ^= 1;
    TransformPlan rejected;
    const char *why = plan_translation(main, reuse, rejected);
    assert(why && !strncmp(why, "DATA byte ", 10) && strstr(why, " id=GRGroup"));
    before[offset] ^= 1;
  }
  assert(group.gobject.first() == &member && group.id.library_weak_reference == &path);
  dna = std::move(previous);
}

/* Queued evaluation may keep a pointer to a nested numeric leaf. Its
 * allocation and the pending graph entries must survive publication. */
static void queued_property_checks()
{
  using namespace undo_tabs;
  Main main;
  Scene scene{};
  Scene::Master master;
  ViewLayer layers[2];
  scene.view_layers = {layers, layers + 2};
  scene.master_collection = &master;
  main.scenes = {&scene, &scene + 1};
  Object owner{ID(45)};
  IDProperty root, settings, amount;
  owner.id.properties = &root;
  root.type = settings.type = IDP_GROUP;
  root.data.group = {&settings, &settings + 1};
  settings.data.group = {&amount, &amount + 1};
  strcpy(settings.name, "settings");
  strcpy(amount.name, "amount");
  amount.type = IDP_DOUBLE;
  auto encode_object = [&](double value) {
    memcpy(&amount.data.val, &value, sizeof(value));
    auto data = encode_id(owner);
    for (auto *prop : {&root, &settings, &amount}) {
      auto item = typed(*prop);
      data.insert(data.end(), item.begin(), item.end());
    }
    return data;
  };
  auto sc = encode_id(scene), saved = encode_object(3.0), live = encode_object(6.0);
  Chunk a{nullptr, 45, live.data(), live.size()}, b{nullptr, 45, saved.data(), saved.size()};
  Chunk x{&a, 69, sc.data(), sc.size()}, y{&b, 69, sc.data(), sc.size()};
  MemFile current{{&x}}, target{{&y}};
  UndoOwnerMap owners{69};
  g_partial = {};
  UndoTabReuse reuse;
  reuse.ready = reuse.aligned = true;
  reuse.from = &current;
  reuse.to = &target;
  reuse.live_map = &owners;
  reuse.context_layer = layers;
  reuse.walk.entries.push_back({69, &scene.id});
  reuse.walk.entries.push_back({45, &owner.id});
  reuse.changed.add(45, {&a, &b});
  graph = {&main, true};
  hidden_graph = {&main, false};
  TransformPlan plan;
  assert(!plan_translation(main, reuse, plan) && plan.stable_rows());
  assert(plan.properties.patches.size() == 1);
  plan.properties.patches.front()->publish(true);
  double value;
  memcpy(&value, &amount.data.val, sizeof(value));
  assert(value == 3.0 && owner.id.properties == &root && !hidden_graph.ready);
  hidden_graph = {};
}
