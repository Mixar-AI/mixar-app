# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later
"""Image Tools: catalog-gated image tasks on a selected still."""

import ast
from pathlib import Path

import pytest

from mixar.modules.moodboard.core.image_tasks import (
    ACTIONS,
    VECTORIZE_DEFAULT_PROMPT,
    action_available,
    build_payload,
    task_models,
)

ROOT = Path(__file__).resolve().parents[2]
MOODBOARD = ROOT / "src/scripts/mixar/modules/moodboard"

CATALOG = [
    {"slug": "pro", "image_tasks": []},
    {"slug": "nb3", "is_default": False,
     "image_tasks": ["segment", "remove_background", "layers", "upscale", "svg",
                     "depth", "normals", "inpaint"]},
]


def test_task_models_map_each_offered_task_to_a_model():
    tasks = task_models(CATALOG)
    assert tasks["layers"] == "nb3" and "instance_segmentation" not in tasks
    assert task_models([]) == {}


def test_actions_are_hidden_without_a_model_offering_them():
    assert action_available(ACTIONS["LAYERS"], CATALOG)
    assert not action_available(ACTIONS["LAYERS"], [{"slug": "pro", "image_tasks": []}])


def test_remove_background_sends_the_source_with_its_role():
    payload = build_payload(ACTIONS["REMOVE_BACKGROUND"], "SRC")
    assert payload == {
        "prompt": "", "params": {"task": "remove_background"},
        "reference_images_b64": ["SRC"], "reference_image_roles": ["source_image"],
    }


def test_cut_out_needs_a_description():
    with pytest.raises(ValueError):
        build_payload(ACTIONS["CUT_OUT"], "SRC", prompt="  ")
    payload = build_payload(ACTIONS["CUT_OUT"], "SRC", prompt=" the  red chair ")
    assert payload["prompt"] == "the red chair"
    assert payload["params"] == {"task": "segment"}


@pytest.mark.parametrize("key,size", [("UPSCALE_2K", "2K"), ("UPSCALE_4K", "4K"), ("UPSCALE_8K", "8K")])
def test_upscale_sets_resolution_and_never_a_prompt(key, size):
    payload = build_payload(ACTIONS[key], "SRC", prompt="ignored")
    assert payload["params"] == {"task": "upscale", "resolution": size}
    assert payload["prompt"] == ""
    assert "reference_image_roles" not in payload


def test_vectorize_has_a_default_prompt():
    payload = build_payload(ACTIONS["VECTORIZE"], "SRC")
    assert payload["prompt"] == VECTORIZE_DEFAULT_PROMPT
    assert payload["params"] == {"task": "svg"}


def test_edit_mask_sends_base_then_mask_and_needs_both():
    with pytest.raises(ValueError):
        build_payload(ACTIONS["EDIT_MASK"], "SRC", prompt="a mug")
    with pytest.raises(ValueError):
        build_payload(ACTIONS["EDIT_MASK"], "SRC", prompt="", mask_b64="M")
    payload = build_payload(ACTIONS["EDIT_MASK"], "SRC", prompt="a mug", mask_b64="M")
    assert payload["reference_images_b64"] == ["SRC", "M"]
    assert payload["reference_image_roles"] == ["base_image", "edit_mask"]
    assert payload["params"] == {"task": "inpaint"}


def test_every_action_maps_to_a_backend_task():
    known = {"segment", "remove_background", "layers", "upscale", "svg", "depth",
             "normals", "inpaint", "instance_segmentation"}
    assert {a.task for a in ACTIONS.values()} <= known


# -- source pins (bpy is a mock here) -------------------------------------------

def test_operator_runs_through_the_image_queue_and_gates_on_the_catalog():
    src = (MOODBOARD / "ui/operators/image_task_ops.py").read_text(encoding="utf-8")
    assert 'kind="image"' in src and "job_type=SERVICE_KEY" in src
    assert "available_task_models().get(action.task)" in src
    assert "keep_svg_hook if action.task == \"svg\"" in src


def test_menu_rows_are_gated_on_offered_tasks():
    src = (MOODBOARD / "ui/moodboard_image_tools_menu.py").read_text(encoding="utf-8")
    assert "available_task_models()" in src
    menus = (MOODBOARD / "ui/moodboard_menus.py").read_text(encoding="utf-8")
    assert "draw_image_tools_entry(layout)" in menus


def test_svg_is_fetched_off_the_main_thread_and_kept_on_the_card():
    src = (MOODBOARD / "ui/operators/image_svg_ops.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    hook = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "keep_svg_hook")
    fetch = next(n for n in ast.walk(hook) if isinstance(n, ast.FunctionDef) and n.name == "fetch")
    assert "fetch(urls[0], limit=_MAX_SVG_BYTES)" in ast.unparse(fetch)
    assert "<svg" in ast.unparse(fetch)
    # The worker never touches bpy; the timer is registered by the hook itself.
    assert "bpy" not in ast.unparse(fetch)
    hook_top = "\n".join(ast.unparse(n) for n in hook.body if not isinstance(n, ast.FunctionDef))
    assert "bpy.app.timers.register(attach" in hook_top and "threading.Thread(" in hook_top


def test_segment_workers_never_register_timers():
    src = (MOODBOARD / "core/scene_segment_manager.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    work = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "work")
    body = ast.unparse(work)
    assert "bpy" not in body and "_defer(" not in body
    assert "self._outcomes.put(outcome)" in body
    # The cut-out is submitted to the image queue from the main-thread pump.
    assert "queue.submit(job)" in src


@pytest.mark.parametrize("path", [
    "core/image_tasks.py", "core/model_segment.py", "core/model_segment_runner.py",
    "core/scene_segment_manager.py", "ui/operators/image_task_ops.py",
    "ui/operators/image_svg_ops.py", "ui/moodboard_image_tools_menu.py",
])
def test_client_names_no_vendor(path):
    source = (MOODBOARD / path).read_text(encoding="utf-8").lower()
    assert "nano banana" not in source and "gemini" not in source


def test_new_files_stay_under_the_line_limit():
    for path in ("core/image_tasks.py", "core/model_segment.py", "core/model_segment_runner.py",
                 "core/scene_segment_manager.py", "core/segment_mask_job.py",
                 "core/mask_result_images.py", "core/mask_result_card.py",
                 "ui/operators/mask_view_ops.py", "ui/operators/image_task_ops.py",
                 "ui/operators/image_svg_ops.py", "ui/moodboard_image_tools_menu.py",
                 "ui/moodboard_menus.py"):
        assert len((MOODBOARD / path).read_text(encoding="utf-8").splitlines()) <= 500, path


def test_result_fetch_refuses_anything_but_https():
    import pytest
    from mixar.modules.moodboard.core import result_fetch

    for url in ("file:///etc/passwd", "http://example.com/a.svg", "ftp://x/y", ""):
        with pytest.raises(ValueError, match="https"):
            result_fetch.fetch(url)
    handlers = {type(h).__name__ for h in result_fetch._OPENER.handlers}
    assert "FileHandler" not in handlers and "HTTPHandler" not in handlers


def test_segment_submit_checks_the_connection_block_on_the_callers_thread():
    src = (MOODBOARD / "core/scene_segment_manager.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    request = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "_request")
    top = "\n".join(ast.unparse(n) for n in request.body if not isinstance(n, ast.FunctionDef))
    assert top.index("check_direct_submit()") < top.index("threading.Thread(")
    assert "persistent=True" in src


def test_results_are_named_after_their_source_and_action():
    # name_prefix alone loses to the server's file name ("generated_image_…").
    src = (MOODBOARD / "ui/operators/image_task_ops.py").read_text(encoding="utf-8")
    assert "base_name=result_base_name(item.image.name, action.name_prefix)" in src
    tree = ast.parse(src)
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "result_base_name")
    ns = {}
    exec(compile(ast.Module(body=[fn], type_ignores=[]), "x", "exec"), ns)
    assert ns["result_base_name"]("apple.png", "cutout") == "apple_cutout"
    assert ns["result_base_name"]("still", "depth") == "still_depth"
