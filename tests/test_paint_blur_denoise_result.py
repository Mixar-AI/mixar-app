# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Blur and denoise must bring their render back into the baked image.

Blender shows scripts an empty 0x0 Render Result, so copying from it did nothing,
and Blender 5 turned the blur node's type into a menu socket.
"""

import ast
import os
import sys
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import MagicMock

import numpy as np
import pytest

for _name in ("bpy_extras.image_utils", "bpy_extras.io_utils", "bpy.utils.previews"):
    sys.modules.setdefault(_name, MagicMock(name=_name))

from mixar.modules.paint.core.element import pixel_operations  # noqa: E402
from mixar.modules.paint.ui.bake.utils import (  # noqa: E402
    bake_common,
    bake_execution,
    bake_image_helpers,
    compositor_effects as effects,
)

BAKE_UI = Path(__file__).parents[1] / "src/scripts/mixar/modules/paint/ui/bake"
# What the blur node's Type menu accepts in Blender 5.3.0
BLUR_MENU = ("Flat", "Tent", "Quadratic", "Cubic", "Gaussian", "Fast Gaussian", "Catrom", "Mitch")
BAKED, RENDERED = (0.8, 0.4, 0.2, 1.0), (0.6, 0.5, 0.4, 1.0)
EFFECTS = pytest.mark.parametrize("effect", [effects.blur_image, effects.denoise_image])


class _Image:
    type, packed_file, has_data = "IMAGE", None, True

    def __init__(self, color, size=(4, 4), is_float=False, colorspace="sRGB", tiles=()):
        self.name, self.size, self.is_float = "Baked", size, is_float
        self.colorspace_settings = NS(name=colorspace)
        self.tiles, self.source = [NS(number=n) for n in tiles], "TILED" if tiles else "GENERATED"
        self.values = np.tile(np.float32(color), size[0] * size[1])

    @property
    def pixels(self):
        return _Pixels(self)

    def update(self):
        pass


class _Pixels:
    def __init__(self, image):
        self.image = image

    def __len__(self):
        return self.image.values.size

    def foreach_get(self, buffer):
        buffer[:] = self.image.values

    def foreach_set(self, buffer):
        self.image.values = np.array(buffer, dtype=np.float32)


class _Menu:
    """A menu socket: it takes an item's name and refuses anything else."""

    default_value = property(lambda self: self.item)

    @default_value.setter
    def default_value(self, item):
        if item not in BLUR_MENU:
            raise TypeError(f'enum "{item}" not found in {BLUR_MENU}')
        self.item = item


class _Blur:
    """Blender 5's blur node. Like any RNA struct it refuses unknown attributes."""

    __slots__ = ("inputs", "outputs")

    def __init__(self):
        self.inputs = {"Image": NS(), "Size": NS(default_value=[0, 0]), "Type": _Menu()}
        self.outputs = [NS()]


@pytest.fixture
def app(monkeypatch):
    state = NS(rendered=RENDERED, files=[], loaded=[], removed=[], nodes=[], saves=[], fail=False)
    result = _Image((), size=(0, 0))
    result.type = "RENDER_RESULT"

    def save_render(path, scene=None):
        state.files.append(path)
        if state.fail:
            raise RuntimeError("Error: could not write image")

    def load(path):
        assert os.path.exists(path)
        state.loaded.append(_Image(state.rendered, is_float=path.endswith(".exr")))
        return state.loaded[-1]

    def new_node(kind):
        state.nodes.append((kind, _Blur() if kind == "CompositorNodeBlur" else MagicMock(name=kind)))
        return state.nodes[-1][1]

    result.save_render = save_render
    state.scene = MagicMock(name="scene")
    state.scene.view_settings.view_transform = "Standard"
    bpy = MagicMock(name="bpy")
    bpy.ops.render.render.return_value = {"FINISHED"}
    bpy.context = NS(scene=state.scene, temp_override=lambda **_: nullcontext())
    images = MagicMock(name="images", __iter__=lambda _self: iter([result]))
    images.load = load
    bpy.data.images = images
    tree = NS(nodes=NS(new=new_node), links=MagicMock())
    state.links = tree.links
    for name, value in {
        "bpy": bpy,
        "is_bl_newer_than": lambda *wanted: (5, 3) >= wanted,
        "get_srgb_name": lambda: "sRGB",
        "prepare_composite_settings": lambda **_: {"window_ctx": None, "temp_scene_name": "TEMP"},
        "recover_composite_settings": lambda book: None,
        "get_compositor_node_tree": lambda scene: tree,
        "get_compositor_output_node": lambda tree: MagicMock(),
        "remove_datablock": lambda blocks, block: state.removed.append(block),
        "save_udim": lambda image: state.saves.append(image.values.copy()),
        "swap_tile": lambda *args, **kwargs: state.saves.append("swap"),
    }.items():
        monkeypatch.setattr(effects, name, value)
    monkeypatch.setattr(pixel_operations, "_HAS_CPP_BACKEND", False)
    return state


@pytest.mark.parametrize("kind,samples,enabled,extra", [
    ("AO", 1, True, True),
    ("AO", 1, False, False),
    ("AO", 2, True, False),
    ("BEVEL_MASK", 1, True, False),
    ("BEVEL_NORMAL", 1, True, False),
])
def test_only_single_sample_ao_filters_residual_grain_and_keeps_coverage(app, kind, samples, enabled, extra):
    image = _Image(BAKED)
    props = NS(type=kind, samples=samples)
    bake_execution.post_process_image(image, props, use_fxaa=False, use_ssaa=False, use_denoise=enabled)
    nodes = dict(app.nodes)
    assert ("CompositorNodeDenoise" in nodes) == enabled
    assert ("CompositorNodeBilateralblur" in nodes) == extra
    assert ("CompositorNodeSetAlpha" in nodes) == extra
    if extra:
        smooth = nodes["CompositorNodeBilateralblur"]
        source = nodes["CompositorNodeImage"]
        restore = nodes["CompositorNodeSetAlpha"]
        assert restore.inputs["Type"].default_value == "Replace Alpha"
        app.links.new.assert_any_call(nodes["CompositorNodeDenoise"].outputs[0], smooth.inputs["Determinator"])
        source.outputs.__getitem__.assert_any_call("Alpha")
        app.links.new.assert_any_call(source.outputs["Alpha"], restore.inputs["Alpha"])


@EFFECTS
@pytest.mark.parametrize("is_float", [False, True], ids=["8-bit", "float"])
def test_the_render_ends_up_in_the_image(app, effect, is_float):
    image = _Image(BAKED, is_float=is_float)
    assert effect(image) is image
    assert np.allclose(image.values.reshape(-1, 4), RENDERED)
    assert app.files[0].endswith(".exr" if is_float else ".png")
    assert app.removed == app.loaded
    assert not os.path.exists(app.files[0])


@EFFECTS
def test_a_failed_save_leaves_the_image_and_no_file(app, effect):
    app.fail, image = True, _Image(BAKED)
    with pytest.raises(RuntimeError, match="could not write"):
        effect(image)
    assert np.allclose(image.values.reshape(-1, 4), BAKED)
    assert app.files and not os.path.exists(app.files[0])


@EFFECTS
def test_a_cancelled_render_never_copies_a_stale_result(app, effect):
    effects.bpy.ops.render.render.return_value = {"CANCELLED"}
    image = _Image(BAKED)
    with pytest.raises(RuntimeError, match="CANCELLED"):
        effect(image)
    assert not app.files and not app.loaded
    assert np.allclose(image.values.reshape(-1, 4), BAKED)


@EFFECTS
@pytest.mark.parametrize("failure", ["render", "save"])
def test_second_tile_failure_restores_file_assignments(app, effect, failure, monkeypatch, tmp_path):
    from mixar.modules.paint.ui.udim import udim_utils

    image = _Image(BAKED, tiles=(1001, 1002))
    image.filepath = str(tmp_path / "test.<UDIM>.exr")
    paths = [tmp_path / f"test.{tile.number}.exr" for tile in image.tiles]
    for path in paths:
        path.write_text(path.name)
    tiles = {tile.number: tile for tile in image.tiles}
    image.tiles = MagicMock(get=tiles.get, __iter__=lambda self: iter(tiles.values()))
    image.reload = lambda: None
    monkeypatch.setattr(udim_utils, "bpy", NS(path=os.path))
    monkeypatch.setattr(effects, "swap_tile", udim_utils.swap_tile)

    def fail_on_second(*args):
        if paths[0].read_text() == paths[1].name:
            raise RuntimeError("tile 1002")
        return {"FINISHED"}

    if failure == "render":
        effects.bpy.ops.render.render.side_effect = fail_on_second
    else:
        monkeypatch.setattr(effects, "save_udim", fail_on_second)
    with pytest.raises(RuntimeError, match="tile 1002"):
        effect(image)
    assert [path.read_text() for path in paths] == [path.name for path in paths]


@EFFECTS
def test_transparent_pixels_keep_their_color(app, effect):
    image, app.rendered = _Image((*BAKED[:3], 0.0)), (0.0, 0.0, 0.0, 0.0)
    effect(image)
    assert np.allclose(image.values.reshape(-1, 4), (*BAKED[:3], 0.0))


@EFFECTS
def test_a_tile_is_saved_before_the_next_swap_reloads_it(app, effect):
    effect(_Image(BAKED, tiles=(1001, 1002)))
    swaps = [i for i, step in enumerate(app.saves) if isinstance(step, str)]
    assert len(swaps) == 2
    for swap in swaps:
        assert np.allclose(app.saves[swap - 1].reshape(-1, 4), RENDERED)


@EFFECTS
@pytest.mark.parametrize("colorspace,view", [("sRGB", "Standard"), ("Non-Color", "Raw")])
def test_plain_values_skip_the_display_curve(app, effect, colorspace, view):
    effect(_Image(BAKED, colorspace=colorspace))
    assert app.scene.view_settings.view_transform == view
    assert not [kind for kind, _ in app.nodes if "Gamma" in kind]


def _blur_choices(path):
    """The identifiers of the blur types a user can pick, read from the source."""
    for node in ast.walk(ast.parse((BAKE_UI / path).read_text(encoding="utf-8"))):
        if isinstance(node, ast.AnnAssign) and getattr(node.target, "id", "") == "blur_type":
            items = next(kw.value for kw in node.annotation.keywords if kw.arg == "items")
            return [ast.literal_eval(item)[0] for item in items.elts]
    raise AssertionError(f"no blur_type in {path}")


@pytest.mark.parametrize("path", ["entity/bake_entity_to_image_op.py", "utils/bake_info_properties.py"])
def test_every_blur_type_on_offer_works(app, path):
    for choice in _blur_choices(path):
        if choice != "NOISE":  # not a compositor blur
            effects.blur_image(_Image(BAKED), filter_type=choice)
    used = [node.inputs["Type"].item for kind, node in app.nodes if kind == "CompositorNodeBlur"]
    assert used == list(BLUR_MENU)


def test_denoise_runs_before_dithering(monkeypatch):
    calls = []
    monkeypatch.setattr(bake_common, "denoise_image", lambda image: calls.append("denoise"))
    monkeypatch.setattr(bake_common, "dither_image", lambda image, **kwargs: calls.append("dither"))
    channel = NS(no_layer_using=False, baked="baked", type="RGB", colorspace="SRGB",
                 use_clamp=True, enable_alpha=False)
    tree = NS(nodes={"baked": NS(image=object())})
    bake_image_helpers.process_baked_images(
        None, [channel], tree, [True], True, 1.0, True, 1, 8, 8, False, "CPU")
    assert calls == ["denoise", "dither"]
