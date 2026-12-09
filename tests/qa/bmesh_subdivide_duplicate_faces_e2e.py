# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""`bmesh.ops.subdivide_edges(use_grid_fill=True)` on a mesh with duplicate faces.

Replays the prod native crash ``_bmo_elem_flag_enable`` <- ``tri_3edge_subdivide``
<- ``bmo_subdivide_edges_exec`` (mixar-backend#2188; Windows, 4.5.5, inside an
agent script). It runs headless in any built Mixar and uses no backend or
credits:

    Mixar --background --factory-startup --python tests/qa/bmesh_subdivide_duplicate_faces_e2e.py -- [CASE]

CASE ``minimal`` is the smallest mesh that crashes: two triangles on the same
three vertices and a third triangle sharing one of their edges, every edge
subdivided once with grid fill. The fill of the duplicate cut the first
triangle instead of itself; that triangle's own fill then ran on a face with
too few corners. With the ``bmo_subdivide.cc`` overlay (``MIXAR-2188``) a fill
cuts only its own face, so each of the three triangles becomes four: 9
vertices, 19 edges (the duplicates do not share their three inner edges) and
12 triangles.

CASE ``agent`` is the agent's own script from the crash report's session:
eight convex-hull rocks (``random.seed(7)``), each bisected and re-hulled a few
times, triangulated (which is what leaves the duplicate faces), then subdivided
until it has 1,000 faces. The unfixed build dies on the fifth rock.

Default: both. An unfixed build crashes (SIGSEGV, exit 139 on macOS and Linux).
Prints ``SUBDIVIDE_E2E PASS`` and exits 0 only if every check holds.
"""
import random
import sys

import bmesh
import bpy
from mathutils import Vector

ARGS = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
CASES = [a for a in ARGS if a in {"minimal", "agent"}] or ["minimal", "agent"]


def _sound(bm):
    """Every face has three or more distinct vertices and every edge two."""
    return (all(len(f.verts) >= 3 and len(set(f.verts)) == len(f.verts) for f in bm.faces)
            and all(e.verts[0] != e.verts[1] for e in bm.edges))


def minimal():
    me = bpy.data.meshes.new("QA2188_Minimal")
    me.from_pydata([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], [], [(3, 0, 1), (0, 2, 1), (3, 0, 1)])
    bm = bmesh.new()
    bm.from_mesh(me)
    print("SUBDIVIDE_E2E minimal before", len(bm.verts), len(bm.edges), len(bm.faces), flush=True)
    bmesh.ops.subdivide_edges(bm, edges=bm.edges[:], cuts=1, use_grid_fill=True)
    got = (len(bm.verts), len(bm.edges), sorted(len(f.verts) for f in bm.faces))
    sound = _sound(bm)
    bm.to_mesh(me)
    bm.free()
    print("SUBDIVIDE_E2E minimal after", got, "sound", sound, flush=True)
    return got == (9, 19, [3] * 12) and sound


def _make_rock(name, dims, chip=0.6):
    # The session's first script, minus the material and the placement.
    rnd = random.random
    sx, sy, sz = dims
    pts = []
    for cx in (-1, 1):
        for cy in (-1, 1):
            for cz in (-1, 1):
                c = Vector((cx * sx / 2 * (0.85 + 0.15 * rnd()), cy * sy / 2 * (0.85 + 0.15 * rnd()),
                            cz * sz / 2 * (0.85 + 0.15 * rnd())))
                if rnd() < chip:
                    a = 0.15 + 0.3 * rnd()
                    b = 0.15 + 0.3 * rnd()
                    d = 0.15 + 0.3 * rnd()
                    pts.append(c - Vector((cx * sx * a, 0, 0)))
                    pts.append(c - Vector((0, cy * sy * b, 0)))
                    pts.append(c - Vector((0, 0, cz * sz * d)))
                    if rnd() < 0.5:
                        pts.append(c * 0.8)
                else:
                    pts.append(c)
    for _ in range(6):
        ax = random.randrange(3)
        s = random.choice((-1, 1))
        v = Vector(((rnd() - .5) * sx * 0.8, (rnd() - .5) * sy * 0.8, (rnd() - .5) * sz * 0.8))
        v[ax] = s * dims[ax] / 2 * (0.9 + 0.12 * rnd())
        pts.append(v)
    bm = bmesh.new()
    vs = [bm.verts.new(p) for p in pts]
    r = bmesh.ops.convex_hull(bm, input=vs)
    bmesh.ops.delete(bm, geom=list(set(r["geom_interior"]) | set(r["geom_unused"])), context='VERTS')
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    return me


def agent():
    random.seed(7)
    shapes = [(1, 0.8, 0.6), (1, 0.65, 0.5), (1, 0.9, 0.7), (1, 0.55, 0.45), (1, 0.75, 0.8),
              (1, 0.85, 0.55), (1, 0.6, 0.65)]
    meshes = [_make_rock("QA2188_RockMesh_%d" % i, d) for i, d in enumerate(shapes)]
    meshes.append(_make_rock("QA2188_SlabMesh", (0.45, 1.0, 0.78), chip=0.5))
    ok = True
    for idx, me in enumerate(meshes):
        # The crashing tool call's two steps, as one loop.
        random.seed(100 + idx)
        bm = bmesh.new()
        bm.from_mesh(me)
        co = [v.co.copy() for v in bm.verts]
        c = sum(co, Vector()) / len(co)
        for v in bm.verts:
            v.co -= c
        ext = max((max(v.co[i] for v in bm.verts) - min(v.co[i] for v in bm.verts)) for i in range(3))
        nk = random.randint(7, 12) if idx < 7 else 6
        for _ in range(nk):
            n = Vector((random.gauss(0, 1), random.gauss(0, 1), random.gauss(0, 0.7))).normalized()
            proj = max(v.co.dot(n) for v in bm.verts)
            off = proj * random.uniform(0.6, 0.88) if idx < 7 else proj * random.uniform(0.8, 0.92)
            bmesh.ops.bisect_plane(bm, geom=bm.verts[:] + bm.edges[:] + bm.faces[:], plane_co=n * off,
                                   plane_no=n, clear_outer=True)
            r = bmesh.ops.convex_hull(bm, input=bm.verts[:])
            dl = list(set(r['geom_interior']) | set(r['geom_unused']))
            if dl:
                bmesh.ops.delete(bm, geom=dl, context='VERTS')
            bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=ext * 0.01)
        bmesh.ops.triangulate(bm, faces=bm.faces[:])
        seen = set()
        duplicates = 0
        for f in bm.faces:
            key = frozenset(f.verts)
            duplicates += key in seen
            seen.add(key)
        passes = 0
        while len(bm.faces) < 1000:
            bmesh.ops.subdivide_edges(bm, edges=bm.edges[:], cuts=1, use_grid_fill=True)
            passes += 1
        sound = _sound(bm)
        faces = len(bm.faces)
        bm.free()
        print("SUBDIVIDE_E2E agent", me.name, "duplicate_faces", duplicates, "passes", passes,
              "faces", faces, "sound", sound, flush=True)
        ok = ok and sound and faces >= 1000 and 1 <= passes <= 4
    return ok


def main():
    results = {case: {"minimal": minimal, "agent": agent}[case]() for case in CASES}
    print("SUBDIVIDE_E2E", results, flush=True)
    print("SUBDIVIDE_E2E", "PASS" if all(results.values()) else "FAIL", flush=True)
    return 0 if all(results.values()) else 1


sys.exit(main())
