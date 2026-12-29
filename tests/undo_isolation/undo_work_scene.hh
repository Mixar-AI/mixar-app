/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include "undo_work_stubs.hh"

namespace blender {
struct ActionLayer {
  void **strip_array;
  int strip_array_num;
};
struct ActionStripKeyframeData {
  void **channelbag_array;
  int channelbag_array_num;
  int spare[2];
};
struct ActionChannelbag {
  void **group_array, **fcurve_array;
  int group_array_num, fcurve_array_num, spare[2];
};
struct bAction {
  ID id;
  void **layer_array, **slot_array, **strip_keyframe_data_array;
  int layer_array_num, slot_array_num, strip_keyframe_data_array_num;
};
struct PackedFile {
  const void *data = nullptr;
  const ImplicitSharingInfo *sharing_info = nullptr;
  int size = 0;
};
struct Library {
  ID id{40, 0, false, ID_LI};
  int flag = 0, undo_runtime_tag = 0;
  char filepath[64]{};
  Library *archive_parent_library = nullptr;
  PackedFile *packedfile = nullptr;
};
constexpr int IDTYPE_FLAGS_NO_MEMFILE_UNDO = 2, ID_RECALC_SOURCE = 256;
constexpr int LIBRARY_FLAG_IS_ARCHIVE = 1, LIBRARY_FLAG_IS_EXTERNAL = 2;
constexpr short ID_FLAG_LINKED_AND_PACKED = 16, ID_FLAG_FAKEUSER = 32;
#define ID_IS_OVERRIDE_LIBRARY_VIRTUAL(id) ((id)->flag & 64)
#define ID_IS_PACKED(id) (ID_IS_LINKED(id) && ((id)->flag & ID_FLAG_LINKED_AND_PACKED))
struct NodesModifierData {
  void *bakes = nullptr;
  int bakes_num = 0;
  int pad[10]{};
};
struct bNodeTreeInterfacePanel {
  void **items_array = nullptr;
  int items_num = 0;
};
struct bNodeTreeInterface {
  bNodeTreeInterfacePanel root_panel;
};
struct Attribute {
  const char *name;
  int64_t type;
  void *data;
};
namespace dna {
template<typename T> int sdna_struct_id_get()
{
  return int(sizeof(T));
}
}  // namespace dna

struct SDNA {
  struct Struct {
    int type_index, members_num;
    struct Member {
      int member_index, type_index;
    } members[2];
  };
  Vector<Struct *> structs;
  Vector<std::string> types, members;
  Vector<int> types_size, members_array_num;
  int pointer_size = 8;
};
const SDNA *DNA_sdna_current_get()
{
  static SDNA dna;
  return &dna;
}
int DNA_struct_find_index_without_alias(const SDNA *, const char *name)
{
  if (!strcmp(name, "ToolSettings")) {
    return 8;
  }
  return strcmp(name, "Base") == 0 ? 5 : 6;
}
using eBase_Flag = short;
struct Base {
  Object *object = nullptr;
  Base *next = nullptr;
  short flag = 0;
};
static int visits = 0;
struct Bases : std::vector<Base> {
  Base *first()
  {
    visits++;
    return data();
  }
  auto &items_mutable()
  {
    return *this;
  }
};
constexpr int VIEW_LAYER_RENDER = 1;
struct ViewLayer {
  ViewLayer *next = nullptr;
  Base *basact = nullptr;
  Bases *list = nullptr;
  struct {
    void *lines = nullptr;
    int value = 0;
  } freestyle_config;
  short flag = 0;
  void *prev = nullptr, *active_collection = nullptr;
  Items<Base> object_bases{}, layer_collections{};
  IDProperty *id_properties = nullptr, *system_properties = nullptr;
  void *stats = nullptr, *runtime = nullptr;
};
Bases *BKE_view_layer_object_bases_get(ViewLayer *layer)
{
  return layer->list;
}
struct RenderData {
  Items<int> views{};
  int cfra = 1, subframe = 0, xsch = 100, ysch = 200, size = 100, xasp = 1, yasp = 1, pic = 0,
      scemode = 0;
};
constexpr int SDNA_TYPE_RAW_DATA = 13;
struct AssetWeakReference {
  /* The byte proof includes DNA's initialized prefix before the pointers. */
  char pad[6] = {};
  int16_t type = 1;
  const char *asset_library_identifier = nullptr, *relative_asset_identifier = nullptr;
};
struct ToolSystemBrushBindings {
  AssetWeakReference *main_brush_asset_reference = nullptr;
};
struct Paint {
  ID *brush = nullptr;
  AssetWeakReference *brush_asset_reference = nullptr;
  ToolSystemBrushBindings tool_brush_bindings;
  ID *palette = nullptr;
};
struct Sculpt {
  Paint paint;
  ID *gravity_object = nullptr;
};
struct ToolSettings {
  int mode;
  void *linked;
  struct Particle {
    void *object, *scene, *paintcursor;
  } particle{};
};
constexpr int COLLECTION_FLAG_ALL_RUNTIME = 16, ID_TAG_KEEP_ON_UNDO = 7;
struct Collection {
  ID id{2};
  int flag = 0;
  Items<int> gobject, children, exporters;
  void *preview = nullptr, *importer = nullptr, *runtime = nullptr;
};
struct Editing { void *runtime; };
struct Scene {
  ID id{69, 0, false, ID_SCE};
  Items<ViewLayer> view_layers;
  RenderData r;
  float unit = 1;
  void *camera = nullptr, *world = nullptr, *set = nullptr;
  using Master = Collection;
  Master *master_collection = nullptr;
  int *ed = nullptr;
  ToolSettings *toolsettings = nullptr;
  void *runtime = nullptr, *depsgraph_hash = nullptr, *fps_info = nullptr;
  int customdata_mask = 0, customdata_mask_modal = 0;
};
}  // namespace blender

#include "undo_tabs_stream.hh"
#ifndef MIXAR_PIN_FIXTURE
#  include "undo_tabs_selection.hh"
#endif
