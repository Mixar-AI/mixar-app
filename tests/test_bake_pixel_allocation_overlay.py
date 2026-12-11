# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Pins the MIXAR-2200 bake pixel-buffer overlay (mixar-backend#2200).

`object_bake_api.cc` is upstream plus `MIXAR-2200` fenced hunks: low/high-poly
pixel-buffer null checks (with an event-simulation + `debug_value == 2200`
fault hook on low-poly), `uv_smooth` restore on cleanup, and canceling
`bake_startjob` when nothing baked. Harness proof: `bake_pixel_alloc_failure_e2e`.
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
REL = "editors/object/object_bake_api.cc"
OVERLAY = ROOT / "src/source/blender" / REL
MIXAR_SPDX = " * SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited\n"
MARKED = re.compile(r"[ \t]*/\* MIXAR-2200 begin \*/\n.*?[ \t]*/\* MIXAR-2200 end \*/\n", re.S)
ERROR_MSG = '"Not enough memory to allocate the bake pixel buffer"'


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8").replace("\r\n", "\n")


def _upstream():
    for base in (ROOT / "upstream", ROOT.parents[1] / "upstream"):
        path = base / "source/blender" / REL
        if path.exists():
            return _read(path)
    return None


def _body(text: str, signature: str) -> str:
    start = text.index(signature)
    return text[start : text.index("\n}\n", start)]


def test_overlay_only_differs_from_upstream_in_marked_hunks():
    upstream = _upstream()
    if upstream is None:
        pytest.skip("no upstream checkout")
    overlay = _read(OVERLAY)
    assert MIXAR_SPDX in overlay
    assert MARKED.sub("", overlay.replace(MIXAR_SPDX, "", 1)) == upstream


@pytest.mark.parametrize("alloc_name,var,first_use", [
    ('"bake pixels low poly"', "pixel_array_low", "bake_targets_populate_pixels"),
    ('"bake pixels high poly"', "pixel_array_high", "RE_bake_pixels_populate_from_objects"),
])
def test_pixel_allocations_check_null_before_use(alloc_name, var, first_use):
    body = _body(_read(OVERLAY), "static bool bake(const BakeAPIRender *bkr,")
    alloc = body.index(alloc_name)
    guard = body[alloc : body.index(first_use, alloc)]
    assert f"if ({var} == nullptr)" in guard
    assert f"BKE_report(reports, RPT_ERROR, {ERROR_MSG});" in guard
    assert "goto cleanup;" in guard


def test_fault_hook_requires_event_simulate_and_debug_value_once():
    text = _read(OVERLAY)
    assert text.count("G_FLAG_EVENT_SIMULATE") == 1
    assert text.count("debug_value") == 1
    assert "if ((G.f & G_FLAG_EVENT_SIMULATE) && G.debug_value == 2200) {" in text


def test_cleanup_restores_saved_multires_uv_smooth():
    body = _body(_read(OVERLAY), "static bool bake(const BakeAPIRender *bkr,")
    cleanup = body.index("\ncleanup:\n")
    save = body.index("mmd_uv_smooth_low = mmd_low->uv_smooth;")
    override = body.index("mmd_low->uv_smooth = SUBSURF_UV_SMOOTH_NONE;")
    restore = body.index("mmd_low->uv_smooth = mmd_uv_smooth_low;", cleanup)
    assert save < override < cleanup < restore


def test_bake_startjob_cancels_when_nothing_baked():
    text = _read(OVERLAY)
    bake_body = _body(text, "static bool bake(const BakeAPIRender *bkr,")
    assert bake_body.index("bkr->baked_any = true;") < bake_body.index("return ok;")
    job = _body(text, "static void bake_startjob(void *bkv, wmJobWorkerStatus *worker_status)")
    first_ret = job.index("return;")
    defer = job.index("BLI_SCOPED_DEFER(")
    assert job.index("bkr->baked_any = false;") < defer < first_ret
    assert "if (!bkr->baked_any)" in job[defer:first_ret]
    assert "worker_status->stop = true;" in job[defer:first_ret]
