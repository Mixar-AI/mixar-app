/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

namespace blender {
#define STRNCPY_UTF8(dst, src) std::snprintf(dst, sizeof(dst), "%s", src)
enum {
  IDP_UI_DATA_TYPE_STRING,
  IDP_UI_DATA_TYPE_INT,
  IDP_UI_DATA_TYPE_BOOLEAN,
  IDP_UI_DATA_TYPE_FLOAT,
  IDP_UI_DATA_TYPE_ID
};
int IDP_ui_data_type(const IDProperty *)
{
  return IDP_UI_DATA_TYPE_INT;
}
struct IDPropertyUIData {
  const char *description = nullptr;
};
struct IDPropertyUIDataInt {
  IDPropertyUIData base;
  int *default_array = nullptr;
  int default_array_len = 0;
  struct Item {
    const char *identifier, *name, *description;
  } *enum_items = nullptr;
  int enum_items_num = 0;
};
using IDPropertyUIDataFloat = IDPropertyUIDataInt;
using IDPropertyUIDataBool = IDPropertyUIDataInt;
using IDPropertyUIDataID = IDPropertyUIData;
struct IDPropertyUIDataString {
  IDPropertyUIData base;
  char *default_value;
};
struct UndoPropertyBlock {
  const void *address;
  void *data;
  int64_t size;
  int group_count = 0;
};
void *MEM_new_uninitialized(size_t n, const char *)
{
  return ::operator new(n);
}
void MEM_delete_void(void *p)
{
  ::operator delete(p);
}
bool BKE_object_parent_loop_check(Object *p, Object *ob)
{
  for (; p; p = p->parent) {
    if (p == ob)
      return true;
  }
  return false;
}
void BKE_object_free_derived_caches(Object *) {}
ModifierData *BLI_pophead(Items<ModifierData> *list)
{
  auto *md = list->first();
  *list = {};
  return md;
}
void BKE_modifier_free(ModifierData *md)
{
  MEM_delete_void(md);
}
bool BLO_undo_read_modifiers(Object &,
                             Items<ModifierData> &list,
                             const Vector<UndoPropertyBlock> &blocks)
{
  assert(blocks.size() <= 1);
  if (blocks.size()) {
    auto *md = static_cast<ModifierData *>(blocks[0].data);
    list = {md, md + 1};
  }
  return true;
}
template<typename T> T *MEM_new_array_zeroed(size_t n, const char *)
{
  return static_cast<T *>(memset(::operator new(n * sizeof(T)), 0, n * sizeof(T)));
}
template<typename T> void MEM_delete(T *p)
{
  ::operator delete(p);
}
void id_us_plus(ID *id)
{
  ++id->us;
}
void id_us_min(ID *id)
{
  --id->us;
}
static int releases = 0;
void BKE_libblock_free_data_py(ID *)
{
  ++releases;
}
void IDP_FreeProperty_ex(IDProperty *p, bool users)
{
  assert(!users);
  ::operator delete(p);
}
IDProperty *IDP_GetPropertyFromGroup(IDProperty *p, const char *name)
{
  for (auto &child : p->data.group) {
    if (!strcmp(child.name, name))
      return &child;
  }
  return nullptr;
}
bool BLO_undo_read_properties(const Vector<UndoPropertyBlock> &blocks,
                              IDProperty **a,
                              IDProperty **b)
{
  for (auto &item : blocks) {
    auto *prop = static_cast<IDProperty *>(item.data);
    if (*a == item.address)
      *a = prop;
    else if (*b == item.address)
      *b = prop;
    else
      assert(false);
  }
  return true;
}
struct DriverVar {
  struct Target {
    const char *rna_path;
  } targets[8];
  int num_targets;
  float curval = 0;
};
struct ChannelDriver {
  Items<DriverVar> variables;
  float curval = 0;
  int flag = 0;
};
struct FCurve {
  const char *rna_path_ptr;
  ChannelDriver *driver;
};
struct AnimData { Items<FCurve> drivers; };
FCurve *curve_for_test = nullptr;
template<typename T> void BKE_fcurves_main_cb(Main *, T callback)
{
  if (curve_for_test)
    callback(nullptr, curve_for_test);
}
}  // namespace blender
