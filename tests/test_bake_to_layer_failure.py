# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""A failed or cancelled "Bake to layer" says so and puts the artist's scene back.

``bake_to_entity`` runs for real around a fake mesh, node tree and image
collection; only Blender's bake operator, the scene settings snapshot and the
layer creation are stand-ins.
"""

import sys
from types import SimpleNamespace as NS
from unittest.mock import MagicMock

import pytest

# The paint package imports these; the root conftest does not stub them.
for _name in ("bpy_extras.image_utils", "bpy_extras.io_utils", "bpy.utils.previews"):
    sys.modules.setdefault(_name, MagicMock(name=_name))

from mixar.modules.paint.ui.bake.entity import bake_to_entity as bake  # noqa: E402
from mixar.modules.paint.ui.bake.entity import bake_to_entity_helpers as helpers  # noqa: E402
from mixar.modules.paint.ui.bake.entity import bake_to_entity_nodes as bake_nodes  # noqa: E402
from mixar.modules.paint.ui.bake.utils import bake_common, bake_execution, bake_image_config  # noqa: E402

OUT_OF_MEMORY = "Error: System is out of GPU and shared host memory"


class _Vector(tuple):
    def copy(self):
        return self


class _Props(dict):
    """The bake settings: attribute and item access, unset ones are falsy."""

    __getattr__ = dict.get
    __setattr__ = dict.__setitem__


class _Images(list):
    def new(self, name, **_options):
        image = NS(name=name, colorspace_settings=NS(name=""), generated_color=None)
        self.append(image)
        return image


class _Nodes(list):
    def new(self, kind):
        node = MagicMock(name=kind, bl_idname=kind, image=None, node_tree=None)
        self.append(node)
        return node


class _Scene:
    """One painted mesh with a second material, ready to bake."""

    def __init__(self, monkeypatch, bake_type):
        self.images = _Images()
        self.nodes = _Nodes()
        self.surface = NS(from_socket="painted shader")
        self.links = []
        output = NS(inputs=[NS(links=[self.surface])])
        self.material = NS(name="Painted", node_tree=NS(
            nodes=self.nodes, links=NS(new=lambda a, b: self.links.append((a, b)))))
        self.uvs = [NS(uv=_Vector((0.1 * i, 0.2))) for i in range(6)]
        self.modifier = NS(type="ARRAY", show_render=True, show_viewport=True)
        self.mesh = NS(name="Car", modifiers=[self.modifier], data=NS(
            materials=[self.material, NS(name="Glass")],
            polygons=[NS(loop_indices=(0, 1, 2), material_index=0),
                      NS(loop_indices=(3, 4, 5), material_index=1)]))
        self.samples = 128
        self.make_layer = MagicMock(return_value=0)
        self.bake = MagicMock(return_value={"FINISHED"})
        self.props = _Props(type=bake_type, name="Map", uv_map="UVMap", bake_device="CPU",
                            samples=1, width=8, height=8, margin=5, max_ray_distance=0,
                            target_type="LAYER", normalize=True)

        bpy = MagicMock()
        bpy.data.images = self.images
        bpy.ops.object.bake = self.bake
        for module in (bake, bake_nodes, bake_execution, bake_image_config):
            monkeypatch.setattr(module, "bpy", bpy)
        self.cycles = bpy.context.scene.cycles

        node = MagicMock()
        node.node_tree.mp.channels = []
        stubs = {
            "get_active_material": lambda: self.material,
            "get_active_mpaint_node": lambda: node,
            "get_active_object": lambda: self.mesh,
            "validate_bake_inputs": lambda *args: "",
            "get_bakeable_objs": lambda *args: ([self.mesh], ""),
            "get_root_height_channel": lambda mp: None,
            "setup_objects_for_bake": lambda *args: ([self.mesh], []),
            "setup_cavity_vertex_colors": lambda *args: None,
            "cleanup_temp_vertex_colors": lambda *args: None,
            "remember_before_bake": lambda *args, **kwargs: {"samples": self.samples},
            "prepare_bake_settings": lambda *args, **kwargs: setattr(self, "samples", 1),
            "recover_bake_settings": lambda book, *args, **kwargs: setattr(
                self, "samples", book["samples"]),
            "handle_main_image_result": self.make_layer,
            "store_bake_info": lambda *args: None,
            "check_mp_linear_nodes": lambda *args, **kwargs: None,
            "reconnect_mp_nodes": lambda *args: None,
            "rearrange_mp_nodes": lambda *args: None,
        }
        for name, stub in stubs.items():
            monkeypatch.setattr(bake, name, stub)
        monkeypatch.setattr(helpers, "get_uv_layers", lambda ob: {"UVMap": NS(data=self.uvs)})
        monkeypatch.setattr(helpers, "Vector", _Vector)
        monkeypatch.setattr(bake_common, "get_problematic_modifiers", lambda ob: ob.modifiers)
        monkeypatch.setattr(bake_nodes, "get_active_mat_output_node", lambda tree: output)
        monkeypatch.setattr(bake_nodes, "get_node_tree_lib", lambda name: None)
        monkeypatch.setattr(bake_execution, "get_pointiness_image_minmax_value", lambda im: (0, 1))
        self.output = output

    def state(self):
        return ([tuple(loop.uv) for loop in self.uvs],
                [face.material_index for face in self.mesh.data.polygons],
                self.modifier.show_render, self.samples, list(self.nodes))


def _assert_failed_cleanly(scene, before, result, reason):
    assert "Bake failed" in result["message"] and reason in result["message"]
    assert scene.state() == before
    assert scene.links[-1] == ("painted shader", scene.output.inputs[0])
    assert scene.images == []
    scene.make_layer.assert_not_called()


@pytest.mark.parametrize("device, attempts", [("CPU", 1), ("GPU", 2)])
def test_error_is_reported_and_the_scene_restored(monkeypatch, device, attempts):
    scene = _Scene(monkeypatch, "AO")
    scene.props.bake_device = device
    scene.bake.side_effect = RuntimeError(OUT_OF_MEMORY)
    before = scene.state()
    result = bake.bake_to_entity(scene.props)
    _assert_failed_cleanly(scene, before, result, OUT_OF_MEMORY)
    assert scene.bake.call_count == attempts


@pytest.mark.parametrize("device", ["CPU", "GPU"])
def test_cancel_is_a_failure_and_is_not_retried(monkeypatch, device):
    scene = _Scene(monkeypatch, "AO")
    scene.props.bake_device = device
    scene.bake.return_value = {"CANCELLED"}
    before = scene.state()
    result = bake.bake_to_entity(scene.props)
    _assert_failed_cleanly(scene, before, result, "Cancelled")
    assert scene.bake.call_count == 1


def test_cancel_in_the_normalizing_second_pass(monkeypatch):
    scene = _Scene(monkeypatch, "POINTINESS")
    scene.bake.side_effect = [{"FINISHED"}, {"CANCELLED"}]
    before = scene.state()
    result = bake.bake_to_entity(scene.props)
    _assert_failed_cleanly(scene, before, result, "Cancelled")


def test_missing_node_library_restores_the_scene(monkeypatch):
    scene = _Scene(monkeypatch, "CAVITY")
    before = scene.state()
    result = bake.bake_to_entity(scene.props)
    _assert_failed_cleanly(scene, before, result, "CAVITY")
    scene.bake.assert_not_called()


@pytest.mark.parametrize("missing_output", [False, True])
def test_material_without_a_surface_shader_leaves_no_nodes(monkeypatch, missing_output):
    scene = _Scene(monkeypatch, "AO")
    if missing_output:
        monkeypatch.setattr(bake_nodes, "get_active_mat_output_node", lambda tree: None)
    else:
        scene.output.inputs[0].links.clear()
    before = scene.state()
    message = bake.bake_to_entity(scene.props)["message"]
    assert "Bake failed" in message and "Surface" in message and "Material Output" in message
    assert scene.state() == before
    assert not scene.links and not scene.images
    scene.bake.assert_not_called()
    scene.make_layer.assert_not_called()


def test_gpu_error_still_falls_back_to_the_cpu(monkeypatch):
    scene = _Scene(monkeypatch, "AO")
    scene.props.bake_device = "GPU"
    scene.bake.side_effect = [RuntimeError(OUT_OF_MEMORY), {"FINISHED"}]
    before = scene.state()
    result = bake.bake_to_entity(scene.props)
    assert result["message"] == ""
    assert scene.cycles.device == "CPU"
    assert scene.state() == before
    assert scene.images == [result["image"]]
    scene.make_layer.assert_called_once()
