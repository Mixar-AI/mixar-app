# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Blur, denoise and dither work in a temporary scene the window shows meanwhile.

The artist's scene must come back whatever happens, and dithering an image with
alpha must work with Blender 5's output node, which has no "use alpha" switch.
"""

import sys
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import MagicMock

import pytest

# The paint package imports these; the root conftest does not stub them.
for _name in ("bpy_extras.image_utils", "bpy_extras.io_utils", "bpy.utils.previews"):
    sys.modules.setdefault(_name, MagicMock(name=_name))

from mixar.modules.paint.ui.bake.utils import (  # noqa: E402
    bake_scene_settings,
    composite_settings,
    compositor_effects as effects,
)
from mixar.modules.paint.ui.image_ops import image_ops_utils  # noqa: E402

PIXEL = (0.8, 0.4, 0.2, 0.25)
CHANNELS = ("Red", "Green", "Blue", "Alpha")


class _Collection(dict):
    """A bpy.data collection: named items, removed by reference."""

    def remove(self, item):
        del self[item.name]


class _Sockets(dict):
    """Node sockets, reachable by name or by index."""

    def __getitem__(self, key):
        return list(self.values())[key] if isinstance(key, int) else super().__getitem__(key)


def _socket(value=None):
    return NS(link=None, default_value=value)


def _value(socket):
    """What a compositor socket evaluates to: follow its link, else its default."""
    source = socket.link
    if source is None:
        return socket.default_value
    return source.compute()


class _GroupOutput:
    """Blender 5's output node. Like any RNA struct it refuses unknown attributes."""

    __slots__ = ("type", "inputs")

    def __init__(self):
        self.type, self.inputs = "GROUP_OUTPUT", _Sockets(Image=_socket())

    def render(self):
        return _value(self.inputs[0])


class _Composite(_GroupOutput):
    """The output node before Blender 5."""

    __slots__ = ("use_alpha",)

    def __init__(self):
        super().__init__()
        self.type, self.use_alpha = "COMPOSITE", True

    def render(self):
        color = super().render()
        return color if self.use_alpha else (*color[:3], 1.0)


def _new_node(kind):
    if kind == "CompositorNodeImage":
        return NS(type=kind, outputs=[NS(compute=lambda: PIXEL)])
    if kind == "CompositorNodeSeparateColor":
        node = NS(type=kind, inputs=_Sockets(Image=_socket()))
        node.outputs = _Sockets({
            name: NS(compute=lambda i=i: _value(node.inputs[0])[i])
            for i, name in enumerate(CHANNELS)})
        return node
    if kind == "CompositorNodeCombineColor":
        node = NS(type=kind, inputs=_Sockets({name: _socket(0.0) for name in CHANNELS}))
        node.outputs = _Sockets(
            Image=NS(compute=lambda: tuple(_value(node.inputs[name]) for name in CHANNELS)))
        return node
    return MagicMock(name=kind)


class _Tree:
    def __init__(self, output):
        self.name = "Compositor"
        self.nodes = _NodeList([output])
        self.links = NS(new=lambda source, target: setattr(target, "link", source))


class _NodeList(list):
    def new(self, kind):
        self.append(_new_node(kind))
        return self[-1]


@pytest.fixture(params=[(5, 3, 0), (4, 2, 0)], ids=["5.3", "4.2"])
def app(request, monkeypatch):
    version = request.param
    output = _GroupOutput() if version >= (5,) else _Composite()
    tree = _Tree(output)
    user_scene = MagicMock(name="user scene")
    user_scene.name = "User Scene"
    scenes = _Collection({"User Scene": user_scene})
    node_groups = _Collection()

    def new_scene(name):
        scene = MagicMock(name=name, camera=None, node_tree=tree, compositing_node_group=None)
        scene.name = name
        scenes[name] = scene
        return scene

    def new_group(name, _kind):
        node_groups[tree.name] = tree
        return tree

    scenes.new, node_groups.new = new_scene, new_group
    window = MagicMock(name="window", scene=user_scene)
    window.screen.areas = []
    context = MagicMock(name="context", scene=user_scene, window=window)

    @contextmanager
    def temp_override(**override):
        before = context.scene
        context.scene = override.get("scene", before)
        try:
            yield
        finally:
            context.scene = before

    context.temp_override = temp_override
    saved, renders = {}, []
    result = NS(type="RENDER_RESULT", save_render=lambda path, **kw: _save(path))
    images = MagicMock(name="images", __iter__=lambda self: iter([result]))

    def _save(path):
        saved[path] = renders[-1]
        open(path, "w").close()

    images.load = lambda path: NS(name=path, pixel=saved[path])
    bpy = MagicMock(name="bpy", context=context)
    bpy.data = NS(scenes=scenes, node_groups=node_groups, images=images,
                  objects=MagicMock(), cameras=MagicMock())
    bpy.ops.render.render.side_effect = lambda: renders.append(output.render()) or {"FINISHED"}

    for module in (effects, composite_settings):
        monkeypatch.setattr(module, "bpy", bpy)
    for module in (effects, composite_settings, bake_scene_settings):
        monkeypatch.setattr(module, "is_bl_newer_than", lambda *wanted: version >= wanted)
    monkeypatch.setattr(composite_settings, "get_window_context",
                        lambda: {"window": window, "scene": user_scene})
    monkeypatch.setattr(composite_settings, "get_active_object", lambda: None)
    monkeypatch.setattr(composite_settings, "link_object", lambda scene, ob: None)
    monkeypatch.setattr(
        composite_settings, "remove_datablock",
        lambda blocks, block, **kwargs: blocks.remove(block) if block else None)
    monkeypatch.setattr(effects, "remove_datablock", lambda *args, **kwargs: None)

    def copy_alpha(source, target, _from, _to):
        target.pixel = (*target.pixel[:3], source.pixel[3])

    monkeypatch.setattr(effects, "copy_image_channel_pixels", copy_alpha)
    monkeypatch.setattr(effects, "copy_image_pixels",
                        lambda source, target: setattr(target, "pixel", source.pixel))
    monkeypatch.setattr(image_ops_utils, "toggle_image_bit_depth", lambda image, **kwargs: image)
    return NS(bpy=bpy, window=window, user_scene=user_scene, scenes=scenes,
              node_groups=node_groups, renders=renders)


def _image():
    return NS(name="Color", is_float=True, source="GENERATED", size=(8, 8),
              colorspace_settings=NS(name="Linear Rec.709"))


def _assert_scene_is_back(app):
    assert app.window.scene is app.user_scene
    assert list(app.scenes) == ["User Scene"]
    assert not app.node_groups


@pytest.mark.parametrize("effect", [effects.blur_image, effects.denoise_image, effects.dither_image])
def test_a_failed_render_gives_the_artist_their_scene_back(app, effect):
    app.bpy.ops.render.render.side_effect = RuntimeError("Error: out of memory")
    with pytest.raises(RuntimeError, match="out of memory"):
        effect(_image())
    _assert_scene_is_back(app)


def test_dither_keeps_colour_and_alpha_apart(app):
    image = _image()
    assert effects.dither_image(image, 1.0, alpha_aware=True) is image
    # Colour first, with no alpha to multiply it away, then the alpha itself.
    assert app.renders == [(*PIXEL[:3], 1.0), PIXEL]
    assert image.pixel == PIXEL
    _assert_scene_is_back(app)


def test_dither_without_alpha_renders_once(app):
    effects.dither_image(_image(), 1.0, alpha_aware=False)
    assert app.renders == [PIXEL]
    _assert_scene_is_back(app)


def test_dither_without_an_output_node_gives_the_scene_back(app, monkeypatch):
    monkeypatch.setattr(effects, "get_compositor_output_node", lambda tree: None)
    assert effects.dither_image(_image()) is None
    _assert_scene_is_back(app)


def test_cancelled_alpha_pass_cleans_up_before_replacing_the_image(app, monkeypatch):
    removed = []
    monkeypatch.setattr(effects, "remove_datablock", lambda blocks, block: removed.append(block.name))
    monkeypatch.setattr(image_ops_utils, "toggle_image_bit_depth", lambda *a, **kw: pytest.fail("replaced image"))
    app.bpy.ops.render.render.side_effect = [{"FINISHED"}, {"CANCELLED"}]
    app.renders.append(PIXEL)
    with pytest.raises(RuntimeError, match="CANCELLED"):
        effects.dither_image(_image())
    _assert_scene_is_back(app)
    assert len(removed) == 1
    assert not Path(removed[0]).exists()


def test_setup_error_does_not_strand_the_window(app, monkeypatch):
    def fail(*args):
        raise RuntimeError("cannot allocate compositor")

    monkeypatch.setattr(composite_settings, "_configure_composite_render_settings", fail)
    with pytest.raises(RuntimeError, match="cannot allocate"):
        effects.denoise_image(_image())
    _assert_scene_is_back(app)
