#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
"""No-credit QA scenario: Image Tools on a selected still, gated by the catalog.

1. The LIVE catalog (needs a backend with the Nano Banana 3 migration): right-
   click a dropped still → Image Tools lists Remove Background, Cut Out…, Split
   into Layers, Upscale to 2K/4K/8K, Depth Map, Normal Map, Vectorize to SVG…
   and a disabled Edit Masked Area… (no mask yet).
2. Remove Background and Upscale to 4K, clicked like a user, each reach the
   queue with the backend task contract on the model that publishes those
   tasks. Only ``enqueue_generation`` is replaced (captures the call, submits
   nothing); restored in finally.
3. The same catalog with every ``image_tasks`` emptied (in memory, client
   only): no Image Tools entry at all.

4. ``QA_IMAGE_TOOLS_LIVE=1`` only (spends one ``image_gen`` charge): Remove
   Background for real on a drawn apple-and-mug still; the cut-out must land
   on the board as a new image with transparent pixels.

Launch a fresh isolated app (``$QA_HARNESS/run_qa_app_parallel.sh``), then:
    QA_HARNESS=/path/to/mixar-qa-harness MIXAR_QA_PORT=<port> \\
        python3 tests/qa/moodboard_image_tools_e2e.py
Vision: ``image-tools-menu.png`` shows the submenu; ``no-tools-menu.png`` has
no Image Tools row.
"""

import os
from pathlib import Path
import sys
import tempfile
import time

sys.path.insert(0, str(Path(os.environ["QA_HARNESS"]) / "scenarios"))
from lib import run_scenario  # noqa: E402
sys.path.insert(0, str(Path(__file__).parent))
from moodboard_drawer_e2e import drop, geometry, png, toggle  # noqa: E402

OUT = Path(os.environ.get("QA_SCENARIO_OUT", tempfile.mkdtemp(prefix="qa-image-tools-")))
TASK_OP = "MIXIE_OT_moodboard_image_task"

SWAP = '''
import copy, sys, types
from mixar.bootstrap import generation_catalog_cache as cache
from mixar.modules.common import job_queue
from mixar.modules.moodboard.ui.operators import image_task_ops
state = sys.modules.setdefault("qa_image_tools_state", types.ModuleType("qa_image_tools_state"))
with cache._lock:
    if not hasattr(state, "original"):
        state.original = cache._catalog
    fake = copy.deepcopy(state.original)
    if STRIP:
        for cap in fake["capabilities"]:
            for service in cap.get("services") or []:
                if service.get("key") == "image_gen":
                    for model in service.get("models") or []:
                        model["image_tasks"] = []
    cache._catalog = fake
    cache._bump_enum_version_locked()
state.calls = getattr(state, "calls", [])
if not hasattr(state, "enqueue"):
    state.enqueue = job_queue.enqueue_generation
    def capture(**kwargs):
        state.calls.append({k: kwargs.get(k) for k in ("job_type", "model", "payload", "name_prefix")})
        return object()
    job_queue.enqueue_generation = capture
    # image_task_ops imports it at call time, so the package attribute is the seam.
result = {task: model for task, model in image_task_ops.available_task_models().items()}
'''

RESTORE = '''
import sys
from mixar.bootstrap import generation_catalog_cache as cache
from mixar.modules.common import job_queue
state = sys.modules.pop("qa_image_tools_state", None)
if state is not None:
    with cache._lock:
        cache._catalog = state.original
        cache._bump_enum_version_locked()
    job_queue.enqueue_generation = state.enqueue
result = True
'''


def context_menu(qa, node_id, name):
    qa.click(surface="moodboard_media", text=node_id)
    qa.eval(f'''
w=drv.find_one(surface='moodboard_media', text={node_id!r})
x0,y0,x1,y1=w['rect']
drv.move_to(drv.main_window(),(x0+x1)//2,(y0+y1)//2)
result=True
''')
    qa.press("RIGHTMOUSE")
    qa.wait("bool(drv.find(popup=True))", timeout=6)
    time.sleep(.3)  # the native block exists before its first painted frame
    rows = [w["text"] for w in qa.find(popup=True)["widgets"]]
    qa.cmd("snap", path=str(OUT / f"{name}.png"))
    return rows


def run_tool(qa, node_id, label):
    rows = context_menu(qa, node_id, f"menu-before-{label}")
    assert "Image Tools" in rows, rows
    qa.click(popup=True, text="Image Tools")
    qa.wait(f"bool(drv.find(popup=True, op={TASK_OP!r}))", timeout=6)
    qa.click(popup=True, op=TASK_OP, text=label)
    qa.wait("not drv.find(popup=True)", timeout=6)


def run(qa):
    import lib

    OUT.mkdir(parents=True, exist_ok=True)
    qa.cmd("wait_login", timeout=90)
    qa.wait(lib.CATALOG_LOADED, timeout=45)
    lib.ensure_scenes_drawer(qa)
    lib.ensure_moodboard_area(qa)
    if geometry(qa)["amount"] < .02:
        toggle(qa, 1)
    node_id = drop(qa, png(OUT / "still.png", (90, 120, 160), width=256, height=256),
                   target={"surface": "moodboard_drawer_panel"})
    evidence = {}
    try:
        offered = qa.step("live catalog tasks", qa.eval, SWAP.replace("STRIP", "False"))
        evidence["offered"] = offered
        assert {"remove_background", "upscale", "layers"} <= set(offered), (
            "the backend publishes no image tasks (deploy the Nano Banana 3 migration)", offered)
        rows = context_menu(qa, node_id, "context-menu")
        assert "Image Tools" in rows, rows
        qa.click(popup=True, text="Image Tools")
        qa.wait(f"bool(drv.find(popup=True, op={TASK_OP!r}))", timeout=6)
        tools = [w["text"] for w in qa.find(popup=True, op=TASK_OP)["widgets"]]
        qa.cmd("snap", path=str(OUT / "image-tools-menu.png"))
        evidence["tools"] = tools
        for label in ("Remove Background", "Split into Layers", "Upscale to 8K", "Depth Map",
                      "Normal Map", "Vectorize to SVG…", "Edit Masked Area…"):
            assert label in tools, (label, tools)
        qa.press("ESC")
        qa.wait("not drv.find(popup=True)", timeout=5)

        run_tool(qa, node_id, "Remove Background")
        run_tool(qa, node_id, "Upscale to 4K")
        calls = qa.eval('import sys; result = sys.modules["qa_image_tools_state"].calls')
        evidence["calls"] = [
            {"model": c["model"], "params": c["payload"]["params"],
             "roles": c["payload"].get("reference_image_roles"),
             "refs": len(c["payload"]["reference_images_b64"])} for c in calls
        ]
        assert [c["params"] for c in evidence["calls"]] == [
            {"task": "remove_background"}, {"task": "upscale", "resolution": "4K"}], evidence
        assert all(c["refs"] == 1 for c in evidence["calls"]), evidence
        assert [c["model"] for c in evidence["calls"]] == [
            offered["remove_background"], offered["upscale"]], evidence

        qa.eval(SWAP.replace("STRIP", "True"))
        rows = context_menu(qa, node_id, "no-tools-menu")
        evidence["rows_without_tasks"] = rows
        assert "Image Tools" not in rows, rows
        qa.press("ESC")
    finally:
        qa.eval(RESTORE)
    if os.environ.get("QA_IMAGE_TOOLS_LIVE") == "1":
        evidence["live"] = qa.step("live remove background", live_remove_background, qa)
    return evidence


SCENE_STILL = '''
from PIL import Image, ImageDraw
im = Image.new("RGB", (1000, 500), (200, 190, 170)); d = ImageDraw.Draw(im)
d.rectangle([0, 380, 1000, 500], fill=(120, 85, 50))
d.ellipse([200, 230, 360, 390], fill=(200, 30, 30))
d.rectangle([600, 210, 740, 385], fill=(40, 80, 170))
im.save(PATH)
result = True
'''

CUTOUTS = (f"sorted(i.image.name for i in drv.main_window().scene.mixie_moodboard_images "
           f"if i.image and i.image.name.startswith('scene-still_cutout'))")


def live_remove_background(qa):
    path = OUT / "scene-still.png"
    qa.eval(SCENE_STILL.replace("PATH", repr(str(path))))
    node_id = drop(qa, str(path), target={"surface": "moodboard_drawer_panel"})
    before = qa.eval(f"result={CUTOUTS}")
    started = time.time()
    run_tool(qa, node_id, "Remove Background")
    qa.wait(f"len({CUTOUTS}) > {len(before)}", timeout=300)
    seconds = round(time.time() - started, 1)
    name = [n for n in qa.eval(f"result={CUTOUTS}") if n not in before][0]
    stats = qa.eval(f'''
import numpy as np
img = bpy.data.images[{name!r}]
px = np.empty(len(img.pixels), dtype=np.float32); img.pixels.foreach_get(px)
a = px.reshape(-1, 4)[:, 3]
result = {{"size": list(img.size), "transparent": float((a < .05).mean()), "opaque": float((a > .95).mean())}}
''')
    time.sleep(1)
    qa.cmd("snap", path=str(OUT / "live-cutout.png"))
    assert stats["size"] == [1000, 500], stats
    assert .5 < stats["transparent"] < .98 and stats["opaque"] > .02, stats
    return {"image": name, "seconds": seconds, **stats}


if __name__ == "__main__":
    run_scenario("moodboard_image_tools_e2e", run)
