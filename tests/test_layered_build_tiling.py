# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Manifest tiling must reach the shader inputs of each new layer."""

import sys
from types import SimpleNamespace as NS
from unittest.mock import MagicMock

import pytest

for name in ("bpy_extras.image_utils", "bpy_extras.io_utils", "bpy.utils.previews"):
    sys.modules.setdefault(name, MagicMock(name=name))

from mixar.modules.paint.layered_build import builder, procedural_layer  # noqa: E402
from mixar.modules.paint.core.io.connections.layer_connections_channel import process_procedural_channel  # noqa: E402
from mixar.modules.paint.core.node.get_nodes import get_layer_source  # noqa: E402


def _build(monkeypatch, detail_inputs):
    mp = NS(layers=[], active_layer_index=0)
    tree = NS(mp=mp, nodes={})
    node = NS(node_tree=tree)

    def add_layer(label):
        layer = NS(name=label, id_data=tree, group_node=label, trash_group_node="", mapping="Mapping")
        layer.path_from_id = lambda: f"mp.layers[{mp.layers.index(layer)}]"
        mp.layers.insert(0, layer)
        mapping = NS(inputs=[None, None, None, NS(default_value=(1.0, 1.0, 1.0))])
        tree.nodes[label] = NS(
            type="GROUP", inputs={".uniform_scale_value": NS(default_value=1.0)},
            node_tree=NS(nodes={"Mapping": mapping}),
        )
        return layer

    def add_detail(mode, material_id):
        layer = add_layer(material_id)
        layer.source, layer.source_group = "Metal", ""
        source = NS(inputs=detail_inputs)
        source.outputs = {"Base Color": NS(node=source)}
        tree.nodes[material_id].node_tree.nodes[layer.source] = source

    monkeypatch.setattr(builder, "bpy", MagicMock())
    monkeypatch.setattr(builder, "get_active_mpaint_node", lambda obj=None: node)
    monkeypatch.setattr(builder, "build_base_pbr_layer", lambda spec, obj: add_layer(spec["name"]))
    monkeypatch.setattr(builder, "commit_mp_material", MagicMock())
    monkeypatch.setattr(procedural_layer, "get_active_mpaint_node", lambda: node)
    monkeypatch.setattr(procedural_layer, "get_registry", MagicMock())
    monkeypatch.setattr(procedural_layer, "bpy", MagicMock())
    procedural_layer.bpy.ops.layers.add_custom_procedural_layer.side_effect = add_detail

    manifest = {
        "scale": {"base_tiling": 2.0},
        "layers": [
            {"index": 0, "type": "PBR", "name": "Base", "scale_multiplier": 0.25},
            {"index": 1, "type": "PROCEDURAL", "name": "Detail", "scale_multiplier": 1.5,
             "material": {"script": "pass"}},
        ],
    }
    builder.build_layered_material(manifest, NS(type="MESH"))
    return tree


@pytest.mark.parametrize("name, expected", [("Base", 0.5), ("Detail", 3.0)])
def test_manifest_tiling_reaches_layer_inputs(monkeypatch, name, expected):
    tree = _build(monkeypatch, {"Vector": NS()})
    layer = next(layer for layer in tree.mp.layers if layer.name == name)
    group = tree.nodes[name]
    assert layer.enable_uniform_scale
    assert layer.uniform_scale_value == expected
    assert group.inputs[".uniform_scale_value"].default_value == expected
    assert group.node_tree.nodes["Mapping"].inputs[3].default_value == (expected,) * 3


@pytest.mark.parametrize("has_vector, expected", [(False, 15.0), (True, 5.0)])
def test_tiling_reaches_procedural_source_once(monkeypatch, has_vector, expected):
    inputs = {"Scale": NS(type="VALUE", is_linked=False, default_value=5.0)}
    if has_vector:
        inputs["Vector"] = NS()
    tree = _build(monkeypatch, inputs)
    detail = tree.mp.layers[0]
    ctx = NS(tree=tree.nodes[detail.group_node].node_tree, source=get_layer_source(detail))
    color, _ = process_procedural_channel(ctx, None, NS(name="Color", type="RGB"), None, None)
    assert color.node.inputs["Scale"].default_value == expected
