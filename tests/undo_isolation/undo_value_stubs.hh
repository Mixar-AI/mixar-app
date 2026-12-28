/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* Included in the standalone transform fixture's blender namespace. */
enum {
  ID_NT = 9,
  ID_MA = 10,
  ID_KE,
  ID_LA,
  ID_CA,
  ID_WO,
  ID_LS,
  CONSTRAINT_TYPE_LOCLIKE,
  eModifierType_Bevel,
  eModifierType_Solidify,
  SOCK_FLOAT,
  SOCK_RGBA
};
constexpr int PRV_RENDERING = 4;
struct PreviewImage { short changed_timestamp[2]{}, flag[2]{}; void *rect = nullptr; };
struct Material {
  ID id{44, 0, false, ID_MA};
  float r = 0, g = 0, b = 0, a = 0, roughness = 0, metallic = 0;
  int mode = 0;
  PreviewImage *preview = nullptr;
};
struct ImplicitSharingInfo {
  mutable int users = 1;
  void add_user() const { ++users; }
};
template<typename T = ImplicitSharingInfo> struct ImplicitSharingPtr { const T *info; };
namespace bke {
struct Attribute {
  struct ArrayData {
    void *data;
    int64_t size;
    ImplicitSharingPtr<> owner;
  } array{};
  std::string label = "position";
  const auto &name() const { return label; }
  Attribute &wrap() { return *this; }
  Attribute *lookup(const char *) { return this; }
  void assign_data(ArrayData data) { array = data; }
};
}
struct Mesh {
  ID id{55, 0, false, ID_ME};
  bke::Attribute attribute_storage;
  Vector<std::array<float, 3>> points;
  const auto &vert_positions() const { return points; }
  char texspace_flag = 1;
  int dirty = 0;
  void tag_positions_changed() { dirty++; }
  int totcol = 0;
  Material **mat = nullptr;
  struct Key *key = nullptr;
};
constexpr int BKE_MESH_BATCH_DIRTY_ALL = 0;
void BKE_mesh_batch_cache_dirty_tag(Mesh *mesh, int) { ++mesh->dirty; }
ID *BKE_libblock_find_name(Main *, int, const char *)
{
  return nullptr;
}
void BKE_id_rename(Main &, ID &id, const char *name)
{
  strcpy(id.name + 2, name);
}
struct Light {
  /* The compatibility value is overwritten on the writer copy. */
  ID id{45, 0, false, ID_LA};
  float r = 0, g = 0, b = 0, energy_deprecated = 0, energy = 0;
  PreviewImage *preview = nullptr;
};
struct Camera {
  ID id{46, 0, false, ID_CA};
  float lens = 0, ortho_scale = 0, clip_start = 0, clip_end = 0;
};
struct World {
  ID id{47, 0, false, ID_WO};
  float horr = 0, horg = 0, horb = 0;
  PreviewImage *preview = nullptr;
};
PreviewImage *BKE_previewimg_id_get(ID *id)
{
  return id->type == ID_LA ? reinterpret_cast<Light *>(id)->preview : nullptr;
}
struct CurveProfilePoint { int x; };
struct CurveProfile {
  int path_len;
  CurveProfilePoint *path;
};
constexpr int PTCACHE_OUTDATED = 2, PTCACHE_FRAMES_SKIPPED = 256, PTCACHE_FLAG_INFO_DIRTY = 16384;
constexpr int eModifierType_Cloth = 33, eModifierFlag_SharedCaches = 2;
struct PointCache {
  Items<int> mem_cache;
  int flag = 0, edit = 0, last_exact = 0, last_valid = 0, totpoint = 0, simframe = 0;
};
struct SoftBody_Shared { Items<PointCache> ptcaches; };
struct SoftBody { SoftBody_Shared *shared = nullptr; };
struct ClothModifierData {
  ModifierData modifier{eModifierType_Cloth};
  Items<PointCache> ptcaches;
};
struct BevelModifierData {
  ModifierData modifier{eModifierType_Bevel};
  float value = 1;
  CurveProfile *custom_profile = nullptr;
};
struct SolidifyModifierData {
  ModifierData modifier{eModifierType_Solidify};
  float offset = 1;
};
struct KeyBlock {
  float curval = 0;
};
struct Key {
  ID id{48, 0, false, ID_KE};
  ID *from = nullptr;
  Items<KeyBlock> block;
};
struct bNodeSocketValueFloat {
  float value;
};
struct bNodeSocketValueRGBA {
  float value[4];
};
struct bNodeSocket {
  int type;
  const char *identifier;
  void *default_value;
};
struct bNode {
  const char *idname;
  Items<bNodeSocket> inputs;
  ID *reference = nullptr, *cached_tree = nullptr;
};
struct bNodeTree {
  ID id{900};
  Items<bNode> nodes;
  ID *owner_id = nullptr;
  int nested_node_refs_num = 0;
  void *nested_node_refs = nullptr;
  bNodeTreeInterface tree_interface{};
};
static bNodeTree *test_tree = nullptr;
namespace bke {
bNodeTree *node_tree_from_id(ID *)
{
  return test_tree;
}
}  // namespace bke
static int socket_tags = 0, reads = 0;
static bool refuse_read = false;
void BKE_ntree_update_tag_socket_property(bNodeTree *, bNodeSocket *)
{
  ++socket_tags;
}
void BKE_main_ensure_invariants(Main &, ID &) {}
void *BLO_undo_read_value(int, const void *p, size_t size)
{
  if (refuse_read) {
    return nullptr;
  }
  ++reads;
  return memcpy(::operator new(size), p, size);
}
