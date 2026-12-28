/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#include "graph_patch_stack.hh"

#include <cassert>
#include <cstdint>
#include <string>
#include <vector>

using namespace blender::deg::patch;

struct ID {
  uint32_t session_uid;
};

struct Modifier {
  Modifier *next = nullptr;
  int type;
  unsigned mode;
  const char *name;
  void *runtime = nullptr;
  ID *target = nullptr;
};

template<class T>
concept ScalarField = requires(StackRecord record, T v) { record.value(v); };
static_assert(!ScalarField<Modifier> && !ScalarField<Modifier *> && !ScalarField<void *>);

std::string capture(Modifier *head)
{
  StackRecord r;
  for (auto *md = head; md; md = md->next) {
    r.modifier(*md);
    r.target(md->target);
  }
  return r.bytes;
}

struct Owner {
  bool node = false, checked = false, checking = false;
  std::vector<Owner *> dependencies;
};

int main()
{
  struct List {
    bool empty = true;
    bool is_empty() const { return empty; }
    std::vector<ID *> entries;
    const auto &values() const { return entries; }
  };
  struct Dependencies {
    List ids, objects_info;
    bool needs_own_transform, needs_active_camera, needs_scene_render_params, time_dependent;
  } deps{};
  int accepted = local_dependencies(deps);
  for (bool *flag : {&deps.needs_own_transform, &deps.needs_active_camera,
                     &deps.needs_scene_render_params, &deps.time_dependent}) {
    *flag = true;
    accepted += local_dependencies(deps);
    *flag = false;
  }
  deps.ids.empty = false;
  accepted += local_dependencies(deps);
  assert(accepted == 1);
  ID material{1}, mesh{2};
  auto boundary = [&] { return group_boundary(deps, [&](ID &id) { return &id == &material; }); };
  deps.ids.entries = {&material};
  deps.needs_own_transform = true;
  assert(boundary());
  deps.ids.entries.push_back(&mesh);
  assert(!boundary());
  deps.ids.entries.pop_back();
  for (bool *flag : {&deps.needs_active_camera, &deps.needs_scene_render_params, &deps.time_dependent}) {
    *flag = true;
    assert(!boundary());
    *flag = false;
  }
  deps.objects_info.empty = false;
  assert(!boundary());
  int tree, other;
  assert(group_link_safe(&tree, nullptr, false));
  assert(group_link_safe(&tree, &tree, true));
  assert(!group_link_safe(&tree, &tree, false));
  assert(!group_link_safe(&tree, &other, true));
  assert(!group_link_safe(&tree, &other, false));
  ID a{17}, b{18};
  std::string name("Wrap");
  Modifier wrap{nullptr, 2, 1, "Wrap", &a, &a}, sub{&wrap, 1, 1, "Smooth"};
  Modifier reread{nullptr, 2, 1, name.c_str(), nullptr, &a};
  Modifier first{&reread, 1, 1, "Smooth", &b};
  const auto old = capture(&sub);
  assert(old == capture(&first));
  reread.target = &b;
  assert(old != capture(&first));
  reread.target = &a;
  first.mode = 0;
  assert(old != capture(&first));
  first.mode = 1;
  reread.name = "Wrapped";
  assert(old != capture(&first));

  auto inputs = [](Owner &owner, auto visit) {
    for (Owner *source : owner.dependencies)
      if (!visit(*source))
        return false;
    return true;
  };
  Owner x, y, z, retained;
  retained.node = true;
  x.dependencies = {&y, &z};
  y.dependencies = {&z};
  z.dependencies = {&x};
  assert(!check_inputs(x, inputs));
  z.dependencies = {&retained};
  assert(check_inputs(x, inputs));
  assert(y.checked && z.checked && !retained.checked);
  std::vector<Owner> chain(130);
  for (int i = 0; i < 129; ++i)
    chain[i].dependencies.push_back(&chain[i + 1]);
  assert(!check_inputs(chain.front(), inputs));
}
