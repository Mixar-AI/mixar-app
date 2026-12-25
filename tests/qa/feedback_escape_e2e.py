# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Escape, provisional pins, and re-entry. Use a fresh QA app, no Send or backend needed."""
import os
from pathlib import Path

from scribble_send_scenario import QA, draw, viewport

OUT = Path(os.getenv('QA_SCENARIO_OUT', '/tmp/mixar-esc'))
ENTRY = 'MIXAR_OT_viewport_feedback'
ARMED = 'bpy.context.window_manager.mixar_feedback_armed'


def run(q):
    OUT.mkdir(parents=True, exist_ok=True)
    q.cmd('dismiss_splash')
    v = viewport(q)
    win = v['window']
    q.eval("""
import os
assert os.environ.get('MIXAR_QA') == '1'
s = bpy.context.scene
assert not s.mixie_chat_pending_attachments and not s.mixie_chat_input
s.mixie_chat_input = 'Existing chat draft'
""")

    def open_tool(chat=False):
        target = dict(area_type='AGENT_BUBBLE') if chat else dict(window=win)
        if chat:
            q.eval("bpy.ops.mixar.bubble_restore()")
        q.wait(f"bool(drv.find(op='{ENTRY}', **{target!r}))", timeout=10)
        q.click(op=ENTRY, **target)
        q.wait(ARMED, timeout=5)
        q.wait("bool(drv.find(surface='feedback_bar', value='SEND'))", timeout=5)

    def key(code='ESC'):
        q.cmd('press', key=code, window=win)

    def tap(u, h):
        draw(q, v, (u, h), (u+.001, h))

    def check(n, active, words):
        assert len(q.find(surface='feedback_pin')['widgets']) == n
        state = q.eval("""
from mixar.modules.scribble_mark.core import feedback
s = bpy.context.scene
d = feedback.current(s)
assert bpy.context.window_manager.mixar_feedback_armed and d.live
assert not s.mixie_chat_pending_attachments
assert len(d.marks) == len(d.notes) == len(d.text)-1
result = [len(d.marks), d.active, s.mixie_chat_input]
""")
        assert state == [n, active, words], state

    def closed():
        q.wait('not ' + ARMED, timeout=5)
        q.eval("""
from mixar.modules.scribble_mark.core import feedback
s = bpy.context.scene
assert not feedback.current(s) and not s.mixie_chat_pending_attachments
assert s.mixie_chat_input == 'Existing chat draft'
""")

    def snap(name):
        q.cmd('snap', path=str(OUT / (name + '.png')),
              target={'surface': 'feedback_bar', 'value': 'GRIP'}, margin=3000)

    open_tool()
    tap(.34, .51)
    check(1, 1, '')
    snap('pending-pin')
    key()
    check(0, 0, 'Existing chat draft')
    snap('after-escape')
    key()
    closed()
    open_tool(chat=True)
    tap(.30, .45)
    tap(.65, .55)
    check(1, 1, '')
    q.click(surface='feedback_editor', value='1')
    check(1, 1, '')
    key('RET')
    check(0, 0, 'Existing chat draft')
    tap(.33, .55)
    q.cmd('type', window=win, text='Keep this')
    key('RET')
    tap(.69, .4)
    q.cmd('type', window=win, text='Cancel this')
    key()
    check(1, 0, 'Existing chat draft')
    q.click(surface='feedback_pin', value='1')
    q.cmd('type', window=win, text=' edit')
    key()
    check(1, 0, 'Existing chat draft')
    q.click(surface='feedback_bar', value='COMMENTS')
    q.click(surface='feedback_bar', value='NOTE_1')
    check(1, 1, 'Keep this')
    key()
    key()
    check(1, 0, 'Existing chat draft')
    snap('discard-warning')
    key()
    closed()
    open_tool()
    key()
    closed()
    q.eval("bpy.context.scene.mixie_chat_input = ''")
    print('PASS Escape cancels one pin, preserves edits and reopens from both buttons', OUT)


if __name__ == '__main__':
    run(QA())
