# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""The "AxF Box Projection" node group: flake and coat coordinates for a mesh without UVs.

Object-space position projected on the dominant normal axis (metres), and the
world-space direction of increasing u (the tangent the coat normal map needs).

One projection per point (no blending), so flake statistics stay exactly the measured
ones. u is mirrored where needed so (tangent, normal x tangent, normal) is right handed
on every face, which keeps the clear coat normal map a true surface. The position is
multiplied by the object's own scale and the scene's Unit Scale (from "AxF Object Scale",
read while rendering), so maps keep their real size on a scaled object, also when it is
rescaled later, and on models in millimetres or centimetres (Unit Scale 0.001 / 0.01).

z-dominant: (u, v) = (s Px, Py); x-dominant: (s Py, Pz); y-dominant: (s Px, Pz),
with s = sign(nz), sign(nx), -sign(ny).

The maths lives in one shared node group so a material shows a single node instead of
about thirty. The group is rebuilt only when its version tag is missing or older, so a
library or file that already holds it keeps using the same data-block.
"""

from __future__ import annotations

import bpy

GROUP_NAME = "AxF Box Projection"
GROUP_VERSION = 2          # 2: object scale applied (1 assumed scale 1)
_VERSION_KEY = "axf_box_projection_version"
OUT_UV = "UV"
OUT_TANGENT = "Tangent"
SCALE_GROUP_NAME = "AxF Object Scale"
SCALE_VERSION = 2          # 2: times the scene's Unit Scale (1 assumed metres)
OUT_SCALE = "Scale"
OUT_MEAN = "Mean"
UNIT_NODE = "Unit Scale"


def scene_unit_scale(scene=None) -> float:
    """Metres per Blender unit: the scene's Unit Scale (0.001 for a model in millimetres)."""
    scene = scene or bpy.context.scene
    s = float(scene.unit_settings.scale_length) if scene is not None else 1.0
    return s if s > 0.0 else 1.0


def _drive_unit_scale(ng, node, scene) -> None:
    """Drive node's value by scene.unit_settings.scale_length (a single-variable driver,
    evaluated without Python, so it also works with auto-run scripts off)."""
    sock = node.outputs[0]
    sock.default_value = scene_unit_scale(scene)
    if scene is None:
        return
    fc = sock.driver_add("default_value")
    d = fc.driver
    d.type = 'SCRIPTED'
    for v in list(d.variables):
        d.variables.remove(v)
    var = d.variables.new()
    var.name = "u"
    var.type = 'SINGLE_PROP'
    var.targets[0].id_type = 'SCENE'
    var.targets[0].id = scene
    var.targets[0].data_path = "unit_settings.scale_length"
    d.expression = "u"


def _build_scale(ng) -> None:
    """Outputs metres per object unit along the object's X, Y and Z axes (lengths of its
    object -> world axes, times the scene's Unit Scale) and their mean, evaluated per
    object while rendering (Vector Transform, Cycles and EEVEE)."""
    nodes, links = ng.nodes, ng.links
    if ng.animation_data is not None:
        for fc in list(ng.animation_data.drivers):
            ng.animation_data.drivers.remove(fc)
    nodes.clear()
    for item in list(ng.interface.items_tree):
        ng.interface.remove(item)
    ng.interface.new_socket(OUT_SCALE, in_out='OUTPUT', socket_type='NodeSocketVector',
                            description="The object's scale along its X, Y and Z axes")
    ng.interface.new_socket(OUT_MEAN, in_out='OUTPUT', socket_type='NodeSocketFloat',
                            description="The mean of the three axis scales")
    lengths = []
    for i, axis in enumerate(((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))):
        vt = nodes.new("ShaderNodeVectorTransform"); vt.location = (-400, 150 - i * 150)
        vt.vector_type = 'VECTOR'; vt.convert_from = 'OBJECT'; vt.convert_to = 'WORLD'
        vt.inputs["Vector"].default_value = axis
        ln = nodes.new("ShaderNodeVectorMath"); ln.operation = 'LENGTH'; ln.location = (-200, 150 - i * 150)
        links.new(vt.outputs[0], ln.inputs[0])
        lengths.append(ln.outputs["Value"])
    unit = nodes.new("ShaderNodeValue"); unit.name = unit.label = UNIT_NODE; unit.location = (-400, -350)
    _drive_unit_scale(ng, unit, bpy.context.scene)
    metres = []
    for i, ln in enumerate(lengths):
        mm = nodes.new("ShaderNodeMath"); mm.operation = 'MULTIPLY'; mm.location = (-50, 150 - i * 150)
        links.new(ln, mm.inputs[0]); links.new(unit.outputs[0], mm.inputs[1])
        metres.append(mm.outputs[0])
    comb = nodes.new("ShaderNodeCombineXYZ"); comb.location = (100, 150)
    for i, out in enumerate(metres):
        links.new(out, comb.inputs[i])
    a = nodes.new("ShaderNodeMath"); a.operation = 'ADD'; a.location = (100, -100)
    links.new(metres[0], a.inputs[0]); links.new(metres[1], a.inputs[1])
    b = nodes.new("ShaderNodeMath"); b.operation = 'ADD'; b.location = (250, -100)
    links.new(a.outputs[0], b.inputs[0]); links.new(metres[2], b.inputs[1])
    mean = nodes.new("ShaderNodeMath"); mean.operation = 'DIVIDE'; mean.location = (400, -100)
    links.new(b.outputs[0], mean.inputs[0]); mean.inputs[1].default_value = 3.0
    out = nodes.new("NodeGroupOutput"); out.location = (600, 50)
    links.new(comb.outputs[0], out.inputs[OUT_SCALE])
    links.new(mean.outputs[0], out.inputs[OUT_MEAN])
    ng[_VERSION_KEY] = SCALE_VERSION


def _shared_group(name: str, version: int, build):
    """A shared shader node group at `version`: reused when current, rebuilt in place when
    an older version exists (every material using it is upgraded), created otherwise."""
    stale = None
    for ng in bpy.data.node_groups:
        if ng.bl_idname != "ShaderNodeTree" or ng.library or ng.name.split(".")[0] != name:
            continue
        if ng.get(_VERSION_KEY) == version:
            return ng
        stale = stale or ng
    ng = stale or bpy.data.node_groups.new(name, "ShaderNodeTree")
    build(ng)
    return ng


def object_scale_group():
    return _shared_group(SCALE_GROUP_NAME, SCALE_VERSION, _build_scale)


def _build(ng) -> None:
    nodes, links = ng.nodes, ng.links
    nodes.clear()
    for item in list(ng.interface.items_tree):
        ng.interface.remove(item)
    ng.interface.new_socket(OUT_UV, in_out='OUTPUT', socket_type='NodeSocketVector',
                            description="Object position on the dominant face, in metres")
    ng.interface.new_socket(OUT_TANGENT, in_out='OUTPUT', socket_type='NodeSocketVector',
                            description="World-space direction of increasing U")

    tc = nodes.new("ShaderNodeTexCoord"); tc.location = (-1100, 0)
    osc = nodes.new("ShaderNodeGroup"); osc.node_tree = object_scale_group(); osc.location = (-1100, 250)
    scaled = nodes.new("ShaderNodeVectorMath"); scaled.operation = 'MULTIPLY'; scaled.location = (-900, 120)
    links.new(tc.outputs["Object"], scaled.inputs[0]); links.new(osc.outputs[OUT_SCALE], scaled.inputs[1])
    sp = nodes.new("ShaderNodeSeparateXYZ"); sp.location = (-700, 120)
    sn = nodes.new("ShaderNodeSeparateXYZ"); sn.location = (-700, -120)
    links.new(scaled.outputs[0], sp.inputs[0])
    links.new(tc.outputs["Normal"], sn.inputs[0])

    def math(op, a, b=None, loc=(0, 0)):
        n = nodes.new("ShaderNodeMath"); n.operation = op; n.location = loc
        for i, v in enumerate((a, b)):
            if v is None:
                continue
            if isinstance(v, (int, float)):
                n.inputs[i].default_value = v
            else:
                links.new(v, n.inputs[i])
        return n.outputs[0]

    ax = math('ABSOLUTE', sn.outputs[0], loc=(-500, -60))
    ay = math('ABSOLUTE', sn.outputs[1], loc=(-500, -120))
    az = math('ABSOLUTE', sn.outputs[2], loc=(-500, -180))
    z_ge_x = math('GREATER_THAN', az, ax, loc=(-330, -60))
    z_ge_y = math('GREATER_THAN', az, ay, loc=(-330, -120))
    z_dom = math('MULTIPLY', z_ge_x, z_ge_y, loc=(-180, -90))
    x_ge_y = math('GREATER_THAN', ax, ay, loc=(-330, -180))
    not_z = math('SUBTRACT', 1.0, z_dom, loc=(-180, -150))
    x_dom = math('MULTIPLY', not_z, x_ge_y, loc=(-60, -150))
    y_dom = math('SUBTRACT', not_z, x_dom, loc=(-60, -210))
    # s = sign of the dominant component (negated for y) -> right-handed frames.
    sx = math('SIGN', sn.outputs[0], loc=(-330, -260))
    sy = math('SIGN', sn.outputs[1], loc=(-330, -300))
    sz = math('SIGN', sn.outputs[2], loc=(-330, -340))
    s = math('ADD', math('MULTIPLY', z_dom, sz, loc=(-180, -260)),
             math('SUBTRACT', math('MULTIPLY', x_dom, sx, loc=(-180, -300)),
                  math('MULTIPLY', y_dom, sy, loc=(-180, -340)), loc=(-60, -320)),
             loc=(60, -290))
    # u = s * (Py if x-dominant else Px); v = Py if z-dominant else Pz
    one_minus_x = math('SUBTRACT', 1.0, x_dom, loc=(60, 60))
    u_base = math('ADD', math('MULTIPLY', one_minus_x, sp.outputs[0], loc=(180, 60)),
                  math('MULTIPLY', x_dom, sp.outputs[1], loc=(180, 0)), loc=(300, 30))
    u = math('MULTIPLY', s, u_base, loc=(420, 30))
    v = math('ADD', math('MULTIPLY', z_dom, sp.outputs[1], loc=(180, -60)),
             math('MULTIPLY', not_z, sp.outputs[2], loc=(180, -120)), loc=(300, -90))
    comb = nodes.new("ShaderNodeCombineXYZ"); comb.location = (540, 0)
    links.new(u, comb.inputs[0]); links.new(v, comb.inputs[1])

    # Tangent (object space) = s * (Y if x-dominant else X), then to world space.
    tan = nodes.new("ShaderNodeCombineXYZ"); tan.location = (540, -260)
    links.new(math('MULTIPLY', s, one_minus_x, loc=(420, -230)), tan.inputs[0])
    links.new(math('MULTIPLY', s, x_dom, loc=(420, -290)), tan.inputs[1])
    vt = nodes.new("ShaderNodeVectorTransform"); vt.location = (700, -260)
    vt.vector_type = 'VECTOR'; vt.convert_from = 'OBJECT'; vt.convert_to = 'WORLD'
    links.new(tan.outputs[0], vt.inputs["Vector"])   # inputs[0] is a hidden LightIndex socket in 5.3

    out = nodes.new("NodeGroupOutput"); out.location = (900, -100)
    links.new(comb.outputs[0], out.inputs[OUT_UV])
    links.new(vt.outputs[0], out.inputs[OUT_TANGENT])
    ng[_VERSION_KEY] = GROUP_VERSION


def box_projection_group():
    """The shared node group, created or brought up to date on first use (an older
    version is rebuilt in place, so materials made before it get the fix too). The scale
    group it nests is brought up to date as well (Unit Scale, version 2)."""
    object_scale_group()
    return _shared_group(GROUP_NAME, GROUP_VERSION, _build)


def add_box_projection(nt, x: float, y: float, *, tangent: bool = True):
    """Add one "AxF Box Projection" group node to nt. Returns (uv_metres, tangent or None)."""
    node = nt.nodes.new("ShaderNodeGroup")
    node.node_tree = box_projection_group()
    node.label = GROUP_NAME
    node.location = (x - 200, y)
    node.width = 180
    return node.outputs[OUT_UV], (node.outputs[OUT_TANGENT] if tangent else None)
