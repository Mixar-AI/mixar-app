# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""The "AxF Real Size" UV map: an object's own UV islands, each rescaled so one UV unit is
one metre on the surface, so an AxF map of known physical size (a 12 x 9 mm SVBRDF tile, a
25.6 mm flake patch) lands at its real size on every island of every object.

One measured scale per material (the earlier approach) cannot fit CAD exports, where each
part's island is stretched to the 0-1 square at its own density, nor several objects that
share the material. Per island, metres per unit U and per unit V are measured over the
island's own triangles (flake_mapping.uv_scale: area-preserving, aspect corrected, slivers
dropped), in world space times the scene's Unit Scale, and the island's UVs are multiplied
by them. Objects without UVs, or whose unwrap is too stretched to carry a map, get a box
projection of their world position in metres instead (the importer's own projection).

Each object records its world scale x Unit Scale at writing time (PROP_REF); the shader
divides the "AxF Object Scale" mean by it while rendering, so rescaling an object later
keeps the maps at their real size (exact for uniform rescaling).

The island and scale maths is pure numpy (tested without Blender); write_real_size_uv
reads and writes the mesh.
"""

from __future__ import annotations

import numpy as np

from . import flake_mapping as fm

UV_NAME = "AxF Real Size"
PROP_REF = "axf_real_size_ref"      # object: metres per object unit (mean) when written
SOURCE_UV = "uv"
SOURCE_BOX = "box"


def uv_islands(face_start, face_total, loop_vert, loop_uv, decimals: int = 6) -> np.ndarray:
    """Island index per face: faces sharing an edge whose two UV corners coincide on both
    sides belong to one island (a UV seam separates them)."""
    face_start = np.asarray(face_start, np.int64)
    face_total = np.asarray(face_total, np.int64)
    nf = len(face_start)
    if nf == 0:
        return np.zeros(0, np.int64)
    loop_vert = np.asarray(loop_vert, np.int64)
    uv = np.round(np.asarray(loop_uv, np.float64), decimals)
    # One entry per face corner, faces in index order: the edge from each corner to the next.
    faces = np.repeat(np.arange(nf), face_total)
    loops = np.concatenate([np.arange(s, s + t) for s, t in zip(face_start, face_total)])
    nxt = np.concatenate([np.roll(np.arange(s, s + t), -1) for s, t in zip(face_start, face_total)])
    a, b = loop_vert[loops], loop_vert[nxt]
    ua, ub = uv[loops], uv[nxt]
    swap = a > b
    v0, v1 = np.where(swap, b, a), np.where(swap, a, b)
    u0 = np.where(swap[:, None], ub, ua)
    u1 = np.where(swap[:, None], ua, ub)
    keys = np.concatenate([v0[:, None], v1[:, None], u0, u1], axis=1)
    order = np.lexsort(keys.T[::-1])
    ks, fs = keys[order], faces[order]
    same = np.all(ks[1:] == ks[:-1], axis=1)

    parent = np.arange(nf)

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for i in np.flatnonzero(same):
        ra, rb = find(fs[i]), find(fs[i + 1])
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)
    roots = np.array([find(i) for i in range(nf)])
    _, island = np.unique(roots, return_inverse=True)
    return island.astype(np.int64)


def island_scales(tri_world, tri_uv, tri_island, n_islands: int) -> np.ndarray:
    """(n_islands, 2) metres per unit U and V per island; islands without UV area take the
    area-weighted median of the others (1 m per unit if none has area)."""
    tri_world = np.asarray(tri_world, np.float64)
    tri_uv = np.asarray(tri_uv, np.float64)
    tri_island = np.asarray(tri_island, np.int64)
    out = np.zeros((n_islands, 2))
    areas = np.zeros(n_islands)
    for k in range(n_islands):
        sel = tri_island == k
        if not sel.any():
            continue
        su, sv = fm.uv_scale(tri_world[sel], tri_uv[sel])
        out[k] = (su, sv)
        w = tri_world[sel]
        areas[k] = 0.5 * np.linalg.norm(np.cross(w[:, 1] - w[:, 0], w[:, 2] - w[:, 0]), axis=1).sum()
    good = (out > 0).all(axis=1)
    if good.any():
        order = np.argsort(out[good, 0] * out[good, 1])
        cum = np.cumsum(areas[good][order])
        med = out[good][order][np.searchsorted(cum, 0.5 * cum[-1])] if cum[-1] > 0 else out[good][order][0]
    else:
        med = np.array([1.0, 1.0])
    out[~good] = med
    return out


def real_size_uvs(loop_uv, face_of_loop, face_island, scales) -> np.ndarray:
    """The loop UVs multiplied by their island's metres per unit U and V."""
    uv = np.asarray(loop_uv, np.float64)
    s = np.asarray(scales, np.float64)[np.asarray(face_island)[np.asarray(face_of_loop)]]
    return uv * s


def box_uvs_metres(world, face_normal_world, loop_vert, face_of_loop) -> np.ndarray:
    """Per loop: world position (metres) on the face's dominant axis, right-handed as the
    importer's box projection: z: (s x, y); x: (s y, z); y: (-s x, z)."""
    p = np.asarray(world, np.float64)[np.asarray(loop_vert)]
    n = np.asarray(face_normal_world, np.float64)[np.asarray(face_of_loop)]
    ax = np.argmax(np.abs(n), axis=1)
    s = np.sign(n[np.arange(len(n)), ax])
    s[s == 0] = 1.0
    u = np.where(ax == 2, s * p[:, 0], np.where(ax == 0, s * p[:, 1], -s * p[:, 0]))
    v = np.where(ax == 2, p[:, 1], p[:, 2])
    return np.stack([u, v], axis=1)


def _mesh_arrays(obj, unit: float):
    """World corners (metres) and topology of obj's mesh data (modifiers not applied: the
    UV map lives on the mesh)."""
    mesh = obj.data
    nv, nl, nf = len(mesh.vertices), len(mesh.loops), len(mesh.polygons)
    co = np.empty(nv * 3, np.float64); mesh.vertices.foreach_get("co", co)
    mw = np.array(obj.matrix_world, np.float64)
    world = (co.reshape(nv, 3) @ mw[:3, :3].T + mw[:3, 3]) * unit
    start = np.empty(nf, np.int64); mesh.polygons.foreach_get("loop_start", start)
    total = np.empty(nf, np.int64); mesh.polygons.foreach_get("loop_total", total)
    vidx = np.empty(nl, np.int64); mesh.loops.foreach_get("vertex_index", vidx)
    fn = np.empty(nf * 3, np.float64); mesh.polygons.foreach_get("normal", fn)
    fn = fn.reshape(nf, 3) @ np.linalg.inv(mw[:3, :3])
    face_of_loop = np.empty(nl, np.int64)
    for f, (s, t) in enumerate(zip(start, total)):
        face_of_loop[s:s + t] = f
    mesh.calc_loop_triangles()
    nt = len(mesh.loop_triangles)
    tri_loops = np.empty(nt * 3, np.int64); mesh.loop_triangles.foreach_get("loops", tri_loops)
    tri_face = np.empty(nt, np.int64); mesh.loop_triangles.foreach_get("polygon_index", tri_face)
    return {"world": world, "start": start, "total": total, "vidx": vidx, "fn": fn,
            "face_of_loop": face_of_loop, "tri_loops": tri_loops.reshape(nt, 3), "tri_face": tri_face}


def meshes_using(mat, candidates) -> list:
    """The mesh objects among candidates that have mat in a material slot."""
    return [o for o in candidates if o.type == 'MESH' and any(s.material == mat for s in o.material_slots)]


def apply(mat, objects, source_uv: str = "") -> list:
    """Place mat's AxF maps along "AxF Real Size": write that UV map on every mesh object
    in objects (from source_uv, else each one's active render UV map, else a box projection),
    then rewire mat once. Returns [(object name, write_real_size_uv result)]."""
    from .box_projection import object_scale_group, scene_unit_scale

    object_scale_group()                    # brings an older scale group up to date
    unit = scene_unit_scale()
    results = []
    for obj in objects:
        if obj.type != 'MESH':
            continue
        results.append((obj.name, write_real_size_uv(obj, source_uv, unit=unit,
                                                      object_scale=fm.mean_scale(obj))))
    if results:
        fm.set_mapping(mat, fm.MAPPING_UV, uv_name=UV_NAME)
    return results


def write_real_size_uv(obj, source_uv: str = "", *, unit: float = 1.0, object_scale: float = 1.0) -> dict:
    """Write obj's "AxF Real Size" UV map (UV units = metres) from source_uv (default: the
    active render UV map), or from a box projection when there is none or it is too
    stretched. Records object_scale (metres per object unit) on the object. Returns
    {"source": SOURCE_UV | SOURCE_BOX, "reason", "islands", "mm_per_unit": (median u, v)}."""
    mesh = obj.data
    if obj.type != 'MESH' or not mesh.polygons:
        return {"source": "", "reason": fm.REASON_NO_MESH, "islands": 0, "mm_per_unit": (0.0, 0.0)}
    a = _mesh_arrays(obj, unit)
    src = mesh.uv_layers.get(source_uv) if source_uv else \
        next((u for u in mesh.uv_layers if u.active_render and u.name != UV_NAME), None)
    if src is None:
        src = next((u for u in mesh.uv_layers if u.name != UV_NAME), None)
    reason, out_uv, islands, med = fm.REASON_NO_UV, None, 0, (0.0, 0.0)
    if src is not None:
        luv = np.empty(len(mesh.loops) * 2, np.float64); src.data.foreach_get("uv", luv)
        luv = luv.reshape(-1, 2)
        tri_world = a["world"][a["vidx"][a["tri_loops"]]]
        tri_uv = luv[a["tri_loops"]]
        q = fm.uv_quality(tri_world, tri_uv)
        if q["stretch"] > fm.CLEAN_STRETCH:
            reason = fm.REASON_STRETCHED
        else:
            island = uv_islands(a["start"], a["total"], a["vidx"], luv)
            n = int(island.max()) + 1 if island.size else 0
            scales = island_scales(tri_world, tri_uv, island[a["tri_face"]], n)
            out_uv = real_size_uvs(luv, a["face_of_loop"], island, scales)
            islands, reason = n, ""
            med = tuple(float(x) * 1000.0 for x in np.median(scales, axis=0))
    if out_uv is None:
        out_uv = box_uvs_metres(a["world"], a["fn"], a["vidx"], a["face_of_loop"])
    layer = mesh.uv_layers.get(UV_NAME) or mesh.uv_layers.new(name=UV_NAME, do_init=False)
    layer.data.foreach_set("uv", out_uv.astype(np.float32).ravel())
    mesh.update()
    obj[PROP_REF] = float(object_scale)
    return {"source": SOURCE_BOX if reason else SOURCE_UV, "reason": reason, "islands": islands,
            "mm_per_unit": med, "uv": src.name if src is not None else ""}
