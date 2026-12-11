# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
"""Moodboard Export and Copy keep a picture's colours (no AgX wash-out).

QA_HARNESS=/path/to/harness MIXAR_QA_PORT=4777 python3 tests/qa/moodboard_export_colours_e2e.py
Fresh isolated Dev app; no fixture, no backend call, no credits.

A six-swatch picture (pink, black, skin, grey, green, white) is put on the
board, exported through the real `mixie.moodboard_export_images` operator
scoped to that card (PNG and JPEG) and saved by the clipboard helper. Every
swatch must match the source (PNG exact, JPEG within 3), while the scene keeps
AgX and its render settings. Before the fix white came out (195,195,193).
"""
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(os.environ['QA_HARNESS']) / 'scenarios'))
from lib import QA
from PIL import Image

OUT = Path(os.environ.get('MOODBOARD_EXPORT_QA_OUT', '/tmp/mixar-moodboard-export-colours'))
SWATCHES = [(200, 90, 110), (30, 30, 30), (230, 190, 160),
            (120, 120, 120), (40, 160, 60), (250, 250, 245)]


def make_source():
    im = Image.new('RGB', (300, 100))
    for i, colour in enumerate(SWATCHES):
        im.paste(colour, (i * 50, 0, i * 50 + 50, 100))
    path = OUT / 'source.png'
    im.save(path)
    return path


def sample(path):
    im = Image.open(path).convert('RGB')
    return [im.getpixel((i * 50 + 25, 50)) for i in range(len(SWATCHES))]


def run(qa):
    OUT.mkdir(parents=True, exist_ok=True)
    src = make_source()
    outputs = {k: OUT / f'export.{k}' for k in ('png', 'jpg')}
    clip = OUT / 'clipboard.png'
    for path in [*outputs.values(), clip]:
        path.unlink(missing_ok=True)
    state = qa.eval(f'''
import bpy
from mixar.modules.common.utils.image_utils import add_image_to_moodboard
from mixar.modules.moodboard.core.system_clipboard import save_blender_image_to_png
sc = bpy.context.scene
sc.view_settings.view_transform = 'AgX'
before = (sc.view_settings.view_transform, sc.render.image_settings.file_format,
          len(bpy.data.scenes))
img = bpy.data.images.load({str(src)!r}, check_existing=False)
img.pack()
item = add_image_to_moodboard(img, scene=sc) or sc.mixie_moodboard_images[-1]
media_id = item.node_id
if not media_id:
    # Untracked card: export through the selection, as a user would.
    for other in sc.mixie_moodboard_images:
        other.selected = False
    item.selected = True
for path in {[str(p) for p in outputs.values()]!r}:
    r = bpy.ops.mixie.moodboard_export_images('EXEC_DEFAULT', filepath=path, media_id=media_id)
    assert r == {{'FINISHED'}}, r
save_blender_image_to_png(img, {str(clip)!r}, sc)
after = (sc.view_settings.view_transform, sc.render.image_settings.file_format,
         len(bpy.data.scenes))
result = {{'media_id': media_id, 'before': before, 'after': after}}
''')
    assert state['before'] == state['after'], state
    verdict = {'scene': state, 'source': SWATCHES}
    for name, path, tol in (('png', outputs['png'], 0), ('jpg', outputs['jpg'], 3),
                            ('clipboard', clip, 0)):
        got = sample(path)
        worst = max(abs(a - b) for g, s in zip(got, SWATCHES) for a, b in zip(g, s))
        verdict[name] = {'pixels': got, 'max_diff': worst}
        assert worst <= tol, (name, got)
    verdict['passed'] = True
    return verdict


if __name__ == '__main__':
    verdict = run(QA())
    (OUT / 'verdict.json').write_text(json.dumps(verdict, indent=2))
    print(json.dumps(verdict, indent=2))
