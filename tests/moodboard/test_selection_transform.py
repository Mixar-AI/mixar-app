# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

from types import SimpleNamespace

import pytest

from mixar.modules.moodboard.core.selection_transform import SelectionTransform


def scene_items():
    image = SimpleNamespace(
        image=SimpleNamespace(size=(800, 400)), scale=1.0, as_pointer=lambda: 12,
        position_x=-100, position_y=0, rotation=0)
    note = SimpleNamespace(
        width=300, height=100, font_size=48, as_pointer=lambda: 13,
        position_x=900, position_y=150, rotation=0)
    scene = SimpleNamespace(session_uid=42, mixie_moodboard_images=[image],
                            mixie_moodboard_textboxes=[note])
    return scene, image, note


def test_scale_keeps_the_visible_midpoint_and_is_reversible():
    scene, image, note = scene_items()
    group = SelectionTransform(scene, [0], [0])
    assert group.pivot == (550, 175)
    group.scale(scene, 1.2)
    group.scale(scene, 1.5)
    assert SelectionTransform(scene, [0], [0]).pivot == group.pivot
    assert (note.width, note.height, note.font_size) == (450, 150, 72)
    assert image.scale == 1.5
    group.scale(scene, 1)
    assert (image.position_x, image.position_y, image.scale) == (-100, 0, 1)
    assert (note.position_x, note.position_y, note.width, note.height, note.font_size) == (900, 150, 300, 100, 48)


def test_single_rotated_image_keeps_its_position_when_turning():
    scene, image, _ = scene_items()
    image.rotation = -90
    item = SelectionTransform(scene, [0], [])
    assert item.pivot == pytest.approx((250, 175))
    item.rotate(scene, 105)
    assert (image.position_x, image.position_y, image.rotation) == pytest.approx((-100, 0, 15))
    item.rotate(scene, 0)
    assert image.rotation == -90


def test_unequal_sizes_and_rotations_use_rendered_extents():
    scene, image, note = scene_items()
    image.rotation = 90
    note.rotation = 90
    group = SelectionTransform(scene, [0], [0])
    # Portrait image spans [75,425] and the rotated text spans [1000,1100].
    assert group.pivot == pytest.approx((587.5, 175))
    group.rotate(scene, 90)
    assert (image.position_x + 350, image.position_y + 175) == pytest.approx((587.5, -162.5))
    assert (note.position_x + 150, note.position_y + 50) == pytest.approx((562.5, 637.5))


def test_extreme_scale_keeps_one_ratio_for_text_and_image():
    scene, image, note = scene_items()
    note.font_size = 250
    group = SelectionTransform(scene, [0], [0])
    group.scale(scene, 6)
    assert (note.width, note.height, note.font_size, image.scale) == (600, 200, 500, 2)
    group.scale(scene, 0.01)
    assert (note.width, note.height, note.font_size, image.scale) == pytest.approx((90, 30, 75, .3))
    assert SelectionTransform(scene, [0], [0]).pivot == pytest.approx(group.pivot)


def test_a_new_scene_or_replaced_box_does_not_receive_a_stale_gesture():
    scene, _, box = scene_items()
    group = SelectionTransform(scene, [], [0])
    scene.session_uid += 1
    group.scale(scene, 2)
    scene.session_uid -= 1
    box.as_pointer = lambda: 88
    group.rotate(scene, 45)
    assert (box.width, box.height, box.rotation) == (300, 100, 0)
