# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Pins the Vulkan query-pool overlay: upstream's `vk_query.cc` with one hunk fenced by
`/* MIXAR-2355 begin */ ... /* MIXAR-2355 end */`.

Gizmo hover selection (`gpu_select_sample_query.cc`) deletes its `VKQueryPool` right after
`get_occlusion_result`, and the destructor destroys the Vulkan pools at once. The queued
reset/begin/end query commands hold those pools by handle and are recorded by the
submission thread. Upstream only waits for the GPU timeline, and a failed timeline wait is
logged and ignored, so the pools could be destroyed while the submission thread was still
recording: five 4.5.10 reports from one Windows NVIDIA machine fault in the driver under
`VKEndQueryNode::build_commands` (3) and `VKBeginQueryNode::build_commands` (2), at the
same driver instruction. The hunk waits for the submission itself first.
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
OVERLAY = ROOT / "src/source/blender/gpu/vulkan/vk_query.cc"
MIXAR_SPDX = " * SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited\n"
MARKED = re.compile(r"[ \t]*/\* MIXAR-2355 begin \*/\n.*?[ \t]*/\* MIXAR-2355 end \*/\n", re.S)
REPLACED = (
    "  context.flush_render_graph(RenderGraphFlushFlags::SUBMIT |\n"
    "                             RenderGraphFlushFlags::WAIT_FOR_COMPLETION |\n"
    "                             RenderGraphFlushFlags::RENEW_RENDER_GRAPH);\n"
)


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8").replace("\r\n", "\n")


def _upstream():
    # A linked worktree has no submodule checkout of its own; read the main checkout's.
    for base in (ROOT, ROOT.parents[1]):
        path = base / "upstream/source/blender/gpu/vulkan/vk_query.cc"
        if path.exists():
            return path
    return None


def test_pools_outlive_the_recording_of_their_query_commands():
    body = _read(OVERLAY).split("void VKQueryPool::get_occlusion_result")[1]
    hunks = MARKED.findall(body)
    assert len(hunks) == 1
    hunk = hunks[0]
    # Block until the submission thread has recorded the graph, whatever the device state.
    assert "RenderGraphFlushFlags::WAIT_FOR_SUBMISSION" in hunk
    assert "WAIT_FOR_COMPLETION" not in body
    flush = hunk.index("const TimelineValue timeline = context.flush_render_graph(")
    wait = hunk.index("VKBackend::get().device.wait_for_timeline(timeline);")
    assert flush < wait
    # Results are still read only after the GPU finished, and before the pools can go.
    assert body.index("MIXAR-2355 end") < body.index("vkGetQueryPoolResults")


def test_the_overlay_only_differs_from_upstream_in_the_marked_hunk():
    """Keep the overlay a one-hunk patch so an upstream bump is a re-copy."""
    upstream = _upstream()
    if upstream is None:
        pytest.skip("no upstream checkout")
    overlay = _read(OVERLAY)
    assert MIXAR_SPDX in overlay
    assert len(MARKED.findall(overlay)) == 1
    assert MARKED.sub(REPLACED, overlay.replace(MIXAR_SPDX, "", 1)) == _read(upstream)
