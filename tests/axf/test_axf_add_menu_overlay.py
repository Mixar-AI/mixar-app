# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Pins `src/scripts/startup/bl_ui/node_add_menu_shader.py`: upstream's shader Add
menu plus the two AxF closures, and nothing else.

The first copy of this overlay came from an older Blender and outlived the port to
5.3, so it silently dropped 5.3's nodes from the Add menu (Light Evaluation, Light
Info, Shadow Raycast, Light Accumulation, the Utilities > Text submenu, Boolean and
Integer Math, Index Switch, Switch, ...). On an upstream bump, re-copy upstream's
file and re-insert the AxF block after the Principled Hair BSDF entry."""

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
REL = "scripts/startup/bl_ui/node_add_menu_shader.py"
OVERLAY = ROOT / "src" / REL
# A linked worktree has no submodule checkout of its own; read the main checkout's.
UPSTREAM_CANDIDATES = (ROOT / "upstream" / REL, ROOT.parents[1] / "upstream" / REL)
AXF_BLOCK = '''        # Mixar: X-Rite AxF closures (the only change to upstream's menu).
        self.node_operator(
            layout,
            "ShaderNodeBsdfAxFCarPaint",
            poll=object_material_shader_nodes_poll(context),
        )
        self.node_operator(
            layout,
            "ShaderNodeBsdfAxFSvbrdf",
            poll=object_material_shader_nodes_poll(context),
        )
'''


def test_the_axf_nodes_are_in_the_shader_menu():
    ov = OVERLAY.read_text(encoding="utf-8")
    assert ov.count(AXF_BLOCK) == 1
    # They sit with the other BSDFs, right after Principled Hair.
    hair = ov.index('"ShaderNodeBsdfHairPrincipled"')
    assert hair < ov.index(AXF_BLOCK) < ov.index('"ShaderNodeBsdfRayPortal"')


def test_the_overlay_is_upstream_plus_the_axf_block():
    upstream = next((p for p in UPSTREAM_CANDIDATES if p.exists()), None)
    if upstream is None:
        pytest.skip("upstream submodule not checked out")
    ov = OVERLAY.read_text(encoding="utf-8")
    unpatched = ov.replace(AXF_BLOCK, "", 1)
    if unpatched != upstream.read_text(encoding="utf-8"):
        pytest.fail(
            "node_add_menu_shader.py drifted from upstream: re-copy upstream's file and "
            "re-insert the AxF block after the Principled Hair BSDF entry"
        )
