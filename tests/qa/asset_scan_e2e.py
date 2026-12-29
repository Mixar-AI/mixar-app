# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

"""Run on a fresh isolated Dev profile with QA_HARNESS and MIXAR_QA_PORT.
The training HTTP transport is stubbed. The disposable library lives in the app session temp dir.
"""

import os
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(os.environ["QA_HARNESS"]) / "scenarios"))
from lib import run_scenario

REFRESH = "MIXIE_OT_refresh_libraries"
BUSY = "bpy.context.window_manager.mixie_counting_assets"
SETUP = """
import bpy, tempfile, pathlib, shutil
a = max(bpy.context.screen.areas, key=lambda area: area.width * area.height)
a.ui_type = "ASSETS"
a.spaces.active.show_region_toolbar = True
root = pathlib.Path(tempfile.mkdtemp(dir=bpy.app.tempdir))
obj = bpy.data.objects.new("Oak Chair", None)
obj.asset_mark()
bpy.data.libraries.write(str(root/"Seats.blend"), {obj})
bpy.data.objects.remove(obj)
for i in range(300):
    shutil.copyfile(root/"Seats.blend", root/f"Other{i}.blend")
lib = bpy.context.preferences.filepaths.asset_libraries.new(name="QA Seats", directory=str(root))
result = lib.name
"""
HEARTBEAT = """
import time
drv.scan_ticks = []
def beat(clock=time.monotonic, ticks=drv.scan_ticks, wm=bpy.context.window_manager,
         deadline=time.monotonic()+5):
    if wm.mixie_counting_assets:
        ticks.append(clock())
    elif ticks or clock() > deadline:
        return None
    return .01
bpy.app.timers.register(beat)
result = True
"""


MOCK_TRAIN = """
from mixar.modules.asset_search.core import train_api as api, train_stream as stream
from mixar.modules.asset_search.core import library_enrollment as en
from types import SimpleNamespace
import json
drv.old_asset = (api.train_client, stream.train_client, en._cache)
en._cache = {fixture_name}
drv.train_calls = []
def post(url, data, files=None, *, ns=SimpleNamespace, j=json, calls=drv.train_calls, **kwargs):
    rows = j.loads(data["metadata"])
    calls.append([url.rsplit("/", 1)[-1], len(rows), len(files or []), data.get("metadata_checksum")])
    return ns(success=True, data=dict(action="incremental", new_assets=[rows[0]],
                                      metadata_checksum="qa", images_embedded=1))
api.train_client = stream.train_client = lambda p=post, ns=SimpleNamespace: ns(post=p)
result = True
"""
RESTORE = """
from mixar.modules.asset_search.core import train_api as api, train_stream as stream
from mixar.modules.asset_search.core import library_enrollment as en
api.train_client, stream.train_client, en._cache = drv.old_asset
result = True
"""


def run(qa):
    out = Path(os.getenv("QA_SCENARIO_OUT", "/tmp/mixar-asset-snaps"))
    out.mkdir(parents=True, exist_ok=True)
    name = qa.eval(SETUP)
    qa.wait("bool(drv.find(op='MIXIE_OT_refresh_libraries'))", timeout=10)
    time.sleep(.7)
    qa.step("Start refresh", qa.click, op=REFRESH)
    qa.wait(BUSY, timeout=3)
    qa.step("Cancel", qa.press, "ESC")
    qa.wait("not " + BUSY, timeout=3)
    qa.wait("any(w.get('enabled') for w in drv.find(op='MIXIE_OT_refresh_libraries'))", timeout=5)
    time.sleep(.4)
    qa.eval(HEARTBEAT)
    qa.step("Refresh after cancellation", qa.click, op=REFRESH)
    qa.wait(BUSY, timeout=3)
    qa.wait("not " + BUSY, timeout=60)
    count = qa.eval(f"result=bpy.context.window_manager.mixie_asset_libraries[{name!r}].asset_count")
    assert count == 301, count
    ticks = qa.eval("result=drv.scan_ticks")
    assert len(ticks) >= 3, ticks
    gap = max(b - a for a, b in zip(ticks, ticks[1:]))
    assert gap < .1, gap
    qa.cmd("snap", path=str(out / "counts.png"), target={"op": REFRESH}, margin=425)
    qa.step("Refresh for progress capture", qa.click, op=REFRESH)
    qa.wait(BUSY, timeout=3)
    time.sleep(.25)
    qa.cmd("snap", path=str(out / "progress.png"), target={"op": REFRESH}, margin=425)
    qa.wait("not " + BUSY, timeout=60)
    qa.eval(f"fixture_name={name!r}\n" + MOCK_TRAIN)
    try:
        qa.step("Train one changed asset", qa.click, op="MIXIE_OT_train_asset_model")
        state = "bpy.context.window_manager.mixie_training_progress"
        qa.wait(state + ".is_training", timeout=5)
        qa.wait("not " + state + ".is_training", timeout=90)
        calls = qa.eval("result=drv.train_calls")
        assert calls == [["prepare", 301, 0, None], ["train", 1, 1, "qa"]], calls
        assert qa.eval("result=bpy.context.scene.mixie_asset_training.last_summary_success")
    finally:
        qa.eval(RESTORE)
    return dict(count=count, ticks=len(ticks), max_gap_ms=round(gap * 1000, 1))


if __name__ == "__main__":
    run_scenario("asset_scan_e2e", run)
