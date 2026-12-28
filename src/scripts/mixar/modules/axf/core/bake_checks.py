# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""What Bake to Standard Material cannot carry from an AxF material, so it says so
instead of dropping it silently.

- An artist control driven by a link (a texture, a driver graph) is baked at its default:
  the bake turns one AxF node into constant controls, it does not evaluate node graphs.
- Anything else that shapes the surface is not in the baked material, which is built
  from the AxF node alone: a Surface output that does not come straight from it (a Mix
  Shader, a decal), a Volume or Displacement output, a second AxF node.
"""

from __future__ import annotations

from mixar.modules.common.i18n import n_

# Artist controls per AxF node type (the coordinate and tangent inputs are placement, not
# controls: the bake places its maps the same way, core/bake_uv.py).
CAR_PAINT_CONTROLS = ("Tint", "Flake Strength", "Orange Peel", "Coat Reflection", "Coat Roughness", "Normal")
SVBRDF_CONTROLS = ("Diffuse Tint", "Specular Tint", "Roughness", "Normal Strength", "Normal")

# Reasons, marked for extraction; translated at display time (summary()).
SURFACE_NOT_DIRECT = n_("the Surface output does not come straight from the AxF node")
VOLUME = n_("the Volume output")
DISPLACEMENT = n_("the Displacement output")
MORE_AXF_NODES = n_("another AxF node")


def linked_controls(node, names) -> list:
    """The controls in names that a link drives (the bake uses their default)."""
    out = []
    for name in names:
        sock = node.inputs.get(name)
        if sock is not None and sock.is_linked:
            out.append(name)
    return out


def _output_node(nt):
    outs = [n for n in nt.nodes if n.bl_idname == "ShaderNodeOutputMaterial"]
    return next((n for n in outs if n.is_active_output), outs[0] if outs else None)


def other_shading(mat, node, axf_idnames) -> list:
    """Reasons the material's look depends on more than node (empty: node is all of it)."""
    nt = mat.node_tree
    out = _output_node(nt)
    reasons = []
    if out is not None:
        surface = out.inputs.get("Surface")
        if surface is not None and surface.is_linked and surface.links[0].from_node != node:
            reasons.append(SURFACE_NOT_DIRECT)
        for name, reason in (("Volume", VOLUME), ("Displacement", DISPLACEMENT)):
            sock = out.inputs.get(name)
            if sock is not None and sock.is_linked:
                reasons.append(reason)
    if any(n.bl_idname in axf_idnames and n != node for n in nt.nodes):
        reasons.append(MORE_AXF_NODES)
    return reasons


def not_carried(mat, node, controls, axf_idnames) -> dict:
    """{"linked": [control names], "other": [reasons]}: everything the bake leaves out."""
    return {"linked": linked_controls(node, controls), "other": other_shading(mat, node, axf_idnames)}


def summary(nc: dict | None) -> str:
    """One line for a report or the panel, translated; "" when nothing was left out."""
    from mixar.modules.common.i18n import iface_, rpt_

    if not nc or not (nc.get("linked") or nc.get("other")):
        return ""
    parts = []
    if nc.get("linked"):
        parts.append(rpt_("linked {inputs} baked at default").format(
            inputs=", ".join(iface_(n) for n in nc["linked"])))
    parts.extend(rpt_(r) for r in nc.get("other", ()))
    return rpt_("Not carried: {items}").format(items="; ".join(parts))
