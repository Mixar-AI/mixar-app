/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "undo_work_scene.hh"

namespace blender {
struct AttributeArray {
  void *data;
  const void *sharing_info;
  int64_t size;
  bool is_single = false;
};
struct ImagePackedFile {
  PackedFile *packedfile = nullptr;
};
struct Image {
  ID id{73, 0, false, ID_IM};
  char filepath[8] = {};
  int anims = 0;
  Items<ImagePackedFile> packedfiles, autosave_packedfiles;
  void *runtime = nullptr;
};
struct Main {
  void *relations = nullptr;
  Items<Scene> scenes;
  std::vector<ID *> ids;
  Items<Library> libraries{};
  MemFile file{};
};
struct Depsgraph {
  Main *main = nullptr;
  bool ready = true;
} graph, hidden_graph;
bool BKE_view_layer_is_synced(ViewLayer &)
{
  return true;
}
Depsgraph *BKE_scene_get_depsgraph(Scene *scene, ViewLayer *layer)
{
  return layer == scene->view_layers.first() ? &graph : hidden_graph.main ? &hidden_graph : nullptr;
}
Main *DEG_get_bmain(Depsgraph *g)
{
  return g->main;
}
Scene *DEG_get_input_scene(Depsgraph *g)
{
  return g->main->scenes.first();
}
ViewLayer *DEG_get_input_view_layer(Depsgraph *g)
{
  return DEG_get_input_scene(g)->view_layers.first() + int(g == &hidden_graph);
}
bool DEG_is_evaluating(Depsgraph *)
{
  return false;
}
bool relations_pending = false;
bool DEG_relations_pending(const Depsgraph *) { return relations_pending; }
bool DEG_is_fully_evaluated(Depsgraph *g)
{
  return g->ready;
}
void BKE_main_collections_object_cache_free(Main *) {}
int relation_updates = 0, owner_updates = 0;
void DEG_relations_tag_update(Main *)
{
  ++relation_updates;
}
void BKE_undo_tabs_live_owners_note(Main *)
{
  ++owner_updates;
}
void DEG_graph_time_tag_update(Depsgraph *) {}
#include "undo_value_stubs.hh"
struct IDTypeInfo {
  size_t struct_size;
  int flags = 0;
};
const IDTypeInfo *BKE_idtype_get_info_from_id(ID *id)
{
  static IDTypeInfo info;
  info.struct_size = id->type == ID_OB  ? sizeof(Object) :
                     id->type == ID_SCE ? sizeof(Scene) :
                     id->type == ID_ME  ? sizeof(Mesh) :
                     id->type == ID_GR  ? sizeof(Collection) : sizeof(Image);
  return &info;
}
template<typename T> T id_cast(ID *id)
{
  return reinterpret_cast<T>(id);
}
struct {
  const UndoOwnerMap *step_owners = nullptr;
  Set<uint32_t> restore;
  UndoTabReuse reuse;
  struct { void hold(ID &) {} } mesh_caches;
  MemFile probe{};
  Vector<MemFileChunk> headers;
  uint32_t tab = 69;
} g_partial;
#include "undo_decision_stub.hh"
struct {
  struct Attribution {
    int serial;
    uint32_t tab;
    const char *name;
  };
  void record(uint32_t, Attribution) {}
} g_walk_restored;
enum {
  ID_RECALC_NTREE_OUTPUT = 64, ID_RECALC_ANIMATION = 128, ID_RECALC_BASE_FLAGS = 256,
  ID_CU_LEGACY = 101, ID_CV, ID_LT, ID_MB, ID_PT, ID_VO, ID_GP, ID_TE, ID_AC,
  ID_RECALC_SHADING = 32,
  ID_RECALC_GEOMETRY = 16,
  ID_RECALC_PARAMETERS = 8,
  ID_RECALC_TRANSFORM = 1,
  ID_RECALC_SYNC_TO_EVAL = 2,
  ID_RECALC_SELECT = 4
};
void BKE_scene_set_background(Main *, Scene *) {}
static int tags = 0;
void DEG_id_tag_update_ex(Main *, ID *id, unsigned flags)
{
  tags++;
  id->recalc_after_undo_push |= flags;
}
void BKE_undo_tabs_partial_decoded(UndoStep *, bool ok)
{
  assert(ok);
}
#define FOREACH_MAIN_ID_BEGIN(main, id) \
  for (ID *entry : (main)->ids) \
    if (((id) = entry))
#define FOREACH_MAIN_ID_END
}  // namespace blender

#include "undo_property_stubs.hh"
namespace blender {
Base *BKE_view_layer_base_find(ViewLayer *layer, Object *ob)
{
  if (layer->list)
    for (Base &base : *layer->list) if (base.object == ob) return &base;
  return nullptr;
}
struct DEGBaseChanges {
  DEGBaseChanges(ID *, ViewLayer *, const Vector<Base *> &, unsigned) {}
  bool transform_restore = false, complete_restore = false;
};
}
#include "undo_tabs_transform.hh"

#include "undo_reader_stubs.hh"
using namespace blender;
template<typename T> std::vector<char> encode(const T &value)
{
  std::vector<char> bytes(32 + sizeof(T));
  uint64_t ptr = uint64_t(&value), len = sizeof(value), nr = 1;
  memcpy(bytes.data() + 8, &ptr, 8);
  memcpy(bytes.data() + 16, &len, 8);
  memcpy(bytes.data() + 24, &nr, 8);
  memcpy(bytes.data() + 32, &value, sizeof(value));
  return bytes;
}
template<typename T> std::vector<char> encode_id(const T &value)
{
  auto bytes = encode(value);
  memcpy(bytes.data(), &value.id.type, 4);
  return bytes;
}
#include "undo_value_work.hh"
#include "undo_structure_work.hh"
#include "undo_recreate_work.hh"
#include "undo_library_transform.hh"
static void property_checks()
{
  using namespace undo_tabs;
  Scene scene;
  ViewLayer layer;
  scene.view_layers = {&layer, &layer + 1};
  auto old = encode_id(scene);
  IDProperty root, list, item;
  root.type = IDP_GROUP;
  root.data.group = {&list, &list + 1};
  root.len = 1;
  strcpy(list.name, "messages");
  list.type = IDP_IDPARRAY;
  list.data.pointer = &item;
  list.len = 1;
  int values[] = {2, 3, 4};
  item.type = IDP_ARRAY;
  item.subtype = IDP_INT;
  item.len = 3;
  item.data.pointer = values;
  IDPropertyUIDataInt ui;
  char label[] = "timer";
  ui.base.description = label;
  item.ui_data = &ui.base;
  scene.id.system_properties = &root;
  auto current = encode_id(scene);
  auto append = [](auto &bytes, const auto &part) {
    bytes.insert(bytes.end(), part.begin(), part.end());
  };
  append(current, encode(root));
  append(current, encode(list));
  append(current, encode(item));
  append(current, encode(values));
  append(current, encode(label));
  append(current, encode(ui));
  const size_t end = current.size();
  auto layer_data = encode(layer);
  layer_data[4] = 6;
  append(current, layer_data);
  append(old, layer_data);
  /* Different chunk boundaries in a large unchanged suffix, split the
   * nested IDProperty and never parse the 8 MiB base region. */
  current.resize(current.size() + 8 * 1024 * 1024);
  old.resize(old.size() + 8 * 1024 * 1024);
  size_t split = 32 + sizeof(Scene) + 32 + sizeof(IDProperty) + 41;
  Chunk first{nullptr, 69, old.data(), old.size()};
  Chunk tail{nullptr, 69, current.data() + split, current.size() - split};
  Chunk second{&tail, 69, current.data(), split};
  auto a = run_chunks(&first), b = run_chunks(&second);
  IdStream sa(a), sb(b);
  PropertySlice x(sa, 32), y(sb, 32);
  assert(x.locate(first.buf + 32, sizeof(Scene)) && x.blocks.empty());
  assert(y.locate(second.buf + 32, sizeof(Scene)) && y.blocks.size() == 6);
  assert(y.end == int64_t(end));
  auto copy = current;
  Chunk snapshot{nullptr, 69, copy.data(), copy.size()};
  auto saved_parts = run_chunks(&snapshot);
  IdStream frozen(saved_parts);
  PropertySlice z(frozen, 32);
  assert(z.locate(snapshot.buf + 32, sizeof(Scene)) && y.equals(z) && !x.equals(y));
  for (auto pos : {y.blocks[3].data_at, y.blocks[4].data_at}) {
    current[pos] ^= 1;
    assert(!y.equals(z));  // Both a nested array and its UI payload.
    current[pos] ^= 1;
  }
  StrippedRun l, r;
  PropertyPlan plan;
  bool edit = false;
  assert(!plan_layers(scene, x, y, l, r, plan, edit) && !edit);
  assert(strip_pair(x, y, sizeof(Scene), l, r));
  SelectionPlan selection;
  assert(!prove_selection(scene, {l.link(), r.link()}, selection));
  assert(!selection.changed() && visits == 0);
  current[32 + sizeof(Scene) + 8] ^= 1;
  PropertySlice invalid(sb, 32);
  assert(!invalid.locate(second.buf + 32, sizeof(Scene)));

  /* Legacy arrays of pointers to groups need an extra element fixup,
   * distinct from inline IDP arrays. */
  IDProperty sub;
  sub.type = IDP_GROUP;
  IDProperty *groups[] = {&sub};
  list.type = IDP_ARRAY;
  list.subtype = IDP_GROUP;
  list.data.pointer = groups;
  auto legacy = encode_id(scene);
  append(legacy, encode(root));
  append(legacy, encode(list));
  append(legacy, encode(groups));
  append(legacy, encode(sub));
  Chunk wrapped{nullptr, 69, legacy.data(), legacy.size()};
  auto parts = run_chunks(&wrapped);
  IdStream data(parts);
  PropertySlice group_slice(data, 32);
  assert(group_slice.locate(wrapped.buf + 32, sizeof(Scene)));
  assert(group_slice.blocks.size() == 4 && group_slice.blocks[2].group_count == 1);

  IDProperty edge, changed;
  edge.type = IDP_ID;
  edge.data.pointer = &scene.id;
  changed = edge;
  changed.data.pointer = &layer;
  assert(!plan.check(&edge, &changed, "messages[1].camera"));
  assert(plan.detail == "messages[1].camera ID link");
  Main main;
  main.ids = {&scene.id};
  MemFile file{{&first}};
  PropertyPlan matched;
  assert(matched.check(&edge, &edge, "camera"));
  assert(!matched.validate(main, file));
  assert(matched.check(&edge, &edge, "camera"));
  first.id_session_uid++;
  assert(matched.validate(main, file));
  first.id_session_uid--;
  PropertyPlan animation;
  assert(animation.check(nullptr, &root, ""));
  FCurve curve{"rotation_euler", nullptr};
  curve_for_test = &curve;
  assert(!animation.validate(main, file));
  DriverVar var{};
  var.targets[0].rna_path = "messages[1].progress";
  var.num_targets = 1;
  ChannelDriver driver{{&var, &var + 1}};
  curve.driver = &driver;
  assert(animation.validate(main, file));
  assert(animation.detail.find("messages[1].progress") != std::string::npos);
  curve_for_test = nullptr;

  ToolSettings settings{};
  scene.toolsettings = &settings;
  SDNA dna;
  SDNA::Struct st{0, 2, {{0, 4}, {1, 4}}};
  dna.structs.resize(9);
  dna.structs[8] = &st;
  dna.members.append("mode");
  dna.members.append("*linked");
  dna.members_array_num.resize(2, 1);
  dna.types_size.resize(5);
  dna.types_size[4] = offsetof(ToolSettings, linked);
  WrittenBlock tool{0, 0, 8, uint64_t(&settings), sizeof(settings), 1};
  assert(preserved_tool_value(scene, dna, tool, 0));
  assert(!preserved_tool_value(scene, dna, tool, offsetof(ToolSettings, linked)));
}

int main()
{
  stable_row_checks();
  structure_checks();
  assignment_checks();
  ordered_links_checks();
  value_checks();
  master_checks();
  property_checks();
  reads = 0;
  Main main;
  graph.main = &main;
  Scene tabs[2];
  Scene &scene = tabs[0];
  tabs[1].id.session_uid = 61823; /* excluded by the fixture's owner map */
  Scene::Master master;
  scene.master_collection = &master;
  int editor = 0;
  ToolSettings tool{};
  scene.toolsettings = &tool;
  scene.ed = &editor;
  ViewLayer layer;
  layer.freestyle_config.lines = &tool;
  undo_tabs::test_offsets["ViewLayer"] = {offsetof(ViewLayer, freestyle_config)};
  scene.view_layers = {&layer, &layer + 1};
  main.scenes = {tabs, tabs + 2};
  scene.id.properties = new IDProperty;
  scene.id.properties->type = IDP_GROUP;
  ID immutable{72, 0, true};
  immutable.type = ID_LI;
  Image image;
  /* Deliberately non-readable payload, only sharing identity is accessible. */
  ImplicitSharingInfo pin;
  PackedFile pf{reinterpret_cast<void *>(1), &pin, 1500000000};
  ImagePackedFile part{&pf};
  image.packedfiles = {&part, &part + 1};
  Storage storage;
  storage.sharing_info_by_address_id.add(1, {pf.data, pf.sharing_info});
  storage.size_by_address_id.add(1, pf.size);
  main.ids = {&tabs[1].id, &scene.id, &immutable, &image.id};
  constexpr int n = 30000;
  std::vector<Object> objects;
  objects.reserve(n);
  std::vector<std::vector<char>> buffers;
  std::vector<Chunk> chunks;
  auto append = [&](uint32_t uid, std::vector<char> bytes) {
    buffers.push_back(std::move(bytes));
    auto &data = buffers.back();
    chunks.push_back({nullptr, uid, data.data(), data.size()});
  };
  append(69, encode_id(scene));
  auto props = encode(*scene.id.properties);
  auto layer_data = encode(layer);
  layer_data[4] = 6;
  props.insert(props.end(), layer_data.begin(), layer_data.end());
  append(69, std::move(props));
  append(73, encode_id(image));
  append(73, encode(part));
  append(73, encode(pf));
  for (int i = 0; i < n; ++i) {
    Object ob{ID(uint32_t(100 + i))};
    ob.modifier = &image;
    objects.push_back(ob);
    main.ids.push_back(&objects.back().id);
    append(ob.id.session_uid, encode_id(objects.back()));
  }
  auto other = chunks;
  auto moved = buffers;
  auto link = [](auto &items) {
    for (size_t i = 1; i < items.size(); ++i) {
      items[i - 1].next = &items[i];
    }
  };
  link(chunks);
  link(other);
  moved[2][32 + offsetof(ID, recalc_up_to_undo_push)] = 2;
  other[2].buf = moved[2].data();
  const float dest = 9;
  for (int i = 0; i < n; ++i) {
    memcpy(moved[i + 5].data() + 32 + offsetof(Object, loc), &dest, 4);
    other[i + 5].buf = moved[i + 5].data();
  }
  Chunk screen{other.data(), 61823, nullptr, 0};
  MemFile a{{chunks.data()}, &storage}, b{{&screen}, &storage};
  UndoOwnerMap x{69, 0}, y{69, 0};
  UndoStack stack{{{&a, &x}, {&b, &y}, {&b, &y}}};
  auto collect_walk = [&]() {
    assert(g_partial.reuse.walk.entries.empty());
    for (ID *id : main.ids) {
      g_partial.reuse.walk.entries.push_back({id->session_uid, id});
    }
  };
  for (int to : {1, 0, 1, 0}) {
    auto &reuse = g_partial.reuse;
    reuse = {};
    auto *target = &stack.steps[to];
    stack.mixar_reuse_source = &stack.steps[1 - to];
    reuse.prepare(stack, target, &x, 69, [](const UndoStep *s) { return s->file; });
    assert(!reuse.ready);
    if (reuse.dictionary) {
      reuse.compare_live(*reuse.dictionary, 69);
    }
    assert(reuse.ready && !reuse.membership);
    tags = 0;
    graph.ready = false;
    collect_walk();
    assert(!BKE_undo_tabs_try_translation(&main, target, !to));
    assert(!strcmp("graph pending", target->mixar_declined));
    graph.ready = true;
    scene.id.properties->data.val++;
    layer.system_properties = new IDProperty;
    layer.system_properties->type = IDP_GROUP;
    scene.id.recalc_after_undo_push = ID_RECALC_PARAMETERS | ID_RECALC_GEOMETRY |
                                     ID_RECALC_TRANSFORM;
    scene.r.xsch = 77;
    auto head = encode_id(scene), tail = encode(*scene.id.properties);
    auto layer_bytes = encode(layer);
    layer_bytes[4] = 6;
    auto sys = encode(*layer.system_properties);
    tail.insert(tail.end(), layer_bytes.begin(), layer_bytes.end());
    tail.insert(tail.end(), sys.begin(), sys.end());
    Chunk data{to ? &chunks[2] : &other[2], 69, tail.data(), tail.size()};
    Chunk first{&data, 69, head.data(), head.size()};
    MemFile live{{&first}, &storage};
    reuse = {};
    reuse.prepare(stack, target, &x, 69, [](const UndoStep *s) { return s->file; });
    reuse.compare_live(live, 69);
    assert(reuse.changed.contains(69));
    bool metadata = false;
    assert(!BKE_undo_tabs_partial_try_reuse(scene.id, scene.id, metadata));
    // Unit settings are restored alongside render data, atomically.
    scene.unit = 10;
    memcpy(head.data() + 32 + offsetof(Scene, unit), &scene.unit, sizeof(float));
    head[32 + offsetof(Scene, r) + offsetof(RenderData, scemode)] ^= 2;
    collect_walk();
    assert(!BKE_undo_tabs_try_translation(&main, target, !to));
    assert(!tags && scene.r.xsch == 77 && scene.unit == 10);
    head[32 + offsetof(Scene, r) + offsetof(RenderData, scemode)] ^= 2;
    collect_walk();
    assert(BKE_undo_tabs_try_translation(&main, target, !to));
    layer.freestyle_config.lines = &tool;
    scene.toolsettings = &tool;
    undo_tabs::bindings = {};
    assert(!tabs[1].id.recalc_after_undo_push && !tabs[1].id.properties);
    assert(!layer.system_properties);
    assert(scene.id.properties->data.val == 0 && scene.r.xsch == 100 && scene.unit == 1);
    assert(!target->mixar_declined && target->mixar_last_translation);
    assert(tags == n + 2 && visits == 0);
    for (const auto &ob : objects) {
      assert(ob.loc[0] == (to ? dest : 0) && ob.id.recalc_after_undo_push == 0);
    }
  }
  assert(releases == 5 && reads == 0); /* Four property releases and a position swap. */
  /* A structural edit next to a load can change recalc words on every
   * otherwise identical ID. Preserve all addresses and reject one real move. */
  auto &r = g_partial.reuse;
  r = {};
  r.ready = true;
  r.source_map = r.live_map = g_partial.step_owners = &x;
  r.membership = std::make_unique<UndoTabReuse::Membership>();
  for (int i = 0; i < n - 1; ++i) {
    auto &buf = moved[i + 5];
    memset(buf.data() + 32 + offsetof(Object, loc), 0, 4);
    buf[32 + offsetof(ID, recalc_up_to_undo_push)] = 1;
  }
  assert(r.membership->a.build(&chunks[5]) && r.membership->b.build(&other[5]));
  for (int i = 0; i < n; ++i) {
    bool tags_only = false;
    ID &id = objects[i].id;
    assert(BKE_undo_tabs_partial_try_reuse(id, id, tags_only) == (i != n - 1));
    assert(tags_only == (i != n - 1));
  }
  assert(r.reused == n - 1);
#include "undo_relocation_work.hh"
  for (int count : {1, 200, 5000}) {
    recreate_checks(count);
    recreate_checks(count, true);
  }
  IDP_FreeProperty_ex(scene.id.properties, false);
  library_transform_checks();
}
