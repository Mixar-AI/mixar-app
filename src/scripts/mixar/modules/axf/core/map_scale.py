# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Map Scale: an artist's size multiplier on an AxF material's maps (car paint flakes and
clear coat normal map, SVBRDF textures), 1.0 = the scan's measured size.

The size lives in the "tile" Vector Math nodes in front of the AxF node: they turn
metres into map tile units with the factor 1000 / tile size in mm. Map placement only
rewires their first input, so a scale written to their second input survives switching
between box projection and UV maps. Each tile node records the scan's tile size
(`axf_tile_mm`); nodes from older imports derive it from their factor once, so a hand
edit made before Map Scale existed becomes the base."""

from mixar.modules.axf import constants as C

PROP_SCALE = "axf_map_scale"         # material: the multiplier (registered RNA property)
PROP_TILE_MM = "axf_tile_mm"         # tile node: the scan's tile (width, height) in mm
KIND_FLAKES, KIND_COAT, KIND_TEXTURE = "flakes", "coat", "texture"
_INPUTS = {"Flake UV": KIND_FLAKES, "Coat UV": KIND_COAT, "UV": KIND_TEXTURE}
MIN_SCALE = 0.01


def tile_nodes(mat) -> list:
    """(kind, tile node) for every map of the material's AxF nodes."""
    out = []
    nt = getattr(mat, "node_tree", None)
    if nt is None:
        return out
    for node in nt.nodes:
        if node.bl_idname not in (C.NODE_IDNAME, C.SVBRDF_NODE_IDNAME):
            continue
        for name, kind in _INPUTS.items():
            sock = node.inputs.get(name)
            if sock is None or not sock.is_linked:
                continue
            tile = sock.links[0].from_node
            if tile.bl_idname == "ShaderNodeVectorMath" and tile.operation == 'MULTIPLY':
                out.append((kind, tile))
    return out


def scan_tile_mm(tile) -> tuple:
    """The scan's tile size in mm, recorded on the node (derived once for old imports)."""
    mm = tile.get(PROP_TILE_MM)
    if mm is None:
        f = tile.inputs[1].default_value
        mm = (1000.0 / f[0] if f[0] else 25.6, 1000.0 / f[1] if f[1] else 25.6)
        tile[PROP_TILE_MM] = mm
    return float(mm[0]), float(mm[1])


def record_tile(tile, size_mm) -> None:
    """At import: remember the scan's tile size on the node that scales to it."""
    tile[PROP_TILE_MM] = (float(size_mm[0]), float(size_mm[1]))


def get_scale(mat) -> float:
    # A registered property (Blender 5 keeps those apart from custom properties: no .get()).
    return max(float(getattr(mat, PROP_SCALE, 1.0) or 1.0), MIN_SCALE)


def apply(mat, scale: float | None = None) -> int:
    """Write the material's Map Scale into its tile nodes. Returns how many were set."""
    s = get_scale(mat) if scale is None else max(float(scale), MIN_SCALE)
    nodes = tile_nodes(mat)
    for _kind, tile in nodes:
        w, h = scan_tile_mm(tile)
        tile.inputs[1].default_value = (1000.0 / (w * s), 1000.0 / (h * s), 0.0)
    return len(nodes)


def sizes(mat) -> list:
    """[(kind, scan (w, h) mm, now (w, h) mm)] for the panel, one row per kind."""
    s, seen, out = get_scale(mat), set(), []
    for kind, tile in tile_nodes(mat):
        if kind in seen:
            continue
        seen.add(kind)
        w, h = scan_tile_mm(tile)
        out.append((kind, (w, h), (w * s, h * s)))
    return out


def bake_tile_m(mat, scan_tile_m: float) -> float:
    """The baked standard material's flake tile in metres, at the material's Map Scale."""
    return scan_tile_m * get_scale(mat)
