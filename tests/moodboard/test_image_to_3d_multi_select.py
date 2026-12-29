# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Image to 3D queues one job per selected moodboard still.

Both Generate operators (the catalog-driven ``mixie.model_gen_generate`` the
island 3D pane dispatches to, and the legacy ``mixie.image_to_3d_generate``)
used to read only the first selected still, so N references on the strip
produced a single model.
"""

import runpy
import sys
from base64 import b64decode
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from mixar.modules.moodboard.core.model_gen_inputs import (
    selected_input_images,
    tab_input_images,
)

OPS = Path(__file__).resolve().parents[2] / "src/scripts/mixar/modules/moodboard/ui/operators"


def _image(name):
    return SimpleNamespace(name=name, source="FILE")


def _item(image, *, selected=True, group="", main_group=""):
    return SimpleNamespace(
        image=image, selected=selected, embedded_node_id="",
        turnaround_group=group, turnaround_main_group=main_group, view_type="LEFT",
    )


def _scene(*items):
    return SimpleNamespace(mixie_moodboard_images=list(items), mixie_moodboard_action_nodes=[])


def test_every_selected_still_is_an_input():
    a, b, c = _image("fable.png"), _image("barscene3.png"), _image("other.png")
    scene = _scene(_item(a), _item(b), _item(c, selected=False))
    assert selected_input_images(scene) == [a, b]


def test_companion_view_rides_its_selected_frontal_image():
    front, side, other = _image("front"), _image("side"), _image("other")
    scene = _scene(
        _item(front, main_group="g1"),
        _item(side, group="g1"),
        _item(other),
    )
    assert selected_input_images(scene) == [front, other]


def test_companion_alone_is_still_submitted():
    front, side = _image("front"), _image("side")
    scene = _scene(_item(front, selected=False, main_group="g1"), _item(side, group="g1"))
    assert selected_input_images(scene) == [side]


def test_tab_upload_mode_is_its_single_reference():
    a, up = _image("a"), _image("upload")
    scene = _scene(_item(a))
    assert tab_input_images(scene, SimpleNamespace(use_selected_image=False, reference_image=up)) == [up]
    assert tab_input_images(scene, SimpleNamespace(use_selected_image=False, reference_image=None)) == []
    assert tab_input_images(scene, SimpleNamespace(use_selected_image=True, reference_image=up)) == [a]


def test_model_gen_operator_submits_each_input():
    src = (OPS / "model_gen_ops.py").read_text()
    assert "first_selected_reference_still" not in src
    assert "tab_input_images(scene, tab)" in src
    assert "for image in images:" in src


def test_legacy_operator_submits_each_selected_image():
    src = (OPS / "image_to_3d_ops.py").read_text()
    assert "selected[0].image" not in src
    assert "selected_input_images(scene)" in src
    assert "for img in [image, *extra_images]" in src


@pytest.fixture
def bpy():
    # Other tests reinstall the mock during collection. Match run_path's import.
    return sys.modules["bpy"]


@pytest.fixture
def models(monkeypatch):
    from mixar.bootstrap import generation_catalog_cache as catalog

    slugs = ["picked", "middle", "last"]
    monkeypatch.setattr(catalog, "is_loaded", lambda: True)
    monkeypatch.setattr(catalog, "get_model_enum_items", lambda service: [(s, s, "") for s in slugs])
    return slugs


@pytest.fixture
def shortcut(monkeypatch, bpy, models):
    from mixar.modules.common import job_queue
    from mixar.modules.common.job_queue.ui.lists import queue_uilist
    from mixar.modules.common.utils import image_utils

    jobs = []

    def enqueue(*, model, payload, **kwargs):
        jobs.append((model, payload["prompt"], b64decode(payload["image_bytes_b64"])))
        return object()

    monkeypatch.setattr(job_queue, "enqueue_generation", enqueue)
    monkeypatch.setattr(image_utils, "compress_for_service", lambda image, service: image.name.encode())
    monkeypatch.setattr(queue_uilist, "mark_enqueued", Mock())
    # Load real operator methods without inheriting the standalone bpy mock.
    monkeypatch.setattr(sys.modules["bpy.types"], "Operator", object)
    popups = runpy.run_path(str(OPS / "generative_popup_ops.py"))
    generate = runpy.run_path(str(OPS / "image_to_3d_ops.py"))["MIXIE_OT_image_to_3d_generate"]()
    generate.image_name = ""
    scene = _scene(_item(_image("board")))
    scene.mixie_image_to_3d_use_selected = True
    scene.mixie_image_to_3d_image = None
    scene.mixie_image_to_3d_model = "picked"
    scene.mixie_image_to_3d_prompt = "original"
    scene.mixie_moodboard_sidebar = SimpleNamespace(tab_image_to_3d=SimpleNamespace(
        model="tab-model", prompt="tab prompt", use_selected_image=False,
        reference_image=_image("tab upload")))
    context = SimpleNamespace(scene=scene, area=Mock(), window_manager=Mock())
    popup = popups["MIXIE_OT_image_to_3d_popup"]()
    popup.properties = SimpleNamespace(confirmed=False)
    popup.invoke(context, None)
    popup.layout = Mock()
    row = popup.layout.row.return_value
    row.context_pointer_set.side_effect = context.__setattr__
    row.context_string_set.side_effect = context.__setattr__
    wrapper = popups["MIXIE_OT_image_to_3d_generate_and_close"]()

    def generate_op(*, from_chat=False, model="", prompt=""):
        generate.from_chat, generate.model, generate.prompt = from_chat, model, prompt
        if from_chat:
            # Match the scene prompt's 1,024-byte RNA limit.
            clipped = scene.mixie_image_to_3d_prompt.encode()[:1024]
            scene.mixie_image_to_3d_prompt = clipped.decode("utf8", "ignore")
        generate.report = Mock()
        result = generate.execute(context)
        for call in generate.report.call_args_list:
            levels, message = call.args
            if "ERROR" in levels:
                raise RuntimeError(message)
        return result

    monkeypatch.setattr(bpy.ops.mixie, "image_to_3d_generate", generate_op)
    return context, popup, wrapper, jobs


def test_shortcut_uses_its_own_fields(shortcut):
    context, popup, wrapper, jobs = shortcut
    scene = context.scene
    scene.mixie_image_to_3d_prompt = " typed "
    popup.draw(context)
    assert wrapper.execute(context) == {"FINISHED"}
    assert jobs == [("picked", "typed", b"board")]
    popup.cancel(context)
    assert scene.mixie_image_to_3d_prompt == ""
    assert scene.mixie_image_to_3d_use_selected


@pytest.fixture
def picker(shortcut, monkeypatch, bpy, tmp_path):
    from mixar.modules.common.utils import file_select_utils

    monkeypatch.setattr(file_select_utils, "mark_file_select_executed", Mock())
    refs = runpy.run_path(str(OPS / "image_to_3d_reference_ops.py"),
                          run_name="mixar.modules.moodboard.ui.operators.image_to_3d_reference_ops")
    picker = refs["MIXIE_OT_image_to_3d_pick_image"]()
    path = tmp_path / "chair.png"
    path.touch()
    picker.filepath, picker.report, picker.from_popup = str(path), Mock(), False
    monkeypatch.setattr(bpy.data.images, "load",
                        lambda path, **kwargs: SimpleNamespace(name=Path(path).name, pack=Mock()))
    return picker


@pytest.mark.parametrize("board_selected", [True, False])
def test_shortcut_sends_picked_file(shortcut, board_selected, picker):
    context, popup, wrapper, jobs = shortcut
    context.scene.mixie_moodboard_images[0].selected = board_selected
    popup.layout.row.return_value.operator.return_value = picker
    popup.draw(context)
    assert picker.execute(context) == {"FINISHED"}
    assert context.scene.mixie_moodboard_sidebar.tab_image_to_3d.reference_image.name == "tab upload"
    popup.draw(context)
    assert wrapper.execute(context) == {"FINISHED"}
    assert jobs == [("picked", "original", b"chair.png")]
    popup.cancel(context)
    assert not context.scene.mixie_image_to_3d_use_selected


def test_island_pick_preserves_shortcut_selection_and_file(shortcut, picker):
    from mixar.modules.agent_bubble.core.references import remove_reference

    context, popup, wrapper, jobs = shortcut
    scene = context.scene
    scene.mixie_image_to_3d_image = _image("previous")
    assert picker.execute(context) == {"FINISHED"}
    assert remove_reference(scene, "chair.png", "MODEL_UPLOAD")
    assert scene.mixie_image_to_3d_use_selected
    assert scene.mixie_image_to_3d_image.name == "previous"
    popup.draw(context)
    assert wrapper.execute(context) == {"FINISHED"}
    assert jobs == [("picked", "original", b"board")]


def test_shortcut_generate_closes_the_popup(shortcut):
    context, popup, wrapper, _ = shortcut
    popup.draw(context)
    confirm = popup.layout.row.return_value.template_popup_confirm
    confirm.assert_called_once()
    assert confirm.call_args.args == (wrapper.bl_idname,)
    assert confirm.call_args.kwargs["cancel_default"]
    assert wrapper.poll(context)


def test_shortcut_refusal_keeps_the_prompt(shortcut):
    context, popup, wrapper, jobs = shortcut
    context.scene.mixie_image_to_3d_prompt = "retry"
    context.scene.mixie_moodboard_images[0].selected = False
    popup.draw(context)
    with pytest.raises(RuntimeError, match="No image selected"):
        wrapper.execute(context)
    popup.cancel(context)
    assert context.scene.mixie_image_to_3d_prompt == "retry"
    assert not jobs


def test_shortcut_refuses_removed_model(shortcut):
    context, popup, wrapper, jobs = shortcut
    popup.draw(context)
    # Blender returns an empty identifier when the saved enum index disappears.
    context.scene.mixie_image_to_3d_model = ""
    with patch("mixar.bootstrap.generation_catalog_cache.get_default_model_slug", return_value="other"):
        with pytest.raises(RuntimeError, match="Choose a model"):
            wrapper.execute(context)
    assert not jobs


@pytest.mark.parametrize("refreshed", [
    ["picked", "last"], ["middle", "last"], ["last", "picked", "middle"],
])
def test_shortcut_refuses_replaced_model(shortcut, models, refreshed):
    context, popup, wrapper, jobs = shortcut
    context.scene.mixie_image_to_3d_model = models[1]
    popup.draw(context)
    models[:] = refreshed
    context.scene.mixie_image_to_3d_model = models[1]
    popup.draw(context)
    with pytest.raises(RuntimeError, match="Choose a model"):
        wrapper.execute(context)
    assert not jobs


def test_shortcut_accepts_new_selection_at_unchanged_position(shortcut, models):
    context, popup, wrapper, jobs = shortcut
    popup.draw(context)
    context.scene.mixie_image_to_3d_model = models[1]
    models.pop()
    assert wrapper.execute(context) == {"FINISHED"}
    assert jobs == [("middle", "original", b"board")]


def test_shortcut_reports_error_even_after_queueing_a_still(shortcut):
    context, popup, wrapper, jobs = shortcut
    context.scene.mixie_moodboard_images.extend([
        _item(_image("front"), main_group="set"), _item(_image("side"), group="set")])
    popup.draw(context)
    with pytest.raises(RuntimeError, match="cannot use the 1-view set"):
        wrapper.execute(context)
    assert jobs == [("picked", "original", b"board")]


def test_shortcut_escape_restores_draft(shortcut):
    context, popup, _, jobs = shortcut
    context.scene.mixie_image_to_3d_prompt = "discard"
    popup.cancel(context)
    assert context.scene.mixie_image_to_3d_prompt == "original"
    assert not jobs


def test_island_fallback_still_submits_tab_fields(shortcut, bpy):
    _, _, _, jobs = shortcut
    assert bpy.ops.mixie.image_to_3d_generate() == {"FINISHED"}
    assert jobs == [("tab-model", "tab prompt", b"tab upload")]


def test_quick_prompt_uses_its_own_prompt(shortcut, bpy):
    context, _, _, jobs = shortcut
    context.scene.mixie_image_to_3d_prompt = "chair"
    context.scene.mixie_image_to_3d_image = _image("attachment")
    assert bpy.ops.mixie.image_to_3d_generate(from_chat=True, model="chat") == {"FINISHED"}
    assert jobs == [("chat", "chair", b"attachment")]


def test_quick_prompt_keeps_text_beyond_scene_limit(shortcut, monkeypatch):
    from mixar.modules.space_mixie_chat.ui.operators import generate_ops as chat

    context, _, _, jobs = shortcut
    prompt = "é" * 512 + " keep the tail"
    monkeypatch.setattr(chat, "_resolve_chat_input_image", lambda *_: (_image("attachment"), False))
    monkeypatch.setattr(chat, "_chosen_model", lambda *_: "chat")
    for name in ("add_slot_loader", "register_generation_poll", "redraw_chat_areas"):
        monkeypatch.setattr(chat, name, Mock())
    assert chat._handle_image_to_3d(Mock(), context, prompt, []) == {"FINISHED"}
    assert jobs == [("chat", prompt, b"attachment")]
