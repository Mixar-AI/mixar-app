#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Drive the restored scene's Continue button with a local chat send probe."""

import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(os.environ["QA_HARNESS"]) / "scenarios"))
from lib import run_scenario

from mixie_open_type_send_e2e import FIELD, SCENE, open_pill, warp
from retry_chip_e2e import capture

TARGET = {"surface": "chat_action", "text": "Continue", "area_type": "AGENT_BUBBLE"}
DIRECT_ACTION = os.environ.get("MIXAR_QA_DIRECT_CONTINUE") == "1"


def dispatch_continue(qa):
    if not DIRECT_ACTION:
        return qa.click(**TARGET)
    return qa.eval(f"""
w=drv.main_window(); scene={SCENE}
message=next(m for m in scene.mixie_chat_messages if m.bubble_id.startswith(drv.crash_recovery.BUBBLE_PREFIX))
action=next(item for item in message.action_items if item.value.startswith(drv.crash_recovery.CONTINUE_PREFIX))
with bpy.context.temp_override(window=w):
    result=str(bpy.ops.mixie_chat.select_slot_action(bubble_id=message.bubble_id, action_value=action.value))
assert result == "{{'FINISHED'}}", result
""")


def open_recovery_chat(qa):
    if sys.platform == "darwin" and not DIRECT_ACTION:
        open_pill(qa)
        return
    qa.eval("""
with bpy.context.temp_override(window=drv.main_window()):
    result = str(bpy.ops.mixar.agent_bubble_show_window())
""")
    qa.wait(f"bool(drv.find(**{FIELD!r}))", timeout=10)


def run(qa):
    out = Path(os.environ["QA_SCENARIO_OUT"])
    out.mkdir(parents=True, exist_ok=True)
    draft_image = str(out / "unsent-draft.png")
    qa.press("ESC")
    qa.wait("hasattr(bpy.context.scene, 'mixie_chat_is_busy') and "
            "'select_slot_action' in dir(bpy.ops.mixie_chat) and "
            "'send_message' in dir(bpy.ops.mixie_chat)", timeout=30)
    local = str(Path(__file__).resolve().parent)
    qa.eval(
        f"import sys; sys.path.insert(0, {local!r})\n"
        "import chat_send_probe as probe; probe.install(); probe.connected=True\n"
        "from mixar.modules.session_recovery import runtime as recovery\n"
        "drv.crash_recovery = recovery; drv.crash_probe = probe\n"
        "from mixar.modules.space_mixie_chat.core import turn_checkpoints as cp, checkpoint_store as cs\n"
        "probe.crash_roots = (cp.checkpoints_root, cs.checkpoints_root)\n"
        f"cp.checkpoints_root = cs.checkpoints_root = lambda: {str(out / 'checkpoints')!r}\n"
        f"scene={SCENE}; scene.mixie_chat_messages.clear(); scene.mixie_session_id='qa-crash-scene'\n"
        "recovery.add_continue_notice(scene, scene.mixie_session_id, 1234.0)\n"
        "notice=next(m for m in scene.mixie_chat_messages if m.bubble_id.startswith(recovery.BUBBLE_PREFIX))\n"
        "recovery.continue_deferred(scene, scene.mixie_session_id, notice.bubble_id)\n"
        "scene.mixie_session_id='qa-other-chat'; result=True"
    )
    try:
        qa.wait("not drv.crash_recovery._pending_continue", timeout=3)
        assert qa.eval("result=len(drv.crash_probe.calls)") == 0
        message = qa.eval("result=drv.crash_recovery.CONTINUE_TEXT")
        qa.eval(
            f"recovery=drv.crash_recovery; scene={SCENE}\n"
            "recovery.remove_notice(scene); scene.mixie_session_id='qa-crash-scene'\n"
            "recovery.add_continue_notice(scene, scene.mixie_session_id, 1234.0)\n"
            "scene.mixie_chat_input='Unsent QA draft'\n"
            "image=bpy.data.images.new('QA draft image', width=8, height=8)\n"
            f"image.filepath_raw={draft_image!r}; image.file_format='PNG'; image.save()\n"
            "bpy.data.images.remove(image)\n"
            "attachment=scene.mixie_chat_pending_attachments.add(); attachment.display_name='Unsent QA image'\n"
            f"attachment.image_path={draft_image!r}\n"
            "result=True"
        )
        open_recovery_chat(qa)
        if not DIRECT_ACTION:
            qa.wait(f"bool(drv.find(**{TARGET!r}))", timeout=10)
        if sys.platform == "darwin" and not DIRECT_ACTION:
            capture(qa, out, "before.png")
        qa.eval(
            "drv._crash_original_click = drv.click_xy_steps\n"
            "def crash_live_click(win, *args, **kwargs):\n"
            "    pointer = win.as_pointer()\n"
            "    events = drv._crash_original_click(win, *args, **kwargs)\n"
            "    while any(w.as_pointer() == pointer for w in bpy.context.window_manager.windows):\n"
            "        try:\n"
            "            delay = next(events)\n"
            "        except StopIteration:\n"
            "            return\n"
            "        yield delay\n"
            "drv.click_xy_steps = crash_live_click; result=True"
        )
        if not DIRECT_ACTION:
            warp(qa, TARGET)
        qa.step("dispatch-continue", dispatch_continue, qa)
        qa.wait("len(drv.crash_probe.calls) == 1 and not drv.crash_recovery._pending_continue", timeout=5)
        assert message in qa.eval("result=drv.crash_probe.calls[0]['message']")
        assert qa.eval(f"result=[item.text for item in {SCENE}.mixie_chat_messages if item.sender=='USER']") == [message]
        assert qa.eval(f"result={SCENE}.mixie_chat_input") == "Unsent QA draft"
        assert qa.eval(
            f"result=[[item.display_name, item.image_path] for item in {SCENE}.mixie_chat_pending_attachments]"
        ) == [
            ["Unsent QA image", draft_image],
        ]
        assert not qa.eval("result=drv.crash_probe.calls[0].get('image_attachments')")
        assert qa.eval(
            "result=all(not item.bubble_id.startswith(drv.crash_recovery.BUBBLE_PREFIX) "
            f"for item in {SCENE}.mixie_chat_messages)"
        )
        qa.eval(f"drv.crash_probe.settle({SCENE}); result=True")
        open_recovery_chat(qa)
        if sys.platform == "darwin" and not DIRECT_ACTION:
            capture(qa, out, "after.png")
        return {"continued": 1, "stale_action_sent": False, "draft_preserved": True,
                "interaction": "operator" if DIRECT_ACTION else "native_click", "backend_calls": 0}
    finally:
        qa.eval(
            "if hasattr(drv, '_crash_original_click'): drv.click_xy_steps = drv._crash_original_click\n"
            "from mixar.modules.space_mixie_chat.core import turn_checkpoints as cp, checkpoint_store as cs\n"
            "probe=drv.crash_probe; cp.checkpoints_root, cs.checkpoints_root=probe.crash_roots\n"
            "probe.uninstall(); result=True"
        )


if __name__ == "__main__":
    run_scenario("crash_continue_identity_e2e", run)
