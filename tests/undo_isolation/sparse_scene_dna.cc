/* SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* Exercise the production snapshot with Blender's current SDNA and real C++ layouts. */
#include <cstdio>
#include <vector>

#include "BLI_listbase.hh"
#include "DNA_anim_types.h"
#include "DNA_collection_types.h"
#include "DNA_genfile.h"
#include "DNA_layer_types.h"
#include "DNA_scene_types.h"
#include "DNA_sdna_types.h"
#include "DNA_sequence_types.h"
#include <unordered_map>

namespace blender {
#include "sparse_scene_transfer.hh"
#include "sparse_scene_verify.inc"

struct Fixture {
  Scene scene{};
  Collection master{};
  CollectionObject member{};
  CollectionChild child{};
  ViewLayer layer{};
  LayerCollection root{};
  ViewLayerAOV aov{};
  ViewLayerLightgroup group{};
  Base first{}, last{};
  IDProperty props{}, nested{}, bytes{};
  IDPropertyUIDataInt ui{};
  int payload[2] = {3, 5};
  SceneCompositorEffect effect{};
  TimeMarker marker{};

  Fixture()
  {
    scene.id.properties = &props;
    props.type = IDP_GROUP;
    props.data.group = {&nested, &nested};
    nested.type = IDP_INT;
    nested.ui_data = &ui.base;
    scene.compositor_effects = {&effect, &effect};
    effect.system_properties = &bytes;
    bytes.type = IDP_ARRAY;
    bytes.subtype = IDP_INT;
    bytes.len = 2;
    bytes.data.pointer = payload;
    scene.markers = {&marker, &marker};
    scene.master_collection = &master;
    master.gobject = {&member, &member};
    master.children = {&child, &child};
    scene.view_layers = {&layer, &layer};
    layer.layer_collections = {&root, &root};
    root.collection = &master;
    layer.active_collection = &root;
    layer.aovs = {&aov, &aov};
    layer.active_aov = &aov;
    layer.lightgroups = {&group, &group};
    layer.active_lightgroup = &group;
    layer.object_bases = {&first, &last};
    first.next = &last;
    last.prev = &first;
    layer.basact = &last;
  }
};

int run()
{
  if (!deg::transfer_test())
    return 8;
  Fixture original, copy;
  const SceneSnapshot reference(original.scene, "reference");
  const SceneSnapshot candidate(copy.scene, "candidate");
  if (!reference.valid || !candidate.valid || !reference.compare(candidate)) {
    return 1;
  }

  /* Independent allocations must compare equal. Each isolated change must be detected. */
  auto detects = [&](auto &field, auto value) {
    const auto saved = field;
    field = value;
    const SceneSnapshot changed(copy.scene, "changed");
    field = saved;
    return changed.valid && !reference.compare(changed);
  };
  if (!detects(copy.scene.r.cfra, 42) ||
      !detects(copy.layer.eevee.ambient_occlusion_distance, 5.0f) ||
      !detects(copy.root.local_collections_bits, 3) || !detects(copy.member.sort_index, 9) ||
      !detects(copy.child.sort_index, 5) || !detects(copy.aov.name[0], 'A') ||
      !detects(copy.group.name[0], 'G') || !detects(copy.first.flag, BASE_SELECTED) ||
      !detects(copy.layer.basact, &copy.first) || !detects(copy.nested.data.val, 42) ||
      !detects(copy.ui.max, 44) || !detects(copy.payload[1], 6) ||
      !detects(copy.marker.frame, 12) ||
      !detects(copy.effect.node_group, reinterpret_cast<bNodeTree *>(&copy)))
  {
    return 2;
  }

  /* Editing's constructor owns sequencer runtime state. Exercise the DNA strip
   * traversal directly without linking editors or constructing that runtime. */
  SceneSnapshot probe(copy.scene, "editing");
  unsigned char editing[sizeof(Editing)]{};
  probe.scalars("Editing", editing, sizeof(Editing));
  probe.capture("SceneRenderView", SceneRenderView{});
  if (!probe.valid) {
    return 9;
  }
  Strip a{}, b{};
  SolidColorVars color{};
  a.type = STRIP_TYPE_COLOR;
  a.effectdata = &color;
  BrightContrastModifierData modifier{};
  modifier.modifier.type = eSeqModifierType_BrightContrast;
  a.modifiers = {&modifier.modifier, &modifier.modifier};
  a.next = &b;
  b.prev = &a;
  b.input1 = &a;
  StripData data{};
  StripTransform transform{};
  data.transform = &transform;
  a.data = &data;
  auto sequence = [&]() {
    SceneSnapshot result(copy.scene, "strips");
    SceneSnapshot::StripMap indices;
    ListBaseT<Strip> list{&a, &b};
    result.index_strips(list, indices);
    result.strips(list, indices);
    return result;
  };
  const auto before = sequence();
  b.input1 = nullptr;
  const auto after = sequence();
  if (!before.valid || !after.valid || before.compare(after)) {
    return 7;
  }
  b.input1 = &a;
  modifier.bright = 0.5f;
  const auto bright = sequence();
  if (!bright.valid || before.compare(bright)) {
    return 10;
  }
  copy.last.prev = nullptr;
  if (SceneSnapshot(copy.scene, "broken_prev").valid) {
    return 3;
  }
  copy.last.prev = &copy.first;
  copy.layer.object_bases.last_ = &copy.first;
  if (SceneSnapshot(copy.scene, "broken_tail").valid) {
    return 4;
  }
  copy.layer.object_bases.last_ = &copy.last;
  copy.layer.basact = &original.first;
  if (SceneSnapshot(copy.scene, "broken_active").valid) {
    return 5;
  }
  SceneSnapshot bad_type(original.scene, "missing");
  bad_type.capture("UnknownType", original.first);
  SceneSnapshot bad_size(original.scene, "size");
  bad_size.capture("Scene", original.first);
  return bad_type.valid || bad_size.valid ? 6 : 0;
}
}  // namespace blender

int main()
{
  return blender::run();
}
