/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* Exercise the real projection with an instrumented generic ID walker. */
#include "undo_fixture_clock.hh"
#include <cassert>
#include <cstdint>
#include <string>
#include <set>
#include <vector>

namespace blender {

template<typename T> struct Set : std::set<T> {
  void add(T value)
  {
    this->insert(value);
  }
};
static int trace_appends = 0;
template<typename T> struct Vector : std::vector<T> {
  bool is_empty() const
  {
    return this->empty();
  }
  void append(T value)
  {
    trace_appends++;
    this->push_back(value);
  }
  const auto &as_span() const
  {
    return *this;
  }
  void clear_and_shrink()
  {
    this->clear();
  }
};
struct UndoOwnerMap {
  int users = 1, shared = 0, single_scene = 0;
  struct {
    std::string name = "Shared";
    const std::string *lookup_ptr(uint32_t uid)
    {
      return uid == 2 ? &name : nullptr;
    }
  } shared_name;
};
UndoOwnerMap *undo_tabs_owner_retain(UndoOwnerMap *map)
{
  map->users++;
  return map;
}
void BKE_undo_owner_map_free(UndoOwnerMap *map)
{
  if (map) {
    assert(map->users > 0);
    map->users--;
  }
}

enum { ID_OB, ID_SCE, ID_ME, ID_BR, ID_WM, ID_WS, ID_GR };
constexpr int ID_TAG_EXTRAUSER = 32, ID_TAG_EXTRAUSER_SET = 64, ID_TAG_NO_USER_REFCOUNT = 128;
constexpr int IDWALK_CB_USER = 256, IDWALK_CB_USER_ONE = 512, IDWALK_INCLUDE_UI = 1024;
#define ID_FAKE_USERS(id) ((id)->fake)
#define ELEM(t, a, b, c) ((t) == a || (t) == b || (t) == c)
constexpr int ID_FLAG_EMBEDDED_DATA = 1, ID_TAG_NO_MAIN = 2, IDTYPE_FLAGS_NO_MEMFILE_UNDO = 4;
constexpr int IDWALK_CB_LOOPBACK = 8, IDWALK_READONLY = 16, IDWALK_RET_NOP = 0;
enum { IDP_INT, IDP_FLOAT, IDP_DOUBLE, IDP_BOOLEAN, IDP_STRING, IDP_ARRAY, IDP_GROUP, IDP_ID };
struct IDProperty {
  int type = IDP_GROUP, subtype = 0;
  struct {
    std::vector<IDProperty> group;
  } data;
};
struct ID {
  uint32_t session_uid = 0;
  int type = ID_OB, flag = 0, tag = 0;
  bool asset_data = false, linked = false, override_library = false;
  IDProperty *properties = nullptr, *system_properties = nullptr;
  const char *name = "OBShared";
  ID *edge = nullptr;
  int us = 0, fake = 0, cb_flag = 0;
  int id_type() const
  {
    return type;
  }
};
constexpr int OB_MODE_OBJECT = 0, ID_LI = 777;
struct Object {
  ID id;
  bool adt = false, pd = false, pose = false, rigidbody_constraint = false, soft = false;
  bool light_linking = false;
  struct List {
    bool is_empty() const
    {
      return true;
    }
  } modifiers, greasepencil_modifiers, constraints, shader_fx, particlesystem;
  ID *data = nullptr, *parent = nullptr, *track = nullptr, *instance_collection = nullptr;
  ID **mat = nullptr;
  int totcol = 0;
  float x = 0;
  int mode = 0;
};
static int edit_checks = 0;
bool BKE_object_is_in_editmode(const Object *)
{
  edit_checks++;
  return true;
}
struct Mesh {
  ID id;
  bool adt = false;
  ID *texcomesh = nullptr, *key = nullptr, **mat = nullptr;
  int totcol = 0;
};
struct Scene {
  ID id;
  bool lane = false;
};
struct Main {
  Vector<ID *> ids;
  bool relations = false;
};
struct IDTypeInfo {
  int flags = 0;
};
const IDTypeInfo *BKE_idtype_get_info_from_id(const ID *id)
{
  static IDTypeInfo brush{IDTYPE_FLAGS_NO_MEMFILE_UNDO}, ordinary;
  return id->type == ID_BR ? &brush : &ordinary;
}
bool BKE_undo_tab_scene_is_lane(const Scene *s)
{
  return s->lane;
}
#define ID_IS_LINKED(id) ((id)->linked)
static int main_visits = 0;
#define FOREACH_MAIN_ID_BEGIN(main, id) \
  for (ID *item : (main)->ids) { \
    ++main_visits; id = item;
#define FOREACH_MAIN_ID_END }
struct LibraryIDLinkCallbackData {
  int cb_flag;
  ID **id_pointer;
};
static int calls = 0;
void BKE_library_foreach_ID_link(Main *, ID *id, auto visit, void *, int)
{
  calls++;
  LibraryIDLinkCallbackData data{id->cb_flag, &id->edge};
  visit(&data);
}
void id_us_plus_no_lib(ID *id)
{
  if (id->tag & ID_TAG_EXTRAUSER_SET) {
    id->tag &= ~ID_TAG_EXTRAUSER_SET;
  }
  else {
    ++id->us;
  }
}
void id_us_ensure_real(ID *id)
{
  id->tag |= ID_TAG_EXTRAUSER;
  if (id->us <= id->fake) {
    id->us = id->fake + 1;
    id->tag |= ID_TAG_EXTRAUSER_SET;
  }
}
}  // namespace blender

#include "undo_tabs_topology.hh"
#include "undo_tabs_users.hh"

using namespace blender;
int main()
{
  Main main;
  Scene s;
  s.id = {1, ID_SCE};
  main.ids.append(&s.id);
  std::vector<Object> objects(29339);
  uint32_t uid = 2;
  for (Object &ob : objects) {
    ob.id.session_uid = uid++;
    main.ids.append(&ob.id);
  }
  Mesh mesh;
  mesh.id = {uid++, ID_ME};
  main.ids.append(&mesh.id);
  objects[0].data = &mesh.id;
  ID brush{0, ID_BR, 0, ID_TAG_NO_MAIN};
  s.id.edge = &brush;
  UndoTopology projection;
  UndoOwnerMap map;
  auto miss = [&]() {
    assert(!projection.match(&main) && projection.cacheable() && map.users == 1);
    projection.remember(&map);
  };
  miss();
  calls = 0;
  objects[5].x = 3;
  Set<uint32_t> editing;
  trace_appends = 0;
  FixtureClock profile;
  UndoOwnerMap *hit = projection.match(&main, &editing);
  profile.mark("owner_match");
  assert(trace_appends == 0 && edit_checks == 1 && editing.contains(mesh.id.session_uid));
  assert(hit == &map && calls == 1 && map.users == 3); /* Only the scene used the walker. */
  BKE_undo_owner_map_free(hit);
  UndoWalkIDs walk;
  objects[4].mode = 1;
  assert(projection.match(&main, nullptr, &walk) == &map);
  assert(walk.writer_ids == main.ids);
  assert(!walk.sessions.is_empty() && walk.entries.size() == main.ids.size());
  assert(walk.entries[5].id == &objects[4].id && walk.entries[5].uid == objects[4].id.session_uid);
  BKE_undo_owner_map_free(&map);
  {
    std::vector<UndoPlainTrace> rows;
    Set<uint32_t> projected_edit;
    UndoWalkIDs projected;
    for (ID *id : main.ids) {
      rows.push_back(UndoPlainTrace::read<UndoTopology>(id, true));
    }
    assert(UndoTopology::verify_projection(&main, rows));
    rows.back().uid++;
    assert(!UndoTopology::verify_projection(&main, rows));
    rows.back().uid--;
    assert(projection.match(&main, &projected_edit, &projected, nullptr, &rows) == &map);
    assert(projected_edit == editing && projected.writer_ids == walk.writer_ids);
    assert(projected.sessions == walk.sessions && projected.offsets == walk.offsets);
    assert(projected.entries.size() == walk.entries.size());
    for (size_t i = 0; i < walk.entries.size(); ++i) {
      assert(projected.entries[i].id == walk.entries[i].id);
      assert(projected.entries[i].uid == walk.entries[i].uid);
    }
    BKE_undo_owner_map_free(&map);
  }
  objects[4].mode = 0;
  {
    UndoTopology endpoints;
    UndoOwnerMap a, b;
    a.single_scene = b.single_scene = 1;
    assert(!endpoints.match(&main));
    endpoints.remember(&a);
    objects[5].parent = &objects[9].id;
    assert(!endpoints.match(&main));
    endpoints.remember(&b);
    for (int i = 0; i < 10; ++i) {
      objects[5].parent = (i % 2) ? &objects[9].id : nullptr;
      UndoOwnerMap *found = endpoints.match(&main);
      assert(found == (i % 2 ? &b : &a));
      BKE_undo_owner_map_free(found);
    }
    endpoints.clear();
    assert(a.users == 1 && b.users == 1);
  }
  objects[5].parent = &objects[9].id;
  miss();
  objects[5].parent = &objects[8].id;
  miss();
  mesh.key = &objects[10].id;
  miss();
  s.lane = true;
  miss();
  objects[12].id.linked = true;
  miss();
  IDProperty root;
  auto &child = root.data.group.emplace_back().data.group.emplace_back();
  child.type = IDP_ARRAY;
  child.subtype = IDP_INT;
  objects[20].id.properties = &root;
  assert(UndoTopology::plain_links(&objects[20].id, [](void *) {}));
  child.subtype = IDP_GROUP;
  assert(!UndoTopology::plain_links(&objects[20].id, [](void *) {}));
  child.type = IDP_ID;
  assert(!UndoTopology::plain_links(&objects[20].id, [](void *) {}));
  objects[20].id.edge = &objects[10].id;
  calls = 0;
  miss();
  assert(calls == 3); /* Linked IDs use the same walker as the owner map. */
  map.shared = 1;
  objects[0].id.name = "OBRenamed";
  miss();
  map.shared_name.name = "Renamed";
  {
    std::vector<UndoPlainTrace> rows;
    for (ID *id : main.ids) {
      rows.push_back(UndoPlainTrace::read<UndoTopology>(id, false));
    }
    assert(projection.large_document());
    assert(projection.match(&main, nullptr, nullptr, nullptr, &rows) == &map);
    BKE_undo_owner_map_free(&map);
    objects[0].id.name = "OBChanged";
    assert(!projection.match(&main, nullptr, nullptr, nullptr, &rows));
    objects[0].id.name = "OBRenamed";
    projection.remember(&map);
  }
  std::swap(main.ids[3], main.ids[4]);
  miss();
  Set<ID *> present;
  assert(!UndoTopology::links_present(&objects[0].id, present));
  present.add(&mesh.id);
  assert(UndoTopology::links_present(&objects[0].id, present));
  assert(!UndoTopology::links_present(&objects[20].id, present));
  assert(!UndoTopology::links_present(&objects[5].id, present));
  present.add(&objects[8].id);
  assert(UndoTopology::links_present(&objects[5].id, present));
  /* The final fold must not walk all 29,339 ordinary owners. */
  s.id.edge = &objects[0].id;
  s.id.cb_flag = IDWALK_CB_USER_ONE;
  objects[20].id.cb_flag = IDWALK_CB_USER;
  ID *slots[] = {&objects[8].id, &objects[8].id};
  mesh.mat = slots;
  mesh.totcol = 2;
  mesh.id.fake = 1;
  mesh.id.tag |= ID_TAG_EXTRAUSER;
  mesh.id.us = 998;
  for (int i = 0; i < 2; ++i) {
    calls = 0;
    FixtureClock users;
    undo_tabs_fold_users(&main);
    users.mark("users");
    assert(calls == 3); /* Scene, linked object and custom property owner. */
    assert(mesh.id.us == 2 && objects[0].id.us == 1 && s.id.us == 1);
    assert(objects[10].id.us == 2 && objects[8].id.us == 2); /* parent is not a user */
  }
  /* Post-link publication must count and validate in one traversal,
   * even on a hit with a silently corrupted user count. */
  brush.session_uid = uid++;
  brush.tag = 0;
  brush.edge = &mesh.id;
  brush.cb_flag = IDWALK_CB_USER;
  main.ids.append(&brush);
  for (int i = 0; i < 2; ++i) {
    main_visits = calls = 0;
    mesh.id.us = -42;
    objects[8].id.us = 999;
    UndoUserFold users;
    UndoOwnerMap *result = projection.match(&main, nullptr, nullptr, &users);
    assert(main_visits == int(main.ids.size()) && calls == 6);
    assert(users.other.size() == 3 && users.counted.size() == 5);
    assert(mesh.id.us == 3 && objects[0].id.us == 1 && s.id.us == 1);
    assert(objects[10].id.us == 2 && objects[8].id.us == 2);
    if (!i) {
      assert(!result);
      projection.remember(&map);
    }
    else {
      assert(result == &map);
      BKE_undo_owner_map_free(result);
    }
  }
  /* The library projection includes never-undo types, independent of reach. */
  ID lib{uid++, ID_LI};
  main.ids.append(&lib);
  brush.linked = true;
  objects[12].mode = 1;
  UndoWalkIDs collected;
  projection.match(&main, nullptr, &collected);
  assert(!collected.sessions.is_empty() && collected.linked_ids.size() == 2);
  assert(collected.linked_ids[0] == &objects[12].id && collected.linked_ids[1] == &brush);
  assert(collected.writer_ids.size() == main.ids.size() - 3);
  assert(collected.entries.size() == collected.writer_ids.size());
  /* Recompute linked users from slot occurrences without promoting a link. */
  slots[0] = slots[1] = &objects[12].id;
  objects[12].id.tag = 1024;
  for (int n : {2, 0, 1, 2}) {
    mesh.totcol = n;
    undo_tabs_fold_users(&main);
    assert(objects[12].id.us == n && objects[12].id.tag == 1024);
  }
  objects[0].id.session_uid = 0;
  assert(!projection.match(&main) && !projection.cacheable() && map.users == 1);
}
