# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from _open_run_support import clean_state, live_bpy  # noqa: F401
from test_scene_tab_ops import rig  # noqa: F401
from test_scene_tabs_mirror import mirror  # noqa: F401
from mixar.modules.space_mixie_chat.constants import INTERNAL_RENDER_SCENE_PROP, LOCAL_NOTICE_PREFIX
from mixar.modules.space_mixie_chat.core import created_scene_notice as notice
from mixar.modules.space_mixie_chat.core import message_helpers, scene_naming, steps_recorder
from mixar.modules.space_mixie_chat.core.queue_processor import EventProcessor
from mixar.modules.space_mixie_chat.ui.properties import scene_tabs_props as props


def screen_with_area(area_type='VIEW_3D', hosts_drawer=True):
    area = SimpleNamespace(type=area_type, mixar_scenes_drawer_hosts=lambda: hosts_drawer,
                           regions=[SimpleNamespace(type='WINDOW')], spaces=SimpleNamespace(active=None))
    return SimpleNamespace(areas=[area])


@pytest.fixture
def ui(rig, mirror, monkeypatch):
    monkeypatch.setattr(props, '_created_attention_until', {})
    props.bpy.context.window_manager.windows = rig.windows
    for window in rig.windows:
        window.screen = screen_with_area()
        window.workspace = None
    monkeypatch.setattr(props.bpy.context, 'temp_override', lambda **kwargs: nullcontext())
    reveal = Mock()
    monkeypatch.setattr(props.bpy.ops.view3d, 'scenes_drawer_reveal', reveal)
    add_message = Mock()
    monkeypatch.setattr(notice, 'add_agent_message', add_message)
    return add_message, reveal


def test_creation_reports_to_original_even_if_copy_shares_session_and_names_swap(rig, mirror, ui, monkeypatch):
    now = Mock(return_value=11.0)
    monkeypatch.setattr(props.time, 'monotonic', now)
    before = notice.snapshot('sess-a')
    child = rig.scenes.new('Dust Tornado')
    child.mixie_session_id = 'sess-a'
    child.name, rig.a.name = rig.a.name, child.name
    lane = rig.scenes.new('Workspace')
    lane.mixie_session_id = 'agentlane:child'
    preview = rig.scenes.new('Render')
    preview[INTERNAL_RENDER_SCENE_PROP] = True
    temporary = rig.scenes.new('Discarded')
    rig.scenes.remove(temporary)

    notice.announce_created_scenes(before)
    msg, reveal = ui
    msg.assert_called_once_with(rig.a, 'I created “Scene”. You can open it from Scene tabs.', local_notice=True)
    reveal.assert_called_once_with(scene_uid=str(child.session_uid))
    assert [s.scene_name for s in mirror if s.attention] == ['Scene']
    assert [s.scene_name for s in mirror if s.is_active] == ['Dust Tornado']
    assert all(w.scene is rig.a for w in rig.windows)
    now.return_value += 5.0
    props.refresh_scene_tabs()
    assert not any(s.attention for s in mirror)

    # A later call that merely renames a tab must not repeat the notice.
    before = notice.snapshot('sess-a')
    child.name = 'New name'
    notice.announce_created_scenes(before)
    assert msg.call_count == 1


@pytest.mark.parametrize('other_window', [0, 1], ids=['other-first', 'origin-first'])
def test_different_scenes_in_drawer_hosts_only_record_origin_notice(rig, ui, other_window):
    other = rig.scenes.new('User tab')
    rig.windows[other_window].scene = other
    before = notice.snapshot('sess-a')
    b = rig.scenes.new('Background creation')
    notice.announce_created_scenes(before)
    msg, reveal = ui
    msg.assert_called_once_with(rig.a, 'I created “Background creation”. You can open it from Scene tabs.', local_notice=True)
    reveal.assert_not_called()
    assert b.session_uid not in props._created_attention_until


@pytest.mark.parametrize(('area_type', 'hosts'), [('AGENT_BUBBLE', True), ('VIEW_3D', False)])
def test_non_drawer_window_does_not_hide_new_card_in_original_viewport(rig, ui, area_type, hosts):
    other_window = rig.windows[0]
    other_window.screen = screen_with_area(area_type, hosts)
    other_window.scene = rig.scenes.new('Other')
    before = notice.snapshot('sess-a')
    child = rig.scenes.new('New tab')
    notice.announce_created_scenes(before)
    msg, reveal = ui
    msg.assert_called_once_with(rig.a, 'I created “New tab”. You can open it from Scene tabs.', local_notice=True)
    reveal.assert_called_once_with(scene_uid=str(child.session_uid))
    assert child.session_uid in props._created_attention_until


def test_non_chat_routes_and_deleted_chat_have_no_notice(rig, mirror, ui):
    for sid in ('', 'agent:connection', 'missing', rig.lane.mixie_session_id):
        assert notice.snapshot(sid) is None
    assert notice.snapshot('sess-a', {'mcp_operation_id': 'external'}) is None
    before = notice.snapshot('sess-a')
    rig.scenes.remove(rig.a)
    new = rig.scenes.new('A')
    new.mixie_session_id = 'sess-a'
    notice.announce_created_scenes(before)
    msg, reveal = ui
    msg.assert_not_called()
    reveal.assert_not_called()


def test_local_notice_cannot_own_following_steps_or_feedback(monkeypatch):
    class Messages(list):
        def add(self):
            msg = SimpleNamespace(step_items=[], feedback_visible=False)
            self.append(msg)
            return msg

    messages = Messages()
    reply = messages.add()
    reply.sender, reply.bubble_id, reply.text = 'AGENT', 'streamed', 'Working on it'
    scene = SimpleNamespace(mixie_chat_messages=messages)
    monkeypatch.setattr('mixar.modules.space_mixie_chat.core.animation_manager.start_slide_redraw_burst', Mock())
    message_helpers.add_agent_message(scene, 'Created Scene B.', local_notice=True)
    created = messages[-1]
    assert created.bubble_id.startswith(LOCAL_NOTICE_PREFIX)
    assert created.text == created.content == 'Created Scene B.'

    assert steps_recorder._find_active_agent_bubble(scene) is reply
    EventProcessor._show_feedback_on_last_agent_message(scene)
    assert reply.feedback_visible and not created.feedback_visible
    messages.remove(reply)
    assert steps_recorder._find_active_agent_bubble(scene) is None
    assert scene_naming.is_first_prompt(scene)
