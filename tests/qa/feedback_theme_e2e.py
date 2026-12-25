# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Verify the live Feedback palette in an isolated QA profile. No model requests."""
import os
from pathlib import Path
import time

from PIL import Image

from scribble_send_scenario import QA, draw, viewport

OUT = Path(os.environ.get("QA_SCENARIO_OUT", "/tmp/mixar-feedback-theme"))
THEME = """
import os
assert os.environ.get('MIXAR_QA') == '1'
from mixar.modules.scribble_mark.core import feedback_theme, overlay
ui = bpy.context.preferences.themes[0].user_interface
"""


def run(q):
    OUT.mkdir(parents=True, exist_ok=True)
    q.cmd("dismiss_splash")
    q.wait("bpy.context.scene.mixie_chat_state == 'IDLE'", timeout=40)
    original = q.eval(THEME + "result=list(ui.mixar_toolbar_primary)")
    v = viewport(q)
    win = v['window']

    def snap(name, value, margin):
        path = OUT / (name + ".png")
        time.sleep(.35)
        q.cmd("snap", path=str(path), target=dict(surface="feedback_bar", value=value), margin=margin)
        return path

    def check_action(name):
        rgb = q.eval(THEME + """
result = [round(c*255) for c in feedback_theme.palette().toolbar_primary[:3]]
""")
        path = snap(name, "SEND", 0)
        with Image.open(path) as image:
            size = image.width * image.height
            colors = image.convert("RGB").getcolors(maxcolors=size)
            matching = sum(n for n, pixel in colors if max(abs(a-b) for a, b in zip(pixel, rgb)) <= 3)
            assert matching > size*.45, (name, rgb, matching, size)
        return rgb

    q.click(op="MIXAR_OT_viewport_feedback", window=win)
    q.wait("bool(drv.find(surface='feedback_bar', value='SEND'))", timeout=8)
    try:
        draw(q, v, (.48, .53), (.481, .53))
        q.wait("bool(drv.find(surface='feedback_editor', value='1'))", timeout=8)
        q.cmd("type", window=win, text="Soften this edge")
        q.wait("bpy.context.scene.mixie_chat_input == 'Soften this edge'", timeout=5)
        snap("editor", "UNDO", 820)
        before = check_action("action")
        q.eval(THEME + """
ui.mixar_toolbar_primary = (.32, .28, .73, 1)
overlay.tag_redraw()
""")
        changed = check_action("custom")
        assert changed == [82, 71, 186] and changed != before, (before, changed)
    finally:
        q.eval(THEME + f"ui.mixar_toolbar_primary = {original!r}\noverlay.tag_redraw()")
    assert check_action("restored") == before
    q.cmd("press", key="RET", window=win)
    q.click(surface="feedback_bar", value="COMMENTS")
    q.wait("bool(drv.find(surface='feedback_bar', value='NOTE_1'))", timeout=5)
    snap("comments", "UNDO", 510)
    q.cmd("press", key="ESC", window=win)
    q.click(surface="feedback_bar", value="DISCARD")
    q.wait("not bpy.context.window_manager.mixar_feedback_armed", timeout=6)
    print("PASS Live toolbar color, custom color and restored color", before, changed, OUT)


if __name__ == "__main__":
    run(QA())
