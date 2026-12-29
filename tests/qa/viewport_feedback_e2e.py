# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Replay from a fresh QA Dev app with the default cube and English UI.

QA_HARNESS=/path/to/harness MIXAR_QA_PORT=4793 python3 tests/qa/viewport_feedback_e2e.py
The local send probe and recognition fixture prevent paid requests.
"""
import json
import os
from pathlib import Path

from scribble_send_scenario import QA, draw, viewport

OUT = Path(os.getenv('QA_SCENARIO_OUT', '/tmp/mixar-viewport-feedback'))
ENTRY = 'MIXAR_OT_viewport_feedback'
ARMED = 'bpy.context.window_manager.mixar_feedback_armed'


def run(q):
    OUT.mkdir(parents=True, exist_ok=True)
    q.cmd('dismiss_splash')
    q.wait("bpy.context.scene.mixie_chat_state == 'IDLE'", timeout=45)
    q.eval(f"""
import sys, os
assert os.environ.get('MIXAR_QA') == '1'
sys.path.insert(0, {str(Path(__file__).resolve().parent)!r})
import chat_send_probe, voice_focus_probe
from mixar.modules.space_mixie_chat.core import scribble
voice_focus_probe.install()
chat_send_probe.install()
bpy.app.driver_namespace['feedback_reader'] = scribble._try_local
def read(payload, done):
    assert payload['strokes']
    done('rounder', 1.0, True)
    return True
scribble._try_local = read
""")
    v = viewport(q)
    win = v['window']

    def start():
        q.wait(f"bool(drv.find(op='{ENTRY}', window={win}))", timeout=8)
        q.click(op=ENTRY, window=win)
        q.wait(ARMED, timeout=5)
        q.wait("bool(drv.find(surface='feedback_bar', value='SEND'))", timeout=5)
        assert not q.find(op='MIXAR_OT_feedback_action')['widgets']

    def bar(value):
        q.click(surface='feedback_bar', value=value)

    def tool(value):
        bar('TOOLS')
        bar(value)

    def save(count):
        q.cmd('press', key='RET', window=win)
        assert q.eval("import chat_send_probe; result=len(chat_send_probe.calls)") == count
        assert q.eval("result=" + ARMED)

    def send(count):
        if count == 2:
            bar('SEND')
        else:
            q.cmd('press', key='RET', ctrl=True, window=win)
        q.wait('not ' + ARMED, timeout=8)
        q.wait(f"len(__import__('chat_send_probe').calls) == {count}", timeout=8)
        return q.eval("""
import chat_send_probe as probe
call = probe.calls[-1]
result = [call['message'], call['mark_context'], call['attachment_names'],
          len(call['image_attachments'])]
probe.settle(bpy.context.scene)
""")

    def snap(name):
        q.cmd('snap', path=str(OUT / (name + '.png')), target={'surface': 'feedback_bar', 'value': 'GRIP'}, margin=3000)

    try:
        before = q.eval('result=[len(bpy.data.cameras),len(bpy.data.objects["Cube"].vertex_groups)]')
        start()
        q.cmd('type', window=win, text='less contrast')
        save(0)
        text, packet, names, images = send(1)
        assert text.endswith('less contrast') and images == 1
        assert not packet['marks'] and packet['feedback']['image'] == names[0]

        start()
        draw(q, v, (.46, .55), (.461, .55))
        q.cmd('type', window=win, text='wider')
        save(1)
        save(1)
        draw(q, v, (.56, .5), (.561, .5))
        q.cmd('type', window=win, text='thinner')
        save(1)
        q.click(surface='feedback_pin', value='1')
        assert q.eval('result=bpy.context.scene.mixie_chat_input') == 'wider'
        q.cmd('press', key='TAB', window=win)
        assert q.eval('result=bpy.context.scene.mixie_chat_input') == 'thinner'
        bar('COMMENTS')
        bar('RETARGET')
        draw(q, v, (.54, .52), (.541, .52))
        snap('editing')
        save(1)
        snap('notes')
        bar('COMMENTS')
        snap('comments')
        bar('NOTE_1')
        assert q.eval('result=bpy.context.scene.mixie_chat_input') == 'wider'
        text, packet, names, images = send(2)
        assert images == 2 and names[0] == packet['feedback']['annotated']
        assert '#1 (Cube) [point] wider' in text and '#2 (Cube) [point] thinner' in text
        notes = packet['feedback']['notes']
        assert [n['text'] for n in notes] == ['wider', 'thinner']
        assert notes[0]['object']['vertices'] == 8 and len(notes[0]['base_face']['local']) == 4
        assert abs(packet['marks'][1]['region']['anchor'][0] - .54) < .01
        (OUT / 'packet.json').write_text(json.dumps(packet))

        start()
        bar('TOOLS')
        snap('tools')
        bar('COMPARE')
        snap('before')
        bar('ADJUST')
        tool('move')
        draw(q, v, (.45, .55), (.67, .35))
        tool('WRITE')
        box = q.eval("""
from mixar.modules.scribble_mark.core import feedback, feedback_draw, overlay
d = feedback.current(bpy.context.scene)
assert d.writing
result = feedback_draw.writing_area(d, overlay.ui_scale())
""")
        x, y, w, h = box
        draw(q, v, ((x+w*.1)/v['w'], (y+h*.3)/v['h']), ((x+w*.5)/v['w'], (y+h*.7)/v['h']))
        snap('writing')
        q.cmd('press', key='RET', window=win)
        q.wait("'rounder' in bpy.context.scene.mixie_chat_input", timeout=5)
        for mode, u in [('keep', .55), ('outline', .4)]:
            bar('TOOLS')
            bar(mode)
            draw(q, v, (u, .49), (u+.05, .55))
        text, packet, names, images = send(3)
        assert 'rounder' in text and packet['feedback']['adjust'][0]['name'] == 'Cube'
        notes = packet['feedback']['notes']
        assert [n['kind'] for n in notes] == ['move', 'keep', 'outline']
        assert notes[0]['end'] and notes[0]['destination']
        start()
        for u, height, words in [
                (.46, .65, 'Soften the upper edge'),
                (.54, .58, 'Make this face darker'),
                (.41, .48, 'Add a small bevel'),
                (.53, .38, 'Keep this corner'),
                (.548, .38, 'Remove the seam')]:
            draw(q, v, (u, height), (u+.001, height))
            q.cmd('type', window=win, text=words)
            save(3)
        assert len(q.find(surface='feedback_pin')['widgets']) == 5
        bar('COMMENTS')
        snap('five-comments')
        bar('NOTE_5')
        assert q.eval('result=bpy.context.scene.mixie_chat_input') == 'Remove the seam'
        bar('UNDO')
        assert len(q.find(surface='feedback_pin')['widgets']) == 4
        bar('DISCARD')
        q.wait('not ' + ARMED, timeout=5)
        assert q.eval('result=len(bpy.context.scene.mixie_chat_pending_attachments)') == 0
        assert before == q.eval('result=[len(bpy.data.cameras),len(bpy.data.objects["Cube"].vertex_groups)]')
        start()
        grip = dict(surface='feedback_bar', value='GRIP')
        initial = q.find(**grip)['widgets'][0]['center']
        dest = dict(x=initial[0]+30, y=v['y']+int(.85*v['h']), window=win)
        q.cmd('drag', **{'from': grip, 'to': dest, 'steps': 12, 'button': 'LEFTMOUSE'})
        moved = q.find(**grip)['widgets'][0]['center']
        assert moved[1] > initial[1]+100, (initial, moved)
        assert not q.find(surface='feedback_pin')['widgets']
        bar('TOOLS')
        snap('moved')
        q.cmd('press', key='ESC', window=win)
        assert q.eval('result=' + ARMED)
        bar('VOICE')
        q.wait("bpy.context.window_manager.mixie_chat_voice_status == 'Listening'", timeout=6)
        bar('VOICE')
        q.eval("import voice_focus_probe; voice_focus_probe.finish('Brighter')")
        q.wait("'Brighter' in bpy.context.scene.mixie_chat_input", timeout=6)
        bar('DISCARD')
        q.wait('not ' + ARMED, timeout=5)

        # Exactly one chat button. It must run the same viewport modal.
        q.eval("bpy.ops.mixar.bubble_restore()")
        q.wait(f"bool(drv.find(op='{ENTRY}', area_type='AGENT_BUBBLE'))", timeout=8)
        assert len(q.find(op=ENTRY, area_type='AGENT_BUBBLE')['widgets']) == 1
        assert not q.find(op='MIXAR_OT_scribble_toggle')['widgets']
        assert q.eval("result=not hasattr(bpy.types,'MIXAR_OT_scribble_mark_draw') and "
                      "not hasattr(bpy.context.window_manager,'mixar_mark_intent')")
        q.cmd('snap', path=str(OUT / 'chat.png'),
              target={'op': ENTRY, 'area_type': 'AGENT_BUBBLE'}, margin=900)
        q.click(op=ENTRY, area_type='AGENT_BUBBLE')
        q.wait(ARMED, timeout=8)
        draw(q, v, (.46, .55), (.461, .55))
        q.cmd('type', window=win, text='Softer')
        save(3)
        bar('COMMENTS')
        bar('NOTE_1')
        assert q.eval('result=bpy.context.scene.mixie_chat_input') == 'Softer'
        bar('SEND')
        q.wait('not ' + ARMED, timeout=8)
        q.wait("len(__import__('chat_send_probe').calls) == 4", timeout=10)
        assert q.eval("import chat_send_probe; result=chat_send_probe.calls[-1]['mark_context']"
                      "['feedback']['notes'][0]['text']") == 'Softer'
        q.eval("import chat_send_probe as probe; probe.settle(bpy.context.scene)")
        start()
        assert not q.find(surface='feedback_pin')['widgets']
        # A stray click must not reach the message, screenshot or scene context.
        draw(q, v, (.4, .48), (.401, .48))
        snap('uncommitted')
        bar('SEND')
        q.wait('not ' + ARMED, timeout=8)
        q.wait("len(__import__('chat_send_probe').calls) == 5", timeout=10)
        q.eval("""
import chat_send_probe as probe
call = probe.calls[-1]
assert call['message'].endswith('Review this viewport. Ask before making changes.')
assert not call['mark_context']['marks'] and len(call['image_attachments']) == 1
assert not call['mark_context']['feedback']['notes']
assert not call['mark_context']['feedback']['annotated']
probe.settle(bpy.context.scene)
""")
        print('Feedback passed from both the viewport and Mixie', OUT)
    finally:
        q.eval("""
from mixar.modules.space_mixie_chat.core import scribble
import chat_send_probe, voice_focus_probe
voice_focus_probe.uninstall()
scribble._try_local = bpy.app.driver_namespace.pop('feedback_reader')
chat_send_probe.uninstall()
""")


if __name__ == '__main__':
    run(QA())
