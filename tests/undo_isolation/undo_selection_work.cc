/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "undo_work_scene.hh"

using namespace blender;
int main()
{
  Object object{ID(1)};
  constexpr int count = 30000;
  Bases bases;
  bases.resize(count);
  for (int i = 0; i < count; i++) {
    bases[i].object = &object;
    bases[i].next = i + 1 < count ? &bases[i + 1] : nullptr;
  }
  {
    undo_tabs::SelectionPlan plan;
    Set<Object *> visibility;
    plan.restrictions.append({&bases[0], BASE_HIDDEN});
    assert(plan.allows_hide(object));
    assert(undo_tabs::validate_restriction(plan.restrictions[0], visibility));
    assert(visibility.contains(&object));
    assert(!undo_tabs::validate_restriction({&bases[0], BASE_HIDDEN | BASE_ENABLED_RENDER},
                                           visibility));
  }
  ViewLayer layer{nullptr, &bases[0], &bases};
  int editor = 0;
  Scene scene;
  scene.view_layers = {&layer, &layer + 1};
  scene.ed = &editor;
  ToolSettings tool{};
  scene.toolsettings = &tool;
  auto *dna = const_cast<SDNA *>(DNA_sdna_current_get());
  SDNA::Struct particle{};
  dna->structs.resize(9);
  dna->structs[8] = &particle;
  for (size_t header : {24, 32}) {
    std::vector<char> bytes;
    auto block = [&](int type, const auto &value) {
      const auto start = bytes.size();
      bytes.resize(start + header + sizeof(value));
      char *h = bytes.data() + start;
      uint64_t old = uint64_t(&value), len = sizeof(value), one = 1;
      if (type == 1) {
        int code = ID_SCE;
        memcpy(h, &code, 4);
      }
      memcpy(h + (header == 32 ? 4 : 16), &type, 4);
      memcpy(h + 8, &old, 8);
      memcpy(h + (header == 32 ? 16 : 4), &len, header == 32 ? 8 : 4);
      memcpy(h + (header == 32 ? 24 : 20), &one, header == 32 ? 8 : 4);
      memcpy(h + header, &value, len);
      return start + header;
    };
    block(1, scene);
    const auto active = block(6, layer) + offsetof(ViewLayer, basact);
    size_t last = 0;
    for (const Base &base : bases) {
      last = block(5, base) + offsetof(Base, flag);
    }
    const auto settings = block(8, tool);
    const auto end = block(7, editor);
    auto target = bytes;
    target[header + offsetof(Scene, runtime)] ^= 1;
    target[header + offsetof(Scene, depsgraph_hash)] ^= 1;
    uint64_t dest = uint64_t(&bases.back());
    memcpy(target.data() + active, &dest, 8);
    target[last] = 1;
    target[active - offsetof(ViewLayer, basact) + offsetof(ViewLayer, flag)] = VIEW_LAYER_RENDER;
    target[settings + offsetof(ToolSettings, particle)] = 1;
    std::vector<Chunk> a, b;
    auto split = [&](std::vector<Chunk> &chunks, const std::vector<char> &data) {
      size_t at = 0;
      while (at < data.size()) {
        size_t next = std::min(data.size(), at + 16384);
        for (size_t boundary : {active + 1, last + 1}) {
          if (at < boundary && boundary < next) {
            next = boundary;
          }
        }
        chunks.push_back({nullptr, 69, data.data() + at, next - at});
        at = next;
      }
      for (size_t i = 1; i < chunks.size(); ++i) {
        chunks[i - 1].next = &chunks[i];
      }
    };
    split(a, bytes);
    split(b, target);
    undo_tabs::SelectionPlan clean;
    visits = 0;
    assert(!undo_tabs::prove_selection(scene, {a.data(), a.data()}, clean));
    assert(!clean.changed() && visits == 0);
    target[last + 1] ^= 1;
    undo_tabs::SelectionPlan hide;
    assert(!undo_tabs::prove_selection(scene, {a.data(), b.data()}, hide));
    assert(hide.allows_hide(object));
    target[last + 1] ^= 1;
    for (const auto offset :
         {end, last + 1, active - 1, settings + offsetof(ToolSettings, linked)})
    {
      target[offset] ^= (offset == last + 1 ? 2 : 1);
      undo_tabs::SelectionPlan reject;
      assert(undo_tabs::prove_selection(scene, {a.data(), b.data()}, reject));
      assert(layer.basact == &bases.front() && !bases.back().flag);
      target[offset] ^= (offset == last + 1 ? 2 : 1);
    }
    dest = 0x123;
    memcpy(target.data() + active, &dest, 8);
    undo_tabs::SelectionPlan invalid;
    assert(undo_tabs::prove_selection(scene, {a.data(), b.data()}, invalid));
    dest = uint64_t(&bases.back());
    memcpy(target.data() + active, &dest, 8);
    for (bool redo : {true, false}) {
      undo_tabs::SelectionPlan plan;
      visits = 0;
      assert(!undo_tabs::prove_selection(
          scene, {redo ? a.data() : b.data(), redo ? b.data() : a.data()}, plan));
      assert(plan.toggle.size() == 1 && plan.active.size() == 1 && visits == 1);
      plan.apply();
      assert(layer.basact == (redo ? &bases.back() : &bases.front()));
      assert(bases.back().flag == int(redo));
      assert(layer.flag == int(redo) && !tool.particle.object);
    }
  }
}
