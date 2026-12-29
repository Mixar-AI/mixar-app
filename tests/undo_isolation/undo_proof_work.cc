/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include <unordered_map>
#include "undo_work_scene.hh"

namespace blender {
#undef ELEM
#define ELEM(x, a, b, c, d) ((x) == a || (x) == b || (x) == c || (x) == d)
#define STREQ(x, y) (!strcmp(x, y))
constexpr int BLO_CODE_DATA = 25, BLO_CODE_GLOB = 26, ID_LINK_PLACEHOLDER = 27;
constexpr int OB_MODE_OBJECT = 0;
constexpr int PTCACHE_SIMULATION_VALID = 4, PTCACHE_FLAG_INFO_DIRTY = 1 << 14;
struct FileGlobal {
  char colorspace_scene_linear_name[64]{};
  float colorspace_scene_linear_to_xyz[3][3]{};
  void *curscreen{}, *curscene{}, *cur_view_layer{};
  int globalf{}, fileflags{};
};
constexpr int CU_TEXSPACE_FLAG_AUTO = 1, CU_TEXSPACE_FLAG_AUTO_EVALUATED = 2;
struct Curve { ID id; char texspace_flag; };
constexpr int ME_TEXSPACE_FLAG_AUTO = 1, ME_TEXSPACE_FLAG_AUTO_EVALUATED = 2;
struct Mesh {
  ID id;
  ID **mat = nullptr;
  int totcol = 0;
  char texspace_flag = ME_TEXSPACE_FLAG_AUTO;
};
struct bNodeTree {
  ID id;
  int nested_node_refs_num = 0;
  void *nested_node_refs = nullptr;
  bNodeTreeInterface tree_interface;
};
namespace bke {
bNodeTree *node_tree_from_id(ID *)
{
  return nullptr;
}
}  // namespace bke
constexpr int ID_AC = 16, ID_KE = 11, ID_CU_LEGACY = 101;
constexpr int ID_NT = 9, ID_MA = 10, ID_LA = 12, ID_CA = 13, ID_WO = 14, ID_LS = 15;
struct UndoProfile { void mark(const char *) {} };
struct Main {
  Items<Object> objects{};
  Items<Library> libraries{};
  MemFile file{};
};
struct {
  UndoTabReuse reuse;
  Set<uint32_t> restore;
  MemFile probe{};
  Vector<MemFileChunk> headers;
  const UndoOwnerMap *step_owners = nullptr;
  uint32_t tab = 7;
} g_partial;
#include "undo_decision_stub.hh"
static int calls;
static bool success;
bool BLO_undo_capture_live(
    Main *main, const MemFile *, MemFile *out, Vector<MemFileChunk> &, const Vector<ID *> &,
    const Vector<ID *> &)
{
  ++calls;
  *out = main->file;
  return success;
}
bool BKE_view_layer_is_synced(const ViewLayer &)
{
  return true;
}
bool struct_is_id(int type)
{
  return type == 1 || type == 4 || type == int(sizeof(Scene)) ||
         type == int(sizeof(Object)) || type == int(sizeof(Mesh)) || type == int(sizeof(bNodeTree));
}
namespace undo_tabs {
std::string field_name(int, size_t) { return {}; }
std::vector<int> pair_offsets, link_offsets;
const std::vector<int> &pointer_offsets(int type, bool links = false)
{
  static const std::vector<int> paint{
      offsetof(Sculpt, paint) + offsetof(Paint, brush_asset_reference),
      offsetof(Sculpt, paint) + offsetof(Paint, tool_brush_bindings) +
          offsetof(ToolSystemBrushBindings, main_brush_asset_reference)};
  static const std::vector<int> weak{offsetof(AssetWeakReference, asset_library_identifier),
                                     offsetof(AssetWeakReference, relative_asset_identifier)};
  static const std::vector<int> none;
  static const std::vector<int> scene_data{
      offsetof(Scene, ed), offsetof(Scene, id) + offsetof(ID, properties),
      offsetof(Scene, r) + offsetof(RenderData, views),
      offsetof(Scene, r) + offsetof(RenderData, views) + 8};
  static const std::vector<int> scene_links{offsetof(Scene, camera)};
  static const std::vector<int> active{offsetof(ViewLayer, basact)}, object{offsetof(Base, object)};
  static const std::vector<int> property{
      offsetof(IDProperty, next), offsetof(IDProperty, ui_data),
      offsetof(IDProperty, data) + offsetof(IDPropertyData, group),
      offsetof(IDProperty, data) + offsetof(IDPropertyData, group) + 8,
      offsetof(IDProperty, data) + offsetof(IDPropertyData, pointer)};
  static const std::vector<int> single{0}, both{0, 8};
  if (type == int(sizeof(bNodeTree))) {
    static const std::vector<int> tree{offsetof(bNodeTree, nested_node_refs),
                                       offsetof(bNodeTree, tree_interface)};
    return links ? none : tree;
  }
  if (type == dna::sdna_struct_id_get<IDProperty>()) {
    return links ? none : property;
  }
  if (type == 2 || type == 11 || type == 12) {
    return links ? none : type == 11 ? single : both;
  }
  if (type == int(sizeof(ViewLayer))) {
    return links ? none : active;
  }
  if (type == int(sizeof(Base))) {
    return links ? object : none;
  }
  if (type == int(sizeof(Scene))) {
    return links ? scene_links : scene_data;
  }
  if (links) {
    return type == 4 ? link_offsets : none;
  }
  return type == 5 ? paint : type == 6 ? weak : pair_offsets;
}
}  // namespace undo_tabs
struct IDTypeInfo {
  size_t struct_size = sizeof(Object);
  int flags = 0;
};
const IDTypeInfo *BKE_idtype_get_info_from_idcode(short code)
{
  static IDTypeInfo scene{sizeof(Scene)}, brush{sizeof(ID), IDTYPE_FLAGS_NO_MEMFILE_UNDO};
  if (code == ID_SCE || code == ID_BR) {
    return code == ID_SCE ? &scene : &brush;
  }
  static IDTypeInfo type;
  return &type;
}
int DNA_struct_find_index_without_alias(const SDNA *dna, const std::string &name)
{
  return DNA_struct_find_index_without_alias(dna, name.c_str());
}
#include "undo_tabs_proof.hh"
}  // namespace blender

#include "undo_library_work.hh"
#include "undo_data_pairs.hh"
#include "undo_move_proof.hh"
#include "undo_array_proof.hh"
#include "undo_owned_work.hh"

using namespace blender;
int main()
{
  using namespace undo_tabs;
  for (const int h : {24, 32}) {
    auto block = [&](int code, const auto &item) {
      const size_t size = sizeof(item);
      std::vector<char> bytes(size + h);
      const uint64_t key = uint64_t(&item), n = 1;
      memcpy(bytes.data(), &code, 4);
      memcpy(bytes.data() + 8, &key, 8);
      memcpy(bytes.data() + (h == 32 ? 16 : 4), &size, h == 32 ? 8 : 4);
      memcpy(bytes.data() + (h == 32 ? 24 : 20), &n, h == 32 ? 8 : 4);
      memcpy(bytes.data() + h, &item, size);
      return bytes;
    };
    /* Only fields rebuilt by the reader may disappear. The path pointer
     * beside the cache remains document data. Borrowed slices are immutable. */
    static SDNA::Struct profile{0, 2, {{0, 1}, {1, 1}}};
    auto &dna = *const_cast<SDNA *>(DNA_sdna_current_get());
    dna.structs.resize(3);
    dna.structs[2] = &profile;
    dna.types = {"CurveProfile", "void"};
    dna.members = {"*table", "*path"};
    dna.types_size = {16, 0};
    dna.members_array_num = {1, 1};
    const uint64_t pointers[] = {42, 43};
    auto cache = block(BLO_CODE_DATA, pointers);
    const int index = 2;
    memcpy(cache.data() + (h == 32 ? 4 : 16), &index, 4);
    auto current = cache;
    ++current[h];
    ++current[h + 8];
    Chunk saved_profile{nullptr, 88, cache.data(), cache.size()};
    Chunk new_profile{nullptr, 88, current.data(), current.size()};
    new_profile.is_identical = true;
    canonicalize_data({&new_profile, &saved_profile}, h);
    assert(current[h] != cache[h]);
    new_profile.is_identical = false;
    canonicalize_data({&new_profile, &saved_profile}, h);
    assert(current[h] == cache[h] && current[h + 8] != cache[h + 8]);
    /* A cache-valid bit beside a persistent baked flag. */
    static SDNA::Struct point{2, 1, {{2, 3}}};
    dna.structs.resize(4);
    dna.structs[3] = &point;
    dna.types = {"CurveProfile", "void", "PointCache", "int"};
    dna.members = {"*table", "*path", "flag"};
    dna.types_size = {16, 0, 4, 4};
    dna.members_array_num = {1, 1, 1};
    int flags = 0, point_index = 3;
    auto clean_flags = block(BLO_CODE_DATA, flags);
    memcpy(clean_flags.data() + (h == 32 ? 4 : 16), &point_index, 4);
    auto new_flags = clean_flags;
    new_flags[h] = 5;
    Chunk base_flags{nullptr, 99, clean_flags.data(), clean_flags.size()};
    Chunk live_flags{nullptr, 99, new_flags.data(), new_flags.size()};
    canonicalize_data({&live_flags, &base_flags}, h);
    assert(new_flags[h] == 1);
    for (int bit = 0; bit < 32; ++bit) {
      const uint32_t value = uint32_t(1) << bit;
      memcpy(new_flags.data() + h, &value, 4);
      canonicalize_data({&live_flags, &base_flags}, h);
      uint32_t got;
      memcpy(&got, new_flags.data() + h, 4);
      assert(got == (value & ~(PTCACHE_SIMULATION_VALID | PTCACHE_FLAG_INFO_DIRTY)));
    }
    {
      Object ob{ID(88)};
      auto a = block(ID_OB, ob), b = a;
      Chunk post{nullptr, 88, a.data(), a.size()}, live{nullptr, 88, b.data(), b.size()};
      b[h + offsetof(Object, constinv)] ^= 1;
      assert(same_reader_output(post, live, ob.id, sizeof(Object), true));
      assert(!same_reader_output(post, live, ob.id, sizeof(Object), false));
      b[h + offsetof(Object, loc)] ^= 1;
      assert(!same_reader_output(post, live, ob.id, sizeof(Object), true));
    }
    for (int kind : {ID_KE, ID_NT, ID_CU_LEGACY}) {
      Curve owner{ID(88, 0, false, kind), CU_TEXSPACE_FLAG_AUTO};
      auto a = block(kind, owner), b = a;
      Chunk post{nullptr, 88, a.data(), a.size()}, live{nullptr, 88, b.data(), b.size()};
      b[h + offsetof(ID, recalc)] ^= 1;
      assert(same_reader_output(post, live, owner.id, sizeof(owner), true));
      b[h + offsetof(Curve, texspace_flag)] ^= CU_TEXSPACE_FLAG_AUTO_EVALUATED;
      assert(same_reader_output(post, live, owner.id, sizeof(owner), true) ==
             (kind == ID_CU_LEGACY));
      b[h + offsetof(Curve, texspace_flag)] ^= CU_TEXSPACE_FLAG_AUTO;
      assert(!same_reader_output(post, live, owner.id, sizeof(owner), true));
    }
    data_pair_checks(h, block);
    interior_checks(h, block);
    FileGlobal fg;
    auto global = block(BLO_CODE_GLOB, fg), fresh = global;
    Object rig{ID(33)};
    int stretch = 1;
    ID mat(34, 0, false, 99);
    auto material = block(99, mat), object = block(ID_OB, rig);
    auto bone = block(BLO_CODE_DATA, stretch);
    auto dirty = material, changed = bone;
    Chunk m{nullptr, 34, material.data(), material.size()},
        d{nullptr, 34, dirty.data(), dirty.size()};
    Chunk p{&m, 33, bone.data(), bone.size()}, q{&d, 33, changed.data(), changed.size()};
    Chunk a{&p, 33, object.data(), object.size()}, b{&q, 33, object.data(), object.size()};
    Chunk g{&a, 0, global.data(), global.size()}, l{&b, 0, fresh.data(), fresh.size()};
    Chunk footer{nullptr, 0, "DNA1", 4, &m}, tail{nullptr, 0, "DNA1", 4, &d};
    m.next = &footer;
    d.next = &tail;
    MemFile saved{{&g}};
    UndoOwnerMap map;
    g_partial.step_owners = &map;
    UndoStack stack{{{&saved, &map}, {&saved, &map}, {&saved, &map}}};
    stack.mixar_reuse_source = &stack.steps[0];
    Main main;
    main.file.chunks.head = &l;
    auto &reuse = g_partial.reuse;
    auto check = [&]() {
      reuse = {};
      if (rig.mode != OB_MODE_OBJECT) {
        reuse.walk.sessions.append(&rig.id);
      }
      reuse.prepare(stack, &stack.steps[1], &map, 7, [](const UndoStep *s) { return s->file; });
      assert(!reuse.ready && !reuse.try_reuse(mat, &map, 7));
      undo_tabs_capture_live(&main);
    };
    calls = 0;
    success = false;
    check();
    assert(!reuse.ready);
    success = true;
    Library pinned_library;
    main.libraries = {&pinned_library, &pinned_library + 1};
    check();
    assert(!reuse.ready && STREQ(reuse.declined, "library set") && calls == 1);
    main.libraries = {};
    for (const auto offset : {offsetof(FileGlobal, colorspace_scene_linear_name),
                              offsetof(FileGlobal, colorspace_scene_linear_to_xyz)})
    {
      fresh[h + offset] ^= 1;
      check();
      assert(reuse.ready && reuse.color_changed && reuse.try_reuse(mat, &map, 7));
      fresh[h + offset] ^= 1;
    }
    bool color_changed = true;
    /* Global writer context and session flags are independent of ID payloads. */
    for (const auto offset : {offsetof(FileGlobal, globalf), offsetof(FileGlobal, fileflags),
                              offsetof(FileGlobal, curscreen), offsetof(FileGlobal, curscene),
                              offsetof(FileGlobal, cur_view_layer)})
    {
      fresh[h + offset] ^= 1;
      assert(!check_globals(main.file, saved, color_changed) && !color_changed);
    }
    tail.buf = "DNA2";
    assert(STREQ(check_globals(main.file, saved, color_changed), "memfile schema"));
    tail.buf = "DNA1";
    // Even two identical saved files may have both these live deltas.
    dirty[h + offsetof(ID, flag) + 1] = 2;
    changed[h] = 7;
    check();
    assert(calls == 4 && reuse.ready && reuse.changed.size() == 2);
    assert(!reuse.try_reuse(mat, &map, 7) && !reuse.try_reuse(rig.id, &map, 7));
    assert(!same_tail(reuse.changed.lookup(33)));
    assert(!same_except_tags(d, m, mat, sizeof(ID)));
    // A genuine equal owner still needs just one encode and no extra DATA walk.
    q.buf = p.buf;
    d.buf = m.buf;
    check();
    assert(reuse.ready && reuse.changed.is_empty() && reuse.try_reuse(mat, &map, 7));
    assert(reuse.try_reuse(rig.id, &map, 7) && calls == 5);
    // A private run that differs only in a derived sample pointer leaves
    // the changed set before either consumer makes a decision.
    ++current[h];
    current[h + 8] = cache[h + 8];
    p.buf = cache.data();
    p.size = cache.size();
    q.buf = current.data();
    q.size = current.size();
    check();
    assert(reuse.ready && reuse.changed.is_empty() && reuse.try_reuse(rig.id, &map, 7));
    p.buf = bone.data();
    p.size = q.size = bone.size();
    // Relocation needs both an owner-specific binding and a private chunk.
    // The proof must leave borrowed bytes and changed payloads untouched.
    uint64_t new_token = 17;
    memcpy(changed.data() + 8, &new_token, 8);
    changed[h] = 7;
    q.buf = changed.data();
    UndoTabReuse::Runs runs{&b, &a};
    canonicalize_data(runs, h);
    assert(memcmp(changed.data() + 8, bone.data() + 8, 8));
    bindings.put(33, uint64_t(&stretch), new_token);
    q.is_identical = true;
    canonicalize_data(runs, h);
    assert(memcmp(changed.data() + 8, bone.data() + 8, 8));
    q.is_identical = false;
    canonicalize_data(runs, h);
    assert(!memcmp(changed.data() + 8, bone.data() + 8, 8));
    assert(changed[h] == 7 && bone[h] == 1);
    bindings = {};
    // Exact reader output may have private allocation and cache changes.
    // Any silent edit or a different saved destination invalidates it.
    auto post = changed;
    Chunk post_data{nullptr, 33, post.data(), post.size()};
    Chunk post_head{&post_data, 33, object.data(), object.size()};
    bindings.scene = 7;
    auto file = std::make_shared<MemFile>();
    file->chunks.head = &post_head;
    bindings.merge(file, 1);
    reuse.walk.entries.push_back({33, &rig.id});
    reuse.changed.add_overwrite(33, {&b, &a});
    compare_restored(reuse);
    assert(reuse.witnessed.contains(33));
    reuse.witnessed = {};
    {
      // Different list heads after direct link, identical saved and live
      // stacks within each pair. Neither stack may hide an edited element.
      auto fresh_object = object, moved = object;
      fresh_object[h + offsetof(Object, modifiers)] ^= 8;
      float delta = 5;
      memcpy(moved.data() + h + offsetof(Object, loc), &delta, sizeof(delta));
      b.buf = post_head.buf = fresh_object.data();
      Chunk target{&p, 33, moved.data(), moved.size()};
      Chunk prefix{&target, 0, global.data(), global.size()};
      MemFile next{{&prefix}};
      reuse.to = &next;
      reuse.changed.add_overwrite(33, {&b, &target});
      compare_restored(reuse);
      assert(reuse.relocated_moves.contains(33));
      reuse.relocated_moves = {};
      // After publication a silent edit can put the transform back at
      // the original post-read value while both saved steps equal next.
      reuse.dictionary = &next;
      compare_restored(reuse);
      assert(reuse.relocated_moves.contains(33) && !reuse.witnessed.contains(33));
      reuse.dictionary = &saved;
      reuse.relocated_moves = {};
      changed[h]++;
      compare_restored(reuse);
      assert(reuse.relocated_moves.is_empty() && reuse.witnessed.is_empty());
      changed[h]--;
      auto other = bone;
      other[h]++;
      Chunk replaced{&m, 33, other.data(), other.size()};
      target.next = &replaced;
      compare_restored(reuse);
      assert(reuse.relocated_moves.is_empty() && reuse.witnessed.is_empty());
      reuse.to = &saved;
      reuse.changed.add_overwrite(33, {&b, &a});
      b.buf = post_head.buf = object.data();
    }
    reuse.membership = std::make_unique<UndoTabReuse::Membership>();
    assert(reuse.membership->b.build(&a));
    compare_restored(reuse);
    assert(reuse.witnessed.contains(33));
    reuse.witnessed = {};
    reuse.membership->rebound = true;
    compare_restored(reuse);
    assert(reuse.witnessed.is_empty());
    reuse.membership->rebound = false;
    changed[h]++;
    compare_restored(reuse);
    assert(reuse.witnessed.is_empty());
    changed[h]--;
    auto different = bone;
    different[h]++;
    Chunk altered{&m, 33, different.data(), different.size()};
    Chunk dest{&altered, 33, object.data(), object.size()};
    reuse.changed.add_overwrite(33, {&b, &dest});
    compare_restored(reuse);
    assert(reuse.witnessed.is_empty());
    bindings = {};
    tail.buf = "oops";
    check();
    assert(!reuse.ready && STREQ(reuse.declined, "memfile schema"));
    tail.buf = footer.buf;
    rig.mode = 1;
    main.objects = {&rig, &rig + 1};
    check();
    assert(reuse.ready && calls == 8);
    /* The verifier creates the live lookup from actual Main pointers
     * while finding mismatches. Keep UI, removals and sparse IDs separate. */
    reuse = {};
    ID ui(61823), absent(32), sparse(2000000);
    reuse.walk.never_undo.append(&ui);
    reuse.walk.entries = {{33, &rig.id}, {34, &mat}, {32, &absent},
                          {sparse.session_uid, &sparse}};
    // Size a realistic dense prefix without inventing duplicate owners.
    std::array<ID, 20> extra{};
    for (size_t i = 0; i < extra.size(); ++i) {
      extra[i].session_uid = 1 + i;
      reuse.walk.entries.push_back({extra[i].session_uid, &extra[i]});
    }
    reuse.prepare(stack, &stack.steps[1], &map, 7, [](const UndoStep *s) { return s->file; });
    reuse.aligned = false;
    undo_tabs_capture_live(&main);
    assert(reuse.ready && reuse.membership && reuse.batch_dense[33] == &rig.id);
    assert(reuse.batch_dense[34] == &mat && !reuse.batch_dense[32]);
    assert(reuse.batch.size() == 23 && reuse.batch[0] == &ui &&
           reuse.batch[1] == &absent && reuse.batch[2] == &sparse);
    reuse.membership.reset();
    reuse.batch_dense.clear();
    reuse.start_batch_index();
    for (const auto [uid, id] : reuse.walk.entries) {
      reuse.index_live(uid, id);
    }
    assert(reuse.batch_dense[32] == &absent && reuse.batch_dense[33] == &rig.id);
    assert(reuse.batch.size() == 1 && reuse.batch[0] == &sparse);
#include "undo_witness_work.hh"
    library_checks(h, block);
    relocation_checks(h, block);
    pointer_slot_checks(h, block);
    array_checks(h, block);
    clean_mesh_checks(h, block);
    brush_gate_checks(block);
    owned_checks(h, block);
    (void)prove_selection;
  }
}
