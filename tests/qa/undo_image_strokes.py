# SPDX-FileCopyrightText: Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Two independent paint deltas across a memfile preload and an edit round trip."""
from array import array
from hashlib import sha256
import json
from pathlib import Path
import tempfile


def paint(bpy, directory, baseline):
    ctx = bpy.context
    wm = ctx.window_manager
    wm.mixar_per_tab_undo = True
    assert bpy.ops.ed.undo_push(message='Initial') == {'FINISHED'}
    for name in 'AB':
        image = bpy.data.images.new(name, width=128, height=128)
        image.use_fake_user = True
    assert bpy.ops.object.mode_set(mode='TEXTURE_PAINT') == {'FINISHED'}
    settings = ctx.tool_settings.image_paint
    settings.mode = 'IMAGE'
    settings.canvas = bpy.data.images['A']
    settings.unified_paint_settings.color = (.8, .2, .7)
    settings.brush.color = (.8, .2, .7)
    view = ctx.space_data.region_3d
    view.view_rotation = (1, 0, 0, 0)
    view.view_distance = 7
    view.update()

    def checkpoint(label):
        bpy.data.objects['Light'].location.x += 1
        assert wm.mixar_undo_push(label, scene=ctx.scene)

    def pixels(image):
        return sha256(array('f', image.pixels)).hexdigest()

    def state():
        result = []
        for name in 'AB':
            image = bpy.data.images[name]
            dest = str(Path(directory) / (name + '.png'))
            image.save_render(dest)
            # Read the compressed pixels without adding IDs or tagging Main.
            png = Path(dest).read_bytes()
            at = 8
            blocks = []
            while at < len(png):
                size = int.from_bytes(png[at:at+4], 'big')
                if png[at+4:at+8] == b'IDAT':
                    blocks.append(png[at+8:at+8+size])
                at += 12 + size
            assert blocks
            result.append((pixels(image), sha256(b''.join(blocks)).hexdigest()))
        return result

    def history():
        return [r for r in json.loads(wm.mixar_undo_history)['steps'] if not r['skip']]

    checkpoint('Start')
    values = [state()]
    for index, name in enumerate('AB'):
        settings.canvas = bpy.data.images[name]
        ctx.view_layer.update()
        stroke = []
        for i in range(10):
            pos = ctx.region.width / 2 + i * 3, ctx.region.height / 2
            stroke.append(dict(name='', location=(0, 0, 1), mouse=pos, mouse_event=pos,
                               pressure=1., size=20, time=float(i), is_start=i == 0,
                               x_tilt=0., y_tilt=0.))
        assert bpy.ops.paint.image_paint('EXEC_DEFAULT', True, stroke=stroke) == {'FINISHED'}
        now = state()
        assert all(a != b for a, b in zip(now[index], values[-1][index]))
        assert now[1-index] == values[-1][1-index]
        values.append(now)
    checkpoint('End')
    assert bpy.ops.object.mode_set(mode='OBJECT') == {'FINISHED'}
    assert bpy.ops.ed.undo_push(message='Leave') == {'FINISHED'}
    assert bpy.ops.object.mode_set(mode='EDIT') == {'FINISHED'}
    assert bpy.ops.ed.undo_push(message='Edit') == {'FINISHED'}
    assert bpy.ops.object.mode_set(mode='OBJECT') == {'FINISHED'}
    assert bpy.ops.ed.undo_push(message='Return') == {'FINISHED'}
    rows = list(reversed(history()))
    start = next(i for i, row in enumerate(rows) if row['name'] == 'Start')
    steps = rows[start:]
    assert [r['type'] for r in steps] == [
        'GLOBAL_UNDO', 'IMAGE', 'IMAGE', 'GLOBAL_UNDO', 'GLOBAL_UNDO', 'EDIT_MESH', 'GLOBAL_UNDO'
    ], steps
    for direction, indices in [('undo', range(5, -1, -1)), ('redo', range(1, 7))]:
        for index in indices:
            assert getattr(bpy.ops.ed, direction)() == {'FINISHED'}
            rows = list(reversed(history()))
            assert rows[start + index]['cursor'], (direction, index, rows)
            images = [r for r in rows if r['type'] == 'IMAGE']
            assert len(images) == 2
            flags = [index >= 1, index >= 2]
            if not baseline:
                assert [r['applied'] for r in images] == flags, (direction, index, images)
            actual = state()
            print('IMAGE_WALK', direction, index, flags, actual, flush=True)
            assert actual == values[min(index, 2)], (direction, index, actual, values)
    print('IMAGE_WALK_OK', flush=True)


def run(bpy, fresh, baseline=False):
    with tempfile.TemporaryDirectory() as directory:
        fresh(paint)(bpy, directory, baseline)
