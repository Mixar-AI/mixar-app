# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later

"""Exercise the overlay with the existing native stand-ins and optional real app."""

from pathlib import Path
import runpy

FIXTURES = Path(__file__).parent
native = runpy.run_path(str(FIXTURES / "test_undo_structural.py"))["native"]


def test_structural_policy(tmp_path):
    source = (FIXTURES / "undo_batch_work.cc").read_text()
    marker = '#include "intern/readfile_undo_batch.hh"'
    assert source.count(marker) == 1
    source = source.replace("struct Key {};", "struct Key { ID id; ID *from; };")
    source = source.replace("  T *first()", "  T *last() { return &data; }\n  T *first()")
    source = source.replace(marker, marker + r"""
enum { ID_CA=100, ID_LA, ID_WO, ID_CU_LEGACY, ID_KE, ID_AC, OB_CAMERA,
       OB_LAMP, OB_CURVES_LEGACY, OB_SURF, OB_FONT, OB_ARMATURE, OB_LIGHTPROBE,
       OB_SPEAKER, OB_CURVES, OB_POINTCLOUD, ID_NT, ID_TE };
struct Curve { ID id; Key *key; };
int BKE_undo_tabs_retained_recalc(const ID &, int flags) { return flags; }
int direct_link_id_restore_recalc_exceptions(const ID *) { return 0; }
bool BKE_undo_tabs_disposable_base(const void *) { return false; }
void BKE_undo_tabs_detach_removed_bases(Main &, bool batch) { assert(batch); }
void BKE_undo_tabs_sync_shared_layers(Main &) {}
using ViewLayer = Layer;
struct Base { int flag; };
ViewLayer displayed;
Base bases[] = {{1}, {2}};
int displayed_flags = 0;
auto *BKE_view_layer_object_bases_get(ViewLayer *layer) { assert(layer == &displayed); return &bases; }
void BKE_scene_object_base_flag_sync_from_base(Base *base) { displayed_flags |= base->flag; }
ViewLayer *BKE_undo_tabs_batch_layer() { return &displayed; }
#include "intern/readfile_undo_structural.hh"
""")
    native(tmp_path, source.replace("  constexpr int n = 60000;", """
  using Policy = undo_batch::StructuralPolicy;
  assert(Policy::extra_type(ID_NT) && Policy::extra_type(ID_TE));
  assert(Policy::extra_object(OB_ARMATURE) && Policy::extra_object(OB_LIGHTPROBE));
  assert(!Policy::extra_type(-1) && !Policy::extra_object(-1));
  Scene scene{};
  Policy::sync_displayed_layer(scene);
  assert(displayed_flags == 3);
  Main sample{};
  FileData fd{};
  undo_batch::Batch<Policy> batch(sample, &fd, nullptr, false);
  int accepted = 0;
  for (int type : {ID_GR, ID_OB}) {
    ID live{type, 45}, reference{type, 46, true};
    live.asset_data = true;
    assert(batch.supported(live));
    assert(!undo_batch::Batch<undo_batch::SessionPolicy>::supported(live));
    ID::Override prior{&reference, &live}, next = prior;
    live.override_library = &prior;
    ID staged = live;
    staged.override_library = &next;
    accepted += batch.supported(live, true) && batch.same_override(&live, &staged);
    assert(!batch.supported(live) && !batch.supported(reference, true));
    next.hierarchy_root = &reference;
    assert(!batch.same_override(&live, &staged));
    next = prior;
    next.reference = nullptr;
    assert(!batch.same_override(&live, &staged));
    staged.flag = 8;
    assert(!batch.supported(staged, true));
  }
  assert(accepted == 2);
  Mesh mesh{};
  Key key{{ID_KE, 2}, &mesh.id};
  mesh.key = &key;
  Vector<ID *> outgoing;
  Vector<undo_batch::Change> incoming;
  outgoing.append(&mesh.id);
  assert(!Policy::paired(incoming, outgoing));
  outgoing.append(&key.id);
  assert(Policy::paired(incoming, outgoing));
  incoming.append({nullptr, nullptr, 0, &mesh, &mesh.id});
  assert(!Policy::paired(incoming, outgoing));
  incoming.append({nullptr, nullptr, 0, &key, &key.id});
  assert(Policy::paired(incoming, outgoing));
  incoming.back().key = &mesh;
  assert(!Policy::paired(incoming, outgoing));
  outgoing.clear();
  incoming.clear();
  Mesh staged = mesh;
  incoming.append({nullptr, &mesh.id, 0, &mesh, &staged.id});
  assert(Policy::paired(incoming, outgoing, &fd));
  staged.key = nullptr;
  assert(!Policy::paired(incoming, outgoing, &fd));
  staged.key = &key;
  key.from = &staged.id;
  assert(!Policy::paired(incoming, outgoing, &fd));
  key.from = &mesh.id;
  outgoing.append(&key.id);
  assert(!Policy::paired(incoming, outgoing, &fd));
  outgoing.clear();
  Key next_key = key;
  incoming.clear();
  incoming.append({nullptr, &key.id, 0, &key, &next_key.id});
  assert(Policy::paired(incoming, outgoing, &fd));
  next_key.from = &staged.id;
  assert(!Policy::paired(incoming, outgoing, &fd));
  constexpr int n = 60000;"""))


def test_graph_boundary(tmp_path):
    native(tmp_path, r"""
#include <cassert>
#include "graph_patch_boundary.hh"
using namespace blender::deg::patch;
int main()
{
  // Both a camera and an animated stack use fixed hierarchy input order.
  std::vector<int> edges{7, 0, 8};
  for (int link : {8, 9}) {
    if (link == 9)
      edges.push_back(link);
    restore_slot_order(edges, [](int id) { return id > 0; }, [](int id) { return id == 0; });
    assert(edges.back() == 0);
  }
  assert((edges == std::vector<int>{7, 8, 9, 0}));
  int sealed = 0;
  std::vector<int> slots{1, 2};
  for (Kind k : {Kind::Image, Kind::Material, Kind::Shader}) {
    Shape early{7, k}, late{7, Kind::Opaque};
    assert(!seal_shading(early) && early.variable());
    early.locked = true;
    early.first = early.count = early.attributes = 1;
    early.data = &slots;
    sealed += seal_shading(early);
    assert(!early.variable() && !compare(early, slots, late, slots));
    late.uid++;
    assert(compare(early, slots, late, slots));
  }
  Shape other{8, Kind::Mesh};
  other.locked = true;
  assert(!seal_shading(other) && sealed == 3);
  struct Operation { unsigned flag; } actual{5}, fresh{4};
  assert(same_mute(&actual, &fresh, 4));
  assert(!same_mute(&actual, &fresh, 1));
  assert(!same_mute<Operation>(nullptr, &fresh, 4));
  struct Block { const char *name; } blocks[] = {{"Basis"}, {"Smile"}};
  assert(key_channel(blocks, R"(key_blocks["Smile"].value)"));
  for (const char *path : {R"(key_blocks["Unknown"].value)", R"(key_blocks["Smile"].mute)",
                           R"(key_blocks["Smile"].id_data.value)", "eval_time", ""})
    assert(!key_channel(blocks, path));
}
""")


def test_finished_pose(tmp_path):
    native(tmp_path, r"""
#include <cassert>
#include <cstdint>
enum { OB_MODE_OBJECT, OB_MODE_POSE, OB_ARMATURE, OB_MESH };
struct Owner { uint32_t session_uid; };
struct Object { Owner id; Owner *data; int type, mode; bool edit; };
bool BKE_object_is_in_editmode(const Object *ob) { return ob->edit; }
#include "undo_tabs_finished_pose.hh"
int main()
{
  Owner data{2};
  Object objects[] = {{{1}, &data, OB_ARMATURE, OB_MODE_OBJECT, false}};
  struct Index {
    uint32_t missing = 0;
    bool matches(const Owner &owner) const { return owner.session_uid != missing; }
  };
  struct Pair { Index a, b; } pair;
  struct Sessions { bool empty = true; bool is_empty() const { return empty; } };
  struct State {
    struct Walk { Sessions sessions; } walk;
    bool ready, batch_layer, adjacent;
    Pair *membership;
    bool aligned = false;
  } state{{{}}, true, true, true, &pair};
  int accepted = 0;
  auto attempt = [&](bool dest = false) {
    accepted += undo_tabs_finished_pose(state, objects, 1, OB_MODE_POSE, dest);
  };
  attempt();
  attempt(true);
  state.membership = nullptr;
  attempt();
  state.aligned = true;
  attempt();
  attempt(true);
  state.membership = &pair;
  pair.a.missing = 2;
  attempt();
  pair.a.missing = 0;
  pair.b.missing = 2;
  attempt();
  pair.b.missing = 1;
  attempt();
  pair.b.missing = 0;
  state.walk.sessions.empty = false;
  attempt();
  state.walk.sessions.empty = true;
  objects[0].edit = true;
  attempt();
  objects[0].edit = false;
  objects[0].type = OB_MESH;
  attempt();
  assert(accepted == 2);
}
""")


def test_mesh_sentinel(tmp_path):
    native(tmp_path, r"""
#include <cassert>
#include <cstddef>
#include <initializer_list>
#include <cstdint>
#include <cstring>
#include "BLO_undo_capture_limits.hh"
int main()
{
  int offsets[4]{};
  struct Mesh { int faces_num; int *face_offset_indices; } mesh{3, offsets};
  const char *body = reinterpret_cast<const char *>(&mesh);
  int matches = 0;
  for (size_t length : {sizeof(mesh), sizeof(mesh)-1})
    for (size_t data : {sizeof(offsets), sizeof(offsets)-1})
      for (int *address : {offsets + 0, offsets + 1})
        matches += undo_encode::face_sentinel<Mesh>(body, length, uint64_t(address), data, 12);
  assert(matches == 1);
}
""")


def test_membership_swap_masks(tmp_path):
    source = (FIXTURES.parents[1] / "src/source/blender/blenkernel/intern/undo_tabs_selection.hh").read_text()
    tail = source[source.index("static bool same_tail"):source.index("/* BKE_base_eval_flags")]
    native(tmp_path, r"""
#include "undo_work_stubs.hh"
namespace blender {
constexpr unsigned ID_RECALC_PARAMETERS = 32, ID_RECALC_SHADING = 4;
constexpr unsigned ID_RECALC_BASE_FLAGS = 16, ID_RECALC_SELECT = 64;
namespace undo_tabs {
using Cursor = RunIndex<MemFileChunk>;
""" + tail + r"""
}
#include "undo_tabs_layer_swap.hh"
}
using namespace blender;
int main()
{
  Object ob{};
  ob.id.session_uid = 1;
  struct Header { int code, sdna; const void *old; int64_t len, nr; };
  struct Run { Header head; Object body; } a{{ID_OB, 1, &ob, sizeof(ob), 1}, ob}, b = a;
  Chunk live{nullptr, 1, reinterpret_cast<char *>(&a), sizeof(a)};
  Chunk saved{nullptr, 1, reinterpret_cast<char *>(&b), sizeof(b)};
  int accepted = 0;
  auto mask = [&]() {
    UndoTabReuse r;
    undo_tabs::note_layer_swap(r, ob, {&live, &saved});
    const unsigned *tags = r.layer_swaps.lookup_ptr(1);
    accepted += tags != nullptr;
    return tags ? int(*tags) : -1;
  };
  a.body.id.recalc_up_to_undo_push = 8;
  assert(mask() == 0);
  b.body.base_local_view_bits = 4;
  undo_tabs::Translation value;
  assert(!undo_tabs::prove_translation(live, saved, ob, value));
  assert(mask() == (16 | 64));
  b.body.base_local_view_bits = 0;
  b.body.visibility_flag = OB_HIDE_VIEWPORT;
  assert(mask() == (4 | 16 | 32));
  b.body.loc[0] = 1;
  assert(mask() == -1);
  b.body.loc[0] = 0;
  Chunk extra{nullptr, 1, "x", 1};
  saved.next = &extra;
  assert(mask() == -1 && accepted == 3);
}
""")


def test_private_batch_data(tmp_path):
    source = (FIXTURES / "undo_cursor_work.cc").read_text().split("using namespace blender;")[0]
    native(tmp_path, '#include "intern/undo_pinned_data.hh"\n' + source.replace("int code, sdna;", "int code, SDNAnr;") + r"""
#include <climits>
#include <memory>
#include <unordered_map>
namespace blender {
enum { FD_FLAGS_SWITCH_ENDIAN = 1, BLO_CODE_DATA = 42, SDNA_CMP_EQUAL = 1 };
struct Table { int size() const { return 3; } };
struct DNA { Table structs; };
struct Slots { std::unordered_map<const void *, void *> map; };
struct FileData {
  int flags = 0;
  struct Header { BHeadType bhead_type() const { return BHeadType::LargeBHead8; } } blender_header;
  std::unique_ptr<DNA> filesdna = std::make_unique<DNA>();
  int compflags[3] = {1, 1, 0};
  Slots slots;
  Slots *datamap = &slots;
};
bool mesh_pin(const UndoRunReader &, const BHead &) { return true; }
#include "intern/readfile_undo_payload.hh"
int DNA_struct_size(const DNA *, int) { return 4; }
const char *get_alloc_name(FileData *, BHead *, const char *name, int) { return name; }
void *read_native_block(const DNA *, int, const void *, size_t n, const char *) { return malloc(n); }
void MEM_delete_void(void *p) { free(p); }
void oldnewmap_insert(Slots *slots, const void *key, void *data, int, int64_t)
{
  assert(slots->map.emplace(key, data).second);
}
#include "intern/readfile_undo_blocks.hh"
}
using namespace blender;
int main()
{
  FileData fd{};
  struct Data { BHead head; char bytes[8]; } block{{BLO_CODE_DATA, 1, &fd, 8, 2}, "abcdefg"};
  MemFileChunk tail{nullptr, block.bytes + 2, 6, true, false, 9};
  MemFileChunk first{&tail, reinterpret_cast<char *>(&block), sizeof(BHead) + 2, true, true, 9};
  MemFile file{{&first}};
  auto *stream = UndoRunReader::create(&file, STEP_REDO);
  auto *reader = UndoRunReader::get(stream);
  reader->verify_headers = true;
  auto read = [&] { read_batch_data(*reader, &fd, "data", 0); };
  tail.id_session_uid = 10;
  read();
  tail.id_session_uid = 9;
  block.head.nr = 3;
  read();
  block.head.nr = 2;
  block.head.SDNAnr = 2;
  read();
  assert(!reader->direct_blocks && !stream->offset && fd.slots.map.empty());
  block.head.SDNAnr = 1;
  read();
  assert(reader->direct_blocks == 1 && reader->direct_bytes == 8 && !reader->chunk);
  assert(stream->offset == int64_t(sizeof(block)));
  void *data = fd.slots.map.at(&fd);
  assert(!memcmp(data, block.bytes, 8) && data != block.bytes);
  free(data);
  fd.slots.map.clear();
  std::vector<char> array(131072, 'a');
  BHead pin{BLO_CODE_DATA, 0, array.data(), 131072, 1};
  MemFileChunk payload{&first, array.data(), array.size(), true, false, 8};
  MemFileChunk header{&payload, reinterpret_cast<char *>(&pin), sizeof(pin), true, false, 9};
  reader->chunk = &header;
  reader->reading_mesh = true;
  auto at = stream->offset;
  read();
  assert(reader->chunk == &header && stream->offset == at && !reader->pinned_bytes);
  payload.id_session_uid = 9;
  read();
  assert(!reader->chunk && reader->pinned_bytes == array.size() && reader->direct_blocks == 2);
  assert(stream->offset - at == int64_t(sizeof(pin) + array.size() + sizeof(block)));
  free(fd.slots.map.at(&fd));
  stream->close(stream);
}
""")


def test_unchanged_orphan_tags(tmp_path):
    source = (FIXTURES / "undo_transform_work.cc").read_text()
    native(tmp_path, source.replace("  stable_row_checks();", r"""
  {
    UndoOwnerMap owned, orphan;
    owned.owner = g_partial.tab;
    orphan.owner = 0;
    g_partial.step_owners = &owned;
    Mesh mesh;
    mesh.id.session_uid = 17;
    auto live = encode_id(mesh), saved = live;
    Chunk a{nullptr, 17, live.data(), live.size()}, b{nullptr, 17, saved.data(), saved.size()};
    auto check = [&](bool adjacent) {
      auto &r = g_partial.reuse;
      r = {};
      r.adjacent = adjacent;
      r.ready = true;
      r.live_map = r.source_map = &orphan;
      r.membership = std::make_unique<UndoTabReuse::Membership>();
      assert(r.membership->a.build(&a) && r.membership->b.build(&b));
      bool metadata = false;
      assert(!BKE_undo_tabs_partial_try_reuse(mesh.id, mesh.id, metadata));
      assert(!r.reused);
      return r.equal_ids.contains(17);
    };
    assert(check(true) && !check(false));
    mesh.id.recalc_after_undo_push = 1;
    assert(!check(true));
    mesh.id.recalc_after_undo_push = 0;
    saved[32 + offsetof(Mesh, texspace_flag)] ^= 1;
    assert(!check(true));
    g_partial = {};
  }
  stable_row_checks();
"""))


def test_pending_masks_distinguish_additions(tmp_path):
    path = FIXTURES.parents[1] / "src/source/blender/editors/undo/memfile_undo_history.hh"
    profile = path.read_text().split("/* A partial restore changes", 1)[0]
    native(tmp_path, r"""
#include <cassert>
#include <cstdio>
struct UndoProfile { static bool enabled() { return true; } };
enum { ID_OB = 1, ID_TAG_UNDO_OLD_ID_REREAD_IN_PLACE = 2, ID_RECALC_GEOMETRY = 4 };
constexpr unsigned ID_RECALC_ALL = ~0u;
struct ID {
  unsigned session_uid, recalc, tag;
  int id_type() const { return ID_OB; }
};
bool BKE_undo_tabs_read_uid(unsigned uid) { return uid != 1; }
""" + profile.replace("#pragma once", "") + r"""
int main()
{
  UndoRestoreProfile profile;
  profile.note({1, 8, 0});
  profile.note({2, ID_RECALC_GEOMETRY, ID_TAG_UNDO_OLD_ID_REREAD_IN_PLACE});
  for (unsigned uid = 3; uid < 51; ++uid)
    profile.note({uid, ID_RECALC_ALL, 0});
  assert(profile.retained == 1 && profile.retained_mask == 8 && !profile.retained_geometry);
  assert(profile.swapped == 1 && profile.swapped_geometry == 1);
  assert(profile.created == 48 && profile.created_full == 48);
}
""")
