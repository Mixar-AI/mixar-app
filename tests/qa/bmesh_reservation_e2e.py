# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Replay against a fresh event-simulation QA app with --port PORT. No paid calls."""

import argparse
import json
from pathlib import Path
import sys

PROBE = """
import bmesh
import bpy
import os

assert os.environ.get('MIXAR_QA') == '1'
assert bpy.app.debug_value == 0
assert bpy.context.mode == 'OBJECT'
for ob in bpy.context.scene.objects:
    ob.select_set(False)
    ob.hide_set(True)

# Two disconnected grids, larger than all four default pool capacities.
n = 64
verts, faces = [], []
for offset in (-1.1, 0.1):
    for y in range(n+1):
        for x in range(n+1):
            i = len(verts)
            verts.append((offset+x/n, y/n-0.5, 0))
            if x < n and y < n:
                faces.append((i, i+1, i+n+2, i+n+1))
mesh = bpy.data.meshes.new('QA_Reserve')
mesh.from_pydata(verts, [], faces)
obj = bpy.data.objects.new('QA_Reserve', mesh)
bpy.context.scene.collection.objects.link(obj)
obj.select_set(True)
bpy.context.view_layer.objects.active = obj
bpy.context.view_layer.update()
count = len(bpy.data.objects)
bm = bmesh.new()
try:
    marker = bm.verts.new((0, 0, 1))
    for fault in (12227, 2227, 2227):
        bpy.app.debug_value = fault
        try:
            bm.from_mesh(mesh)
        except MemoryError:
            pass
        else:
            raise AssertionError('Expected an allocation failure')
        assert (len(bm.verts), len(bm.edges), len(bm.faces)) == (1, 0, 0)
        assert marker.is_valid and marker.co.z == 1
    try:
        bpy.ops.mesh.separate(type='LOOSE')
    except RuntimeError as error:
        assert 'Not enough memory' in str(error), error
    else:
        raise AssertionError('Separate did not report allocation failure')
    assert len(bpy.data.objects) == count and len(mesh.polygons) == len(faces)
    bpy.app.debug_value = 0
    bm.from_mesh(mesh)
    assert len(bm.faces) == len(faces) and len(bm.verts) == len(verts)+1
    assert sum(len(f.loops) for f in bm.faces) == 4*len(faces)
finally:
    bpy.app.debug_value = 0
    bm.free()
assert bpy.ops.mesh.separate(type='LOOSE') == {'FINISHED'}
assert len(bpy.data.objects) == count+1
parts = [o for o in bpy.context.scene.objects if o.name.startswith('QA_Reserve')]
assert sorted(len(o.data.polygons) for o in parts) == [n*n, n*n]
window = drv.main_window()
area = next(a for a in window.screen.areas if a.type == 'VIEW_3D')
region = next(r for r in area.regions if r.type == 'WINDOW')
with bpy.context.temp_override(window=window, area=area, region=region):
    for part in parts:
        part.select_set(True)
    bpy.ops.view3d.view_axis(type='TOP')
    bpy.ops.view3d.view_selected()
result = dict(face_failures=1, loop_failures=2, separate_refused=True, retry_faces=len(faces),
              separated_faces=[len(o.data.polygons) for o in parts])
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=4777)
    parser.add_argument("--harness", default=Path(__file__).resolve().parents[3] / "mixar-qa-harness")
    args = parser.parse_args()
    sys.path.insert(0, str(Path(args.harness) / "scenarios"))
    from lib import QA
    qa = QA(port=args.port)
    verdict = qa.cmd("eval", code=PROBE, _sock_timeout=60)
    out = Path(qa.eval("import os; result=os.environ['MIXAR_QA_OUT']"))
    assert qa.eval("result=bpy.app.debug_value == 0 and bpy.context.mode == 'OBJECT'")
    verdict["responsive"] = True
    qa.cmd("snap", path=str(out / "viewport.png"), area="VIEW_3D")
    (out / "verdict.json").write_text(json.dumps(verdict, indent=2) + "\n")
    print(verdict)


if __name__ == "__main__":
    main()
