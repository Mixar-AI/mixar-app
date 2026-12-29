# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later

"""Exercise production capture and ordering with small in-memory graphs."""

import re
import runpy
from pathlib import Path

HERE = Path(__file__).parent
BUILDER = HERE.parents[1] / "src/source/blender/depsgraph/intern/builder"
native = runpy.run_path(str(HERE / "test_undo_structural.py"))["native"]


def overlay(name):
    source = (BUILDER / name).read_text()
    return re.sub(r'^#include "(?!graph_patch_(?:order|diff|certificate)\.hh).*"$|^#pragma once$',
                  "", source, flags=re.M)


def graph():
    # The actual find_id_node counts misses while patch_probe is active.
    # A pure map stub here would mask a failed seed.
    lookup = (BUILDER.parent / "depsgraph.cc").read_text()
    return [
        '#include "graph_order_stubs.hh"',
        overlay("graph_patch.hh"),
        "namespace blender::deg {",
        lookup[lookup.index("IDNode *Depsgraph::find_id_node"):lookup.index("IDNode *Depsgraph::add_id_node")],
        "}",
    ]


def test_graph_seeding(tmp_path):
    view = (BUILDER / "deg_builder_relations_view_layer.cc").read_text()
    inputs = (BUILDER / "graph_patch_inputs.cc").read_text()
    flat = (BUILDER / "graph_patch_flat.cc").read_text()
    parts = graph() + [
        overlay("graph_patch_traversal.hh"),
        "namespace blender::deg {",
        "void DepsgraphRelationBuilder::build_view_layer(Scene *scene, ViewLayer *view_layer, int) {",
        view[view.index("  if (patch::Snapshot *probe"):view.index("  else\n  /* MIXAR graph patch end */")],
        "build_view_layer_collections(view_layer); } }",
        '#include "graph_seed_work.hh"',
        "namespace blender::deg::patch {",
        flat[flat.index("const char *memberships("):],
        "namespace blender::deg::patch {",
        inputs[inputs.index("namespace {", inputs.index("void Scan::target")):],
    ]
    native(tmp_path, "\n".join(parts))


def test_relation_order(tmp_path):
    units = overlay("graph_patch_units.cc")
    parts = graph() + [
        overlay("graph_patch_traversal.hh"),
        overlay("graph_patch_order.cc"),
        overlay("graph_patch_producers.cc"),
        units[:units.index("const char *prepare_units")] + "\n}",
        '#include "graph_order_work.hh"',
    ]
    native(tmp_path, "\n".join(parts))


def test_arriving_mesh(tmp_path):
    owners = overlay("graph_patch_owners.cc")
    code = owners[owners.index("IDNode *input_node("):owners.index("const char *preflight")]
    native(tmp_path, "\n".join(graph()) + r"""
namespace blender {
struct Mesh {
  ID id{ID_ME};
  bool key = false, texcomesh = false;
  AnimData *adt = nullptr;
};
namespace deg::patch {
bool animation(const AnimData *adt) { return adt != nullptr; }
namespace {
""" + code + r"""
void test()
{
  Snapshot now;
  now.reset(1);
  now.probe = std::make_unique<Depsgraph>();
  Plan plan;
  Mesh mesh;
  IDNode node{};
  node.id_orig = &mesh.id;
  node.id_orig_session_uid = 7;
  node.is_visible_on_build = true;
  now.probe->id_hash[&mesh.id] = &node;
  now.index.add(&mesh.id, 0);
  now.rows.append({&mesh.id, {7, Kind::Opaque}});
  auto safe = [&] { return mesh_safe(now, plan, &mesh.id); };
  assert(!safe());
  plan.arriving.add(7);
  assert(safe() && input_node(now, plan, now.rows.first()) == &node);
  for (bool *flag : {&mesh.key, &mesh.texcomesh, &mesh.id.lib, &mesh.id.override_library}) {
    *flag = true;
    assert(!safe());
    *flag = false;
  }
  node.is_visible_on_build = false;
  assert(!safe());
  node.is_visible_on_build = true;
  node.id_orig_session_uid = 8;
  assert(!safe());
  node.id_orig_session_uid = 7;
  plan.arriving.clear();
  now.rows.first().node = &node;
  assert(safe());
}
}  // namespace deg::patch
}  // namespace blender
int main() { blender::deg::patch::test(); }
""")


def test_shared_image_capture(tmp_path):
    inputs = overlay("graph_patch_inputs.cc")
    scan = overlay("graph_patch_scan.hh")
    pinned = scan[scan.index("  bool pinned("):scan.index("  bool shader_supported(")]
    image = inputs[inputs.index("void Scan::image("):inputs.index("/* build_object_data_geometry_datablock")]
    native(tmp_path, "\n".join(graph()) + r"""
namespace blender::deg::patch {
struct DepsgraphNodeBuilder {
  ID *built = nullptr;
  void build_id(ID *id) { built = id; }
};
struct Scan : DepsgraphNodeBuilder {
  Snapshot s;
  Snapshot *previous = nullptr;
  Vector<ID *> residual_roots;
  int drains = 0, props = 0;
  void drain() { ++drains; push(*built, Kind::Opaque); }
  void properties(ID &) { ++props; }
  void push(ID &id, Kind kind) {
    s.index.add(&id, s.rows.size());
    s.rows.append({&id, {id.session_uid, kind}});
  }
  void image(ID &id);
""" + pinned + "};\n" + image + r"""
void test()
{
  ID image{ID_IM};
  image.session_uid = 10;
  Scan old;
  old.s.reset(1);
  old.push(image, Kind::Opaque);
  for (bool reused_address : {false, true}) {
    Scan next;
    next.s.reset(1);
    next.previous = &old.s;
    image.session_uid = reused_address ? 11 : 10;
    next.image(image);
    next.image(image);
    assert(next.s.rows.size() == 1);
    assert(next.s.rows.first().shape.kind == (reused_address ? Kind::Image : Kind::Opaque));
    assert(next.drains == !reused_address && next.props == reused_address);
    assert(next.residual_roots.size() == !reused_address);
  }
}
}  // namespace blender::deg::patch
int main() { blender::deg::patch::test(); }
""")
