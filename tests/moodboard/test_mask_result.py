# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later
"""Mask-tool results: queued like any generation, landed as their own card.

Magic Select, Box and Lasso each queue one ``SegmentMaskJob`` in the image
queue (progress toast, Queue row, cancel) and report the mask to the tool once
the job ends. The mask stays on the source as a hidden segment and lands as a
new card whose view button switches it between the cut-out, the mask and the
original with the overlay.
"""

import ast
import io
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from mixar.modules.moodboard.core import mask_result_images as views

ROOT = Path(__file__).resolve().parents[2]
MOODBOARD = ROOT / "src/scripts/mixar/modules/moodboard"
SPACE = ROOT / "src/source/blender/editors/space_mixie"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _png(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _open(data: bytes) -> Image.Image:
    return Image.open(io.BytesIO(data))


def _source():
    image = Image.new("RGBA", (40, 20), (10, 20, 200, 255))
    image.paste((250, 120, 0, 255), (10, 5, 30, 15))
    return image


def _mask(size=(40, 20)):
    mask = Image.new("L", size, 0)
    mask.paste(255, (10 * size[0] // 40, 5 * size[1] // 20, 30 * size[0] // 40, 15 * size[1] // 20))
    return _png(mask)


# -- the three views ------------------------------------------------------------

def test_cutout_keeps_source_pixels_inside_and_clears_the_rest():
    cutout = _open(views.compose_views(_source(), _mask())[views.VIEW_CUTOUT])
    assert cutout.mode == "RGBA" and cutout.size == (40, 20)
    assert cutout.getpixel((20, 10)) == (250, 120, 0, 255)
    assert cutout.getpixel((2, 2))[3] == 0


def test_mask_view_is_black_and_white_at_the_source_size():
    # A mask made at the prepared (smaller) size is scaled to the source.
    mask = _open(views.compose_views(_source(), _mask((20, 10)))[views.VIEW_MASK])
    assert mask.size == (40, 20) and mask.mode == "L"
    assert set(np.asarray(mask).ravel().tolist()) <= {0, 255}
    assert mask.getpixel((20, 10)) == 255 and mask.getpixel((2, 2)) == 0


def test_overlay_tints_only_the_masked_area():
    overlay = _open(views.compose_views(_source(), _mask())[views.VIEW_OVERLAY]).convert("RGB")
    assert overlay.getpixel((2, 2)) == (10, 20, 200)
    assert overlay.getpixel((20, 10)) != (250, 120, 0)


def test_an_empty_mask_is_no_object():
    with pytest.raises(ValueError, match="empty mask"):
        views.compose_views(_source(), _png(Image.new("L", (40, 20), 0)))


def test_blender_pixels_are_flipped_to_top_down_rows():
    pixels = np.zeros((2, 1, 4), dtype=np.float32)
    pixels[0, 0] = (1, 0, 0, 1)  # Blender's first row is the BOTTOM row
    pixels[1, 0] = (0, 0, 1, 1)
    image = views.source_from_pixels(pixels.ravel(), 1, 2)
    assert image.getpixel((0, 0)) == (0, 0, 255, 255)
    assert image.getpixel((0, 1)) == (255, 0, 0, 255)


def test_build_views_needs_a_readable_source():
    with pytest.raises(ValueError):
        views.build_views(_mask())
    assert set(views.build_views(_mask(), source_bytes=_png(_source()))) == set(views.VIEWS)


# -- the queue job ----------------------------------------------------------------

def _job(**kw):
    from mixar.modules.moodboard.core.segment_mask_job import SegmentMaskJob

    return SegmentMaskJob(label="MaskTool:x", job_type="image_gen", model="m", **kw)


def test_job_suppresses_the_generic_failure_toast():
    # The tool words its own failure (no object / credits banner).
    assert _job()._failure_notified is True


def test_job_outcomes_map_to_the_tool_contract():
    from mixar.modules.common.job_queue.core.job import JobState
    from mixar.modules.moodboard.constants import SCENE_SEGMENT_CREDITS_ERROR

    job = _job()
    job.state, job.mask_png = JobState.SUCCESS, b"png"
    assert job.outcome() == (True, b"png", "Success")
    job.state = JobState.CANCELLED
    assert job.outcome() == (False, None, "cancelled")
    job.state, job.error_class = JobState.FAILED, "credits"
    assert job.outcome() == (False, None, SCENE_SEGMENT_CREDITS_ERROR)
    job.error_class, job.user_message = "", "No object in the selection: empty mask"
    assert job.outcome()[2] == "No object in the selection: empty mask"


def test_report_outcomes_calls_each_tool_once_when_terminal():
    from mixar.modules.common.job_queue.core.job import JobState
    from mixar.modules.moodboard.core.segment_mask_job import report_outcomes

    calls = []
    running = _job(on_outcome=lambda *a: calls.append(("running", a)))
    running.state = JobState.RUNNING_POLL
    done = _job(on_outcome=lambda *a: calls.append(("done", a)))
    done.state, done.mask_png = JobState.SUCCESS, b"m"

    class _Queue:
        def snapshot(self):
            return [running, done]

    report_outcomes(_Queue())
    report_outcomes(_Queue())
    assert calls == [("done", (True, b"m", "Success"))]
    assert done.mask_png == b"" and done.on_outcome is None


def test_job_download_worker_never_touches_bpy():
    tree = ast.parse(_read(MOODBOARD / "core/segment_mask_job.py"))
    work = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "work")
    assert "bpy" not in ast.unparse(work)
    handle = next(n for n in ast.walk(tree)
                  if isinstance(n, ast.FunctionDef) and n.name == "handle_result")
    assert "bpy.app.timers.register(land" in ast.unparse(handle)


def test_manager_submits_to_the_image_queue_with_a_tool_label():
    src = _read(MOODBOARD / "core/scene_segment_manager.py")
    assert "get_queue_with_listener(FEATURE_IMAGEGEN, report_outcomes)" in src
    assert 'display_label=f"{tool}: {request.image_name}"' in src
    # Tool callbacks are deferred: the queue is mid-notify when it reports.
    assert "_defer(on_complete, success, mask, message)" in src


# -- the tools land a card ----------------------------------------------------------

@pytest.mark.parametrize("path", [
    "ui/operators/magic_select_tool_ops.py",
    "ui/operators/box_select_sam_ops.py",
    "ui/operators/lasso_select_sam_ops.py",
])
def test_every_mask_tool_hides_the_source_overlay_and_lands_a_card(path):
    src = _read(MOODBOARD / path)
    assert "segment.on_result_card = True" in src
    assert "add_mask_result_card(scene, img_item, mask_bytes)" in src


def _session_harness(monkeypatch, *, upload_ready):
    """A MagicSelectSession with the service, card and Blender state faked."""
    from types import SimpleNamespace

    from mixar.modules.moodboard.ui.operators import magic_select_tool_ops as ops

    calls = {"uploads": [], "segments": [], "landed": [], "toasts": []}

    class Manager:
        def queue_upload(self, image, img_item=None, on_complete=None):
            calls["uploads"].append(on_complete)

        def request_segmentation(self, image, points, on_complete):
            calls["segments"].append((points, on_complete))

    state = SimpleNamespace(magic_select_pending=False, magic_select_has_point=False,
                            magic_select_point_x=0.0, magic_select_point_y=0.0)
    item = SimpleNamespace(image=SimpleNamespace(name="photo.png"))
    scene = SimpleNamespace(mixie_moodboard_images=[item], mixie_edit_tool_state=state)
    monkeypatch.setattr(ops.bpy, "context", SimpleNamespace(scene=scene), raising=False)
    monkeypatch.setattr(ops, "get_scene_segment_manager", Manager)
    monkeypatch.setattr(ops, "_create_segment",
                        lambda name, mask: calls["landed"].append((name, mask)) or True)
    monkeypatch.setattr(ops, "toast_failure", lambda *a, **k: calls["toasts"].append(a))
    monkeypatch.setattr(ops, "set_status", lambda *a: None)
    monkeypatch.setattr(ops, "redraw_moodboard_canvases", lambda: None)
    monkeypatch.setattr(ops.bpy.app.timers, "register", lambda *a, **k: None, raising=False)
    return ops.MagicSelectSession("photo.png", upload_ready), calls, state


def test_magic_select_cutout_lands_after_a_click_off_the_image(monkeypatch):
    # The tool exits (Esc / click off the image) while the cut-out runs. Its
    # callbacks must not need the freed operator: the result still lands.
    session, calls, state = _session_harness(monkeypatch, upload_ready=True)
    session.click((0.4, 0.6))
    assert len(calls["segments"]) == 1
    session.exit()
    state.magic_select_has_point = "untouched"
    _points, on_complete = calls["segments"][0]
    on_complete(True, b"mask-png", "")
    assert calls["landed"] == [("photo.png", b"mask-png")]
    assert calls["toasts"] == []
    # An exited session no longer drives the shared tool state.
    assert state.magic_select_has_point == "untouched"


def test_magic_select_click_queued_on_the_upload_still_runs_after_exit(monkeypatch):
    session, calls, _state = _session_harness(monkeypatch, upload_ready=False)
    session.upload()
    session.click((0.25, 0.75))
    assert calls["segments"] == []  # waiting on the upload
    session.exit()
    calls["uploads"][-1](True, "")
    assert len(calls["segments"]) == 1
    points, on_complete = calls["segments"][0]
    assert points == [{"x": 0.25, "y": 0.25, "label": 1}]
    on_complete(True, b"mask", "")
    assert calls["landed"] == [("photo.png", b"mask")]


def test_magic_select_callbacks_never_read_the_operator():
    tree = ast.parse(_read(MOODBOARD / "ui/operators/magic_select_tool_ops.py"))
    operator = next(n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)
                    and n.name == "MIXIE_OT_moodboard_magic_select_tool")
    for method in operator.body:
        if not isinstance(method, ast.FunctionDef):
            continue
        for inner in ast.walk(method):
            if inner is not method and isinstance(inner, (ast.FunctionDef, ast.Lambda)):
                assert "self" not in {n.id for n in ast.walk(inner) if isinstance(n, ast.Name)}


def test_card_worker_never_touches_bpy():
    tree = ast.parse(_read(MOODBOARD / "core/mask_result_card.py"))
    for name in ("work", "_build"):
        node = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == name)
        assert "bpy" not in ast.unparse(node), name


def test_view_switch_swaps_the_card_image():
    props = _read(MOODBOARD / "ui/moodboard_properties.py")
    assert "update=_mask_view_update" in props
    for view in ("cutout", "mask", "overlay"):
        assert f"mask_view_{view}: PointerProperty(type=bpy.types.Image" in props
    ops = _read(MOODBOARD / "ui/operators/mask_view_ops.py")
    assert "context.window_manager.popup_menu(draw" in ops
    assert "bl_options = {'REGISTER', 'UNDO', 'INTERNAL'}" in ops


def test_result_card_row_has_the_view_button():
    actions = _read(SPACE / "mixie_draw_moodboard_media_actions.cc")
    row = actions.split("void moodboard_add_media_card_actions(")[1].split("\n}")[0]
    assert '"MIXIE_OT_moodboard_mask_view_menu"' in row
    assert "if (!has_result_views) {" in row
    assert 'RNA_struct_find_property(media, "mask_view_mask")' in actions


def test_canvas_blends_straight_alpha_bytes_as_straight_alpha():
    # The cut-out keeps the source colours under its transparent pixels. Drawn
    # with premultiplied blending those colours were ADDED to the canvas, so
    # the card showed the whole photo, brightened, instead of the cut-out.
    from pathlib import Path

    draw = (Path(__file__).resolve().parents[2] / "src/source/blender/editors/space_mixie"
            / "mixie_draw_moodboard_images.cc").read_text(encoding="utf-8")
    assert "const bool straight_alpha = is_srgb_image || image->source == IMA_SRC_MOVIE;" in draw
    assert "GPU_blend(straight_alpha ? GPU_BLEND_ALPHA : GPU_BLEND_ALPHA_PREMULT);" in draw
    assert ("GPU_blend(ibuf->float_buffer.data ? GPU_BLEND_ALPHA_PREMULT : GPU_BLEND_ALPHA);"
            in draw)
    preview = draw.split("void mixie_draw_moodboard_media_preview", 1)[1].split("\n}\n", 1)[0]
    assert "GPU_blend(GPU_BLEND_ALPHA);" in preview
    assert "GPU_blend(previous_blend);" in preview
