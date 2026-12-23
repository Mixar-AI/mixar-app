# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
"""Fresh QA profile. Follow with stock_snapshot_check.py in stock Blender 5.3."""
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(os.environ["QA_HARNESS"]) / "scenarios"))
from lib import run_scenario


CAPTURE = """
import bpy, os
assert os.environ.get('MIXAR_QA') == '1' and not bpy.data.filepath
wm = bpy.context.window_manager
before = [(w.as_pointer(), w.screen.as_pointer()) for w in wm.windows]
bubbles = sorted(s.name for s in bpy.data.screens if any(a.type == 'AGENT_BUBBLE' for a in s.areas))
assert bubbles
scene = drv.main_window().scene
with bpy.context.temp_override(window=drv.main_window()):
    mesh = bpy.data.meshes.new('QA_Geometry')
    mesh.from_pydata([(1,0,0),(0,1,0),(0,0,1)], [], [(0,1,2)])
    mesh.materials.append(bpy.data.materials.new('QA_Mat'))
    a = bpy.data.objects.new('QA_A', mesh)
    b = bpy.data.objects.new('QA_B', mesh)
    for obj in (a, b):
        scene.collection.objects.link(obj)
    a.material_slots[0].link = 'OBJECT'
    a.material_slots[0].material = bpy.data.materials.new('QA_Override')
    b.parent = a
    other = bpy.data.scenes.new('QA_Tab')
    other.collection.objects.link(b)
    # Exercise both range adapters and cross-range references above the
    # minimum file/run sizes. Keep real geometry and the untouched shared mesh.
    for i in range(3072):
        item = bpy.data.objects.new('QA_Range_%04d' % i, mesh.copy() if i < 512 else mesh)
        scene.collection.objects.link(item)
        item.parent = b
        if i < 512:
            # Distinct data per mesh detects accidental descriptor aliasing.
            attr = item.data.attributes.new('QA_Number', 'INT', 'POINT')
            attr.data[0].value = 7000 + i
            item.data.vertices[0].co.x = float(1000 + i)
        item['qa_index'] = i
    c = bpy.data.objects.new('QA_Complex', mesh)
    scene.collection.objects.link(c)
    c.modifiers.new('QA_Mod', 'BEVEL')
    c['value'] = 555
    im = bpy.data.images.new('QA_Packed', width=8, height=8)
    im.use_fake_user = True
    im.pixels[0] = 0.5  # An untouched generated image has nothing to pack.
    im.pack()
    assert im.packed_file
    bpy.ops.ed.undo_push(message='QA base')
    b.location.x = 12.0  # Intentionally no undo push.
    assert bpy.ops.wm.save_as_mainfile(filepath=drv.parity_base, copy=True,
                                        relative_remap=False, thumbnail=False,
                                        compress=False) == {'FINISHED'}
    assert before == [(w.as_pointer(), w.screen.as_pointer()) for w in wm.windows]
    # A dirty JPEG must keep its cached format on both paths.
    jpeg = bpy.data.images.new("QA_JPEG_source", width=16, height=16)
    jpeg.filepath_raw = drv.parity_base + ".jpg"
    jpeg.file_format = "JPEG"
    jpeg.save()
    photo = bpy.data.images.load(jpeg.filepath_raw, check_existing=False)
    photo.use_fake_user = True
    photo.pixels[0] = 0.5
    photo.update()
    assert photo.file_format == "JPEG" and photo.is_dirty
    packed = bool(photo.packed_file)  # Loading may already pack it.
    events = []
    def save_pre(path, *_args, c=c, events=events):
        events.append("pre")
        c["authoring_state"] = 42
    def save_post(path, *_args, events=events):
        events.append("post")
    bpy.app.handlers.save_pre.append(save_pre)
    bpy.app.handlers.save_post.append(save_post)
    try:
        drv.parity_id = wm.mixar_snapshot_start(drv.parity_part, turn=True)
        assert events == ["pre", "post"] and c["authoring_state"] == 42
        assert photo.file_format == "JPEG" and photo.is_dirty and bool(photo.packed_file) == packed
        assert bpy.ops.wm.save_auto_save(wait=True) == {"FINISHED"}
        assert events == ["pre", "post"]
        assert photo.file_format == "JPEG" and photo.is_dirty and bool(photo.packed_file) == packed
    finally:
        bpy.app.handlers.save_pre.remove(save_pre)
        bpy.app.handlers.save_post.remove(save_post)
    assert drv.parity_id > 0
    assert before == [(w.as_pointer(), w.screen.as_pointer()) for w in wm.windows]
    b.location.x = 77.0
    bpy.data.objects.remove(a, do_unlink=True)
    bpy.ops.ed.undo_push(message='QA after capture')
drv.parity_done = False
def finish(d=drv, wm=wm, os=os):
    result = wm.mixar_snapshot_poll(d.parity_id)
    if not result:
        return .05
    try:
        assert result == 1
        os.replace(d.parity_part, d.parity_result)
        d.parity_done = True
    finally:
        wm.mixar_snapshot_finish(d.parity_id, filed=False)
bpy.app.timers.register(finish)
result = bubbles
"""


def run(qa):
    out = Path(os.environ["QA_SCENARIO_OUT"])
    out.mkdir(parents=True, exist_ok=True)
    qa.wait("bool(drv.find(surface='pill_cat'))", timeout=12)
    qa.cmd("snap", path=str(out / "before.png"), area="VIEW_3D")
    qa.eval(f"drv.parity_base={str(out/'reference.mixar')!r}\n"
            f"drv.parity_part={str(out/'snapshot.part')!r}\n"
            f"drv.parity_result={str(out/'snapshot.mixar')!r}\nresult=True")
    names = qa.step("Save and capture with live companions", qa.eval, CAPTURE)
    qa.wait("drv.parity_done", timeout=90)
    qa.cmd("snap", path=str(out / "after.png"), area="VIEW_3D")
    (out / "companions.txt").write_text("\n".join(names), encoding="utf8")
    return {"excluded": names, "files": str(out)}


if __name__ == "__main__":
    run_scenario("snapshot_parity_e2e", run)
