# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The queue dots are private preview pixels and never edit project images."""

from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from mixar.modules.common.job_queue.ui import queue_status_icons as icons


class _Collection(dict):
    def new(self, key):
        preview = SimpleNamespace(icon_id=len(self) + 1, icon_pixels_float=Mock())
        self[key] = preview
        return preview


@pytest.fixture
def collection(monkeypatch):
    previews = _Collection()
    api = SimpleNamespace(new=Mock(return_value=previews), remove=Mock())
    timers = SimpleNamespace(is_registered=lambda callback: False)
    # No bpy.data or image creation API, even on a cold start.
    monkeypatch.setattr(icons, "bpy", SimpleNamespace(app=SimpleNamespace(timers=timers)))
    monkeypatch.setattr(icons, "previews", api)
    monkeypatch.setattr(icons, "_pcoll", None)
    monkeypatch.setattr(icons, "_blink_phase", False)
    return previews


def test_queue_status_dots_keep_display_colors_and_ring_coverage(collection):
    icons._build_previews()
    assert len(collection) == 4
    for name, color in [
        (icons._NAME_GREEN_FILLED, (0.30, 0.85, 0.45)),
        (icons._NAME_GREEN_RING, (0.30, 0.85, 0.45)),
        (icons._NAME_GREY_FILLED, (0.45, 0.45, 0.50)),
        (icons._NAME_RED_FILLED, (1.00, 0.36, 0.34)),
    ]:
        icon = collection[name]
        assert icon.icon_size == (64, 64)
        pixels, = icon.icon_pixels_float.foreach_set.call_args.args
        assert pixels.dtype == np.float32 and pixels.flags.c_contiguous
        rgba = pixels.reshape(64, 64, 4)
        np.testing.assert_allclose(rgba[10, 32], (*color, 1.0))
        np.testing.assert_array_equal(rgba[0, 0], 0)
        assert rgba[32, 32, 3] == (0 if name == icons._NAME_GREEN_RING else 1)
        alpha = rgba[:, :, 3:]
        assert np.any((alpha > 0) & (alpha < 1))
        np.testing.assert_allclose(rgba[:, :, :3], alpha * color, atol=1e-7)


def test_queue_preview_lookup_blink_and_teardown(collection, monkeypatch):
    assert icons.get_icon_id("PENDING") == 0
    icons._build_previews()
    icons._build_previews()
    icons.previews.new.assert_called_once()
    waiting, active, ready, failed = (
        icons.get_icon_id(state) for state in ("PENDING", "RUNNING_POLL", "SUCCESS", "FAILED")
    )
    assert len({waiting, active, ready, failed}) == 4
    assert icons.get_icon_id("PAUSED_AUTH") == waiting
    assert icons.get_icon_id("CANCELLED") == waiting
    assert icons.get_icon_id("RUNNING_DOWNLOAD") == active
    monkeypatch.setattr(icons, "_blink_phase", True)
    assert icons.get_icon_id("RUNNING_SUBMIT") == ready
    assert icons.get_icon_id("FAILED") == failed
    icons.unregister()
    icons.unregister()
    icons.previews.remove.assert_called_once_with(collection)
    assert icons.get_icon_id("SUCCESS") == 0


def test_failed_preview_falls_back_without_blocking_other_states(collection, monkeypatch):
    new = collection.new

    def fail_ring(key):
        icon = new(key)
        if key == icons._NAME_GREEN_RING:
            icon.icon_pixels_float.foreach_set.side_effect = RuntimeError("bad preview")
        return icon

    monkeypatch.setattr(collection, "new", fail_ring)
    icons._build_previews()
    assert icons.get_icon_id("SUCCESS") == 0
    assert icons.get_icon_id("FAILED") > 0
