# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Replay against a fresh QA Dev bundle with the default cube. Only local transport is used."""
import json
import os
from pathlib import Path
import time

from scribble_send_scenario import QA, draw, viewport

OUT = Path(os.getenv("QA_SCENARIO_OUT", "/tmp/mixar-angles"))
ARMED = "bpy.context.window_manager.mixar_feedback_armed"
READ = """
from mixar.modules.scribble_mark.core import feedback, feedback_views
s = bpy.context.scene
d = feedback.current(s)
w = drv.main_window()
a = next(area for area in w.screen.areas if area.as_pointer() == d.area)
rv = a.spaces.active.region_3d
"""


def run(q):
    OUT.mkdir(parents=True, exist_ok=True)
    q.cmd("dismiss_splash")
    q.wait("bpy.context.scene.mixie_chat_state == 'IDLE'", timeout=35)
    v = viewport(q)
    win = v["window"]

    def xy(u, h):
        return dict(window=win, x=int(v["x"] + u*v["w"]), y=int(v["y"] + h*v["h"]))

    def snap(name):
        q.cmd("snap", path=str(OUT / (name + ".png")),
              target={"surface": "feedback_bar", "value": "GRIP"}, margin=3000)

    def state():
        return q.eval(READ + """
result = dict(matrix=feedback_views.signature(rv), marks=len(d.marks),
              views=len(d.images.records), held=d.images.buffer is not None, stale=d.stale,
              points=[m['region']['anchor'] for m in d.marks],
              hover=d.hover_target[1] if d.hover_target else None)
""")

    def bar(value):
        q.click(surface="feedback_bar", value=value)

    def note(u, h, words, count):
        draw(q, v, (u, h), (u+.001, h))
        q.cmd("type", window=win, text=words)
        if count == 1:
            snap("target")
        q.cmd("press", key="RET", window=win)
        info = state()
        assert info["marks"] == count and not info["stale"], info
        assert q.eval("import chat_send_probe; result=len(chat_send_probe.calls)") == 0

    def drag(shift):
        before = state()
        end = xy(.55, .53) if shift else xy(.61, .52)
        q.cmd("drag", **{"from": xy(.5, .5), "to": end, "button": "MIDDLEMOUSE",
                         "steps": 10, "shift": shift})
        time.sleep(.52)
        after = state()
        assert after["matrix"] != before["matrix"] and after["marks"] == before["marks"], after
        print("pan" if shift else "orbit", "cached display", after["held"], flush=True)

    initial = q.eval(f"""
import os, sys
assert os.environ.get("MIXAR_QA") == "1"
sys.path.insert(0, {str(Path(__file__).parent.resolve())!r})
import chat_send_probe as probe
probe.install()
result = [len(bpy.data.cameras), [o.name for o in bpy.context.selected_objects]]
""")
    try:
        q.click(op="MIXAR_OT_viewport_feedback", window=win)
        q.wait(ARMED, timeout=6)
        p = xy(.5, .51)
        q.eval(f"drv.move_to(drv.main_window(), {p['x']}, {p['y']})")
        time.sleep(.18)
        assert state()["hover"] == "Cube", state()
        snap("hover")
        note(.48, .53, "Bevel this edge", 1)
        original = state()
        start = q.find(surface="feedback_pin", value="1")["widgets"][0]["center"]
        drag(True)
        shifted = q.find(surface="feedback_pin", value="1")["widgets"][0]["center"]
        assert shifted[0] > start[0] + v["w"]*.025, (start, shifted)
        assert original["points"] == state()["points"]
        snap("panned")
        drag(False)
        note(.55, .54, "Darken this side", 2)
        assert state()["views"] == 2
        snap("orbited")
        before = state()
        q.cmd("press", key="WHEELUPMOUSE", window=win)
        time.sleep(.55)
        assert state()["matrix"] != before["matrix"]
        note(.51, .48, "Soften here", 3)
        note(.58, .48, "Keep this corner", 4)
        assert state()["views"] == 3, state()
        bar("COMMENTS")
        snap("angles")
        bar("NOTE_1")
        assert q.eval(READ + "result = d.images.current_key(rv) == d.marks[0]['view']")
        assert q.eval(READ + "result = s.mixie_chat_input") == "Bevel this edge"
        snap("recalled")
        bar("SEND")
        q.wait("not " + ARMED, timeout=12)
        q.wait("len(__import__('chat_send_probe').calls) == 1", timeout=12)
        payload = q.eval(f"""
import chat_send_probe as probe
from pathlib import Path
import base64
assert len(probe.calls) == 1
call = probe.calls[0]
for index, image in enumerate(call['image_attachments'], 1):
    (Path({str(OUT)!r}) / f'sent-{{index}}.png').write_bytes(base64.b64decode(image['base64']))
result = [call['mark_context'], call['attachment_names'], call['message'],
          [len(bpy.data.cameras), [o.name for o in bpy.context.selected_objects]]]
probe.settle(bpy.context.scene)
""")
        packet, names, text, final = payload
        (OUT / "angles.json").write_text(json.dumps(packet))
        assert initial == final
        captures = packet["feedback"]["captures"]
        assert names == [c["annotated"] for c in captures] and len(set(names)) == 3, names
        assert len(packet["views"]) == 3
        assert [m["view"] for m in packet["marks"]] == [
            "feedback:" + captures[i]["image"] for i in (0, 1, 2, 2)]
        assert [m["id"] for m in packet["marks"]] == [1, 2, 3, 4]
        assert all(m["resolved"]["point"] for m in packet["marks"])
        assert all(n["object"]["name"] == "Cube" for n in packet["feedback"]["notes"])
        assert all(n["text"] in text for n in packet["feedback"]["notes"])
        visible = q.eval("result = [m.text for m in bpy.context.scene.mixie_chat_messages "
                         "if m.sender == 'USER'][-1]")
        assert visible == "1. Bevel this edge\n2. Darken this side\n3. Soften here\n4. Keep this corner", visible
        assert "View 1 · #1 (Cube) [point] Bevel this edge" in text
        q.eval("bpy.ops.mixar.bubble_restore()")
        q.wait("bool(drv.find(op='MIXAR_OT_viewport_feedback', area_type='AGENT_BUBBLE'))", timeout=8)
        q.cmd("snap", path=str(OUT / "chat.png"),
              target={"op": "MIXAR_OT_viewport_feedback", "area_type": "AGENT_BUBBLE"}, margin=1200)
        print("PASS Four comments, three angles, one local request", OUT)
    finally:
        q.eval("import chat_send_probe as probe; probe.uninstall()")


if __name__ == "__main__":
    run(QA())
