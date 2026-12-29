# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""A chat whose session the server refuses (a Mixar file shared between
accounts, or the owner's own when the server could not read who owns it):
the old chat goes to History without its session id, and the message is sent
once more in a new chat. New Chat, History and the checkpoint store are the
real ones; only the socket and the document writer are simulated."""

import importlib.util
import json
import sys
from threading import Event
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest
from _open_run_support import _scene, clean_state, live_bpy  # noqa: F401
from mixar.modules.space_mixie_chat.core import (
    chat_history, checkpoint_admission, checkpoint_store, held_sends, queue_processor, rules, turn_checkpoints,
    turn_events, turn_transport,
)
from mixar.modules.space_mixie_chat.core.session import SessionManager
from mixar.modules.space_mixie_chat.ui.operators import session_ops

FOREIGN = {'code': -32013, 'message': 'Session unavailable'}
# What the server sends for a refused chat (ws_commands.public_error).
REFUSED = {'code': -32020, 'message': 'Session unavailable', 'data': {
    'ok': False, 'status_code': 403, 'status': 'failure', 'message': 'Session unavailable', 'data': {}}}
OLD = 'old-session'
IMAGE = 'data:image/png;base64,AAAA'
OLD_CHAT = ['build a lamp', 'The lamp is ready.']


class _Row(SimpleNamespace):
    """A PropertyGroup stand-in the real serializer can walk."""

    @property
    def bl_rna(self):
        return SimpleNamespace(properties=dict(vars(self)))


class bpy_prop_collection(list):  # noqa: N801 — the serializer knows collections by this name
    def __init__(self, make):
        super().__init__()
        self._make = make

    def add(self):
        self.append(self._make())
        return self[-1]

    def remove(self, index):
        del self[index]


def _attachment():
    return _Row(image_path='', image_source='FILE', display_name='')


def _message():
    return _Row(sender='AGENT', text='', content='', bubble_id='', loader_visible=False, loader_texts='',
                interrupt_id='', question_ref='', export_request_id='', feedback_visible=False,
                message_type='', metadata='', loader_rotate_ms=0, loader_current_index=0, loader_spinner_index=0,
                ephemeral=False, input_type='', todo_items=[], action_items=[], image_items=[], step_items=[],
                steps_summary='', steps_collapsed=True, images_collapsed=False, thinking_text='',
                thinking_active=False, thinking_duration_ms=0, thinking_collapsed=True,
                attachments=bpy_prop_collection(_attachment))


def _say(scene, sender, text, bubble_id, **fields):
    msg = scene.mixie_chat_messages.add()
    msg.sender, msg.text, msg.bubble_id = sender, text, bubble_id
    vars(msg).update(fields)
    return msg


def _texts(scene, sender=None):
    return [m.text for m in scene.mixie_chat_messages if sender in (None, m.sender) and not m.loader_visible]


@pytest.fixture
def chat(monkeypatch, live_bpy, tmp_path):
    """The opened file: one tab holding the old chat, and an unrelated tab."""
    scenes = [_scene(session_id=OLD), _scene('Other', 'other')]
    for uid, scene in enumerate(scenes):
        scene.session_uid = uid
        scene.mixie_chat_messages = bpy_prop_collection(_message)
        scene.mixie_chat_pending_attachments = bpy_prop_collection(_attachment)
        scene.mixie_chat_user_id = 'reader@example.invalid'
        scene.mixie_checkpoint_session_id = ''
        scene.mixie_chat_user_has_engaged = True
    live_bpy.data.scenes.extend(scenes)
    scene = scenes[0]
    _say(scene, 'USER', OLD_CHAT[0], 'command-0')
    _say(scene, 'AGENT', OLD_CHAT[1], 'reply-0', content=OLD_CHAT[1], feedback_visible=True,
         question_ref='{"run_id": "old-run"}')

    monkeypatch.setattr(chat_history, '_mixar_home', lambda: str(tmp_path))
    monkeypatch.setattr(chat_history, '_cached_sessions', None)
    monkeypatch.setattr(live_bpy.data, 'filepath', str(tmp_path / 'shared.mixar'), raising=False)
    for module in (checkpoint_store, turn_checkpoints):
        monkeypatch.setattr(module, 'checkpoints_root', lambda: str(tmp_path / 'checkpoints'))

    def write_document(filepath='', **_kw):
        with open(filepath, 'w', encoding='utf-8') as handle:
            json.dump({'session': scene.mixie_session_id, 'chat': _texts(scene)}, handle)

    monkeypatch.setattr(live_bpy.ops.wm, 'save_as_mainfile', write_document)
    core = 'mixar.modules.space_mixie_chat.core.'
    for name in ('markdown_parser', 'lane_scene_sweep'):  # markdown_parser needs mistune
        monkeypatch.setitem(sys.modules, core + name, MagicMock())
    monkeypatch.setattr(turn_events, 'arm', lambda: None)
    monkeypatch.setattr(rules, 'rules_snapshot', lambda scene: {})
    monkeypatch.setattr(turn_transport, '_handlers', {})
    monkeypatch.setitem(sys.modules, 'mixar.modules.byok.core.turn_credentials', SimpleNamespace(
        prepare=lambda dispatch, **kw: dispatch({}, None)))
    monkeypatch.setattr(turn_transport.attachment_upload, 'server_supports', lambda: False)
    processor = Mock()
    monkeypatch.setattr(queue_processor, 'get_event_processor', lambda: processor)
    sent, cancelled, asked = [], [], []
    monkeypatch.setattr(session_ops, 'send_cancel_request_async', lambda sid, origin='': cancelled.append(sid))
    monkeypatch.setattr(turn_transport, 'command',
                        lambda method, payload, ack, command_id: sent.append((payload, ack, command_id)))
    monkeypatch.setattr('mixar.modules.space_mixie_chat.core.jsonrpc_client.get_jsonrpc_client',
                        lambda: SimpleNamespace(send_request=lambda method, params, *a, **kw: asked.append(params)))
    held_sends.clear_all()
    yield SimpleNamespace(scene=scene, other=scenes[1], sent=sent, cancelled=cancelled, asked=asked,
                          processor=processor)
    held_sends.clear_all()


def _send(chat, text='make it red'):
    """The composer's order: the snapshot, the bubble, the command, the bind."""
    scene = chat.scene
    record = turn_checkpoints.capture(scene, text)
    msg = _say(scene, 'USER', text, '')
    msg.attachments.add().image_path = '/tmp/reference.png'
    sid = SessionManager.start_session(scene, text)
    handler = turn_transport.create_turn_handler(scene.name)
    assert handler.start_stream(text, 'client', sid, user_message=msg,
                                image_attachments=[{'name': 'image', 'base64': 'AAAA'}])
    turn_checkpoints.bind_request(record, handler.last_command_id)


def _answer(chat, result):
    chat.sent[-1][1](result if 'code' in result else {'state': 'complete', 'result': result})
    turn_events._drain()


def _history():
    chat_history.invalidate_cache()
    return chat_history.list_sessions('reader@example.invalid')


@pytest.mark.parametrize('first,second', [
    (REFUSED, {'ok': True}),
    (REFUSED, REFUSED),
    (FOREIGN, {'ok': True}),
    (FOREIGN, FOREIGN),
    ({'code': -32603, 'message': 'Session unavailable'}, None),
    ({'code': -32013, 'message': 'Account is unavailable', 'data': {'status_code': 403}}, None),
    ({'ok': True}, None),
])
def test_shared_chat(chat, first, second):
    scene = chat.scene
    _send(chat)
    _answer(chat, first)
    if second:
        _answer(chat, second)
    assert chat.other.mixie_session_id == 'other'
    # A second refusal is an error like any other: no third attempt.
    assert chat.processor.handle_command_error.call_count == int('code' in (second or first))
    if not second:
        assert len(chat.sent) == 1 and scene.mixie_session_id == OLD
        assert _texts(scene) == OLD_CHAT + ['make it red'] and not _history()
        return
    assert len(chat.sent) == 2
    (before, _, old_id), (payload, _, command_id) = chat.sent
    assert command_id != old_id
    assert payload['session_id'] == scene.mixie_session_id not in ('', OLD)
    assert payload['message'] == 'make it red' and payload['content'] == before['content']
    assert payload['content'][1]['image_url']['url'] == IMAGE
    message, notice = list(scene.mixie_chat_messages)[:2]
    assert (message.text, message.bubble_id) == ('make it red', command_id)
    assert message.attachments[0].image_path == '/tmp/reference.png'
    assert _texts(scene, 'USER') == ['make it red']
    assert notice.sender == 'AGENT' and 'The old chat is in History' in notice.text
    assert 'another account' not in notice.text
    assert not chat.cancelled  # the old run may be another account's


def test_the_old_chat_is_in_history_without_its_session_id(chat):
    _send(chat)
    _answer(chat, REFUSED)
    entry, = _history()
    assert entry['title'] == OLD_CHAT[0] and entry['session_id'] not in ('', OLD, chat.scene.mixie_session_id)
    record = chat_history.load_session(entry['session_id'])
    assert [m['text'] for m in record['messages']] == OLD_CHAT  # not the message that moved on
    assert OLD not in json.dumps(record)
    # Nothing that addresses the refused run or its response.
    assert not any(m['question_ref'] or m['feedback_visible'] for m in record['messages'])


def _open_from_history(monkeypatch, live_bpy, scene, session_id):
    """The History row's operator; its class needs a real ``Operator`` base."""
    monkeypatch.setattr(live_bpy.types, 'Operator', type('Operator', (), {}), raising=False)
    monkeypatch.setattr(sys.modules['bpy.types'], 'Operator', type('Operator', (), {}), raising=False)
    name = 'mixar.modules.space_mixie_chat.ui.operators.history_ops'
    spec = importlib.util.find_spec(name)
    ops = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ops)
    row = ops.MIXIE_CHAT_OT_open_history_session()
    row.session_id, row.report = session_id, Mock()
    return row.execute(SimpleNamespace(scene=scene, window_manager=MagicMock()))


def test_a_message_sent_from_the_history_copy_starts_a_new_session(chat, monkeypatch, live_bpy):
    _send(chat)
    _answer(chat, REFUSED)
    first_new = chat.scene.mixie_session_id
    _answer(chat, {'ok': True})
    SessionManager.set_state(chat.scene, session_ops.SessionState.IDLE)
    entry, = _history()
    assert _open_from_history(monkeypatch, live_bpy, chat.scene, entry['session_id']) == {'FINISHED'}
    assert _texts(chat.scene) == OLD_CHAT
    _send(chat, 'and a shade')
    payload = chat.sent[-1][0]
    assert payload['session_id'] == entry['session_id'] not in (OLD, first_new)
    assert chat.cancelled == [first_new] and OLD not in json.dumps([chat.asked, payload])
    # The chat goes on in its own entry, next to the one it replaced on screen.
    assert chat_history.archive_current(chat.scene)
    assert sorted(e['title'] for e in _history()) == sorted([OLD_CHAT[0], 'make it red'])


def test_opening_the_same_shared_file_twice_keeps_one_history_entry(chat):
    _send(chat)
    file_chat = [dict(vars(m)) for m in chat.scene.mixie_chat_messages[:2]]
    _answer(chat, REFUSED)
    chat.scene.mixie_session_id = OLD
    chat.scene.mixie_chat_messages.clear()
    for fields in file_chat:
        vars(chat.scene.mixie_chat_messages.add()).update(fields)
    turn_events._blocked.clear()
    _send(chat, 'make it blue')
    _answer(chat, REFUSED)
    assert len(chat.sent) == 4 and len(_history()) == 1


@pytest.mark.parametrize('owner,entries', [('reader@example.invalid', {OLD}), ('guest-1@example.invalid', None)])
def test_a_chat_already_in_this_accounts_history_keeps_its_one_entry(chat, owner, entries):
    """The real owner can reopen it there; an entry filed under another
    identity on this computer is invisible to this one, so it needs a copy."""
    chat.scene.mixie_chat_user_id = owner
    assert chat_history.archive_current(chat.scene)
    chat.scene.mixie_chat_user_id = 'reader@example.invalid'
    _send(chat)
    _answer(chat, REFUSED)
    shown = {entry['session_id'] for entry in _history()}
    assert len(shown) == 1 and (shown == entries if entries else OLD not in shown)
    assert chat_history.load_session(OLD)['user_email'] == owner


def test_a_copy_owns_its_images(chat, tmp_path):
    """The old chat's images sit in a folder named after its session."""
    folder = tmp_path / 'chat_media' / OLD
    folder.mkdir(parents=True)
    (folder / 'view.png').write_bytes(b'png')
    chat.scene.mixie_chat_messages[0].attachments.add().image_path = str(folder / 'view.png')
    _send(chat)
    _answer(chat, REFUSED)
    entry, = _history()
    path = chat_history.load_session(entry['session_id'])['messages'][0]['attachments'][0]['image_path']
    assert OLD not in path and open(path, 'rb').read() == b'png'


@pytest.mark.parametrize('index_only', [False, True])
def test_failed_copy_stays_open_and_new_chat_preserves_the_owner(chat, monkeypatch, index_only):
    chat.scene.mixie_chat_user_id = 'owner@example.invalid'
    assert chat_history.archive_current(chat.scene)
    original = chat_history.load_session(OLD)
    chat.scene.mixie_chat_user_id = 'reader@example.invalid'
    _send(chat)
    refused, = turn_checkpoints.list_checkpoints(OLD)
    write = chat_history._atomic_write_json

    def fail(path, data):
        if not index_only or path.endswith('index.json'):
            raise PermissionError
        write(path, data)

    monkeypatch.setattr(chat_history, '_atomic_write_json', fail)
    _answer(chat, REFUSED)
    assert not turn_checkpoints.list_checkpoints(OLD)
    assert not turn_checkpoints.os.path.exists(checkpoint_store._file_path(refused))
    assert len(chat.sent) == 1
    assert _texts(chat.scene) == OLD_CHAT + ['make it red']
    chat.processor.handle_command_error.assert_called_once()
    copy_id = chat.scene.mixie_session_id
    if index_only:
        assert chat_history.load_session(copy_id)['message_count'] == len(OLD_CHAT)
    else:
        monkeypatch.setattr(chat_history, '_atomic_write_json', write)
    session_ops.start_new_chat(chat.scene)
    assert chat_history.load_session(OLD) == original
    assert OLD not in chat.cancelled
    assert [entry['session_id'] for entry in _history()] == ([] if index_only else [copy_id])
    copy = chat_history.load_session(copy_id)
    assert [m['text'] for m in copy['messages']] == OLD_CHAT + ['make it red']
    assert not any(m['question_ref'] or m['feedback_visible'] for m in copy['messages'])


def test_undo_rename_keeps_unsaved_refused_prompt(chat, monkeypatch, live_bpy):
    from mixar.modules.space_mixie_chat.core import undo_guard

    monkeypatch.setattr(undo_guard, 'bpy', live_bpy)
    scene = chat.scene
    scene.name, scene.session_uid = 'Lamp', 42
    _send(chat)
    monkeypatch.setattr(chat_history, '_atomic_write_json', Mock(side_effect=PermissionError))
    _answer(chat, REFUSED)
    copy_id = scene.mixie_session_id
    undo_guard._on_undo_pre(scene)
    scene.name, scene.mixie_session_id = 'Scene', OLD
    del scene.mixie_chat_messages[2:]
    undo_guard._on_undo_post(scene)
    assert _texts(scene) == OLD_CHAT + ['make it red']
    assert scene.mixie_session_id == copy_id != OLD


@pytest.mark.parametrize('phase', ['native', 'queued', 'publishing'])
def test_refusal_discards_pending_snapshot_even_if_history_fails(chat, monkeypatch, live_bpy, phase):
    from mixar.modules.session_recovery import snapshots

    wm = MagicMock()
    wm.mixar_snapshot_start.side_effect = lambda path, **kw: live_bpy.ops.wm.save_as_mainfile(path) or 1
    wm.mixar_snapshot_poll.return_value = 1
    monkeypatch.setattr(live_bpy.context, 'window_manager', wm)
    monkeypatch.setattr(chat_history, '_atomic_write_json', Mock(side_effect=PermissionError))
    started, release = Event(), Event()
    publish = checkpoint_store.publish

    def delayed_publish(*args, **kwargs):
        started.set()
        assert release.wait(5)
        return publish(*args, **kwargs)

    monkeypatch.setattr(checkpoint_store, 'publish', delayed_publish)
    try:
        _send(chat)
        assert snapshots.pending_turn()
        if phase == 'queued':
            snapshots.maintenance(release.wait, 5)
        if phase != 'native':
            snapshots._pump()
            future = snapshots._queue[0].future
        if phase == 'publishing':
            assert started.wait(5)
        _answer(chat, REFUSED)
    finally:
        release.set()
        snapshots.drain()
    if phase == 'publishing':
        assert future.result()[0]['record']['label'] == 'make it red'
    else:
        assert not started.is_set()
    assert not turn_checkpoints.list_checkpoints(OLD)
    wm.mixar_snapshot_finish.assert_called_once_with(1, filed=False)


def test_no_notice_when_there_was_no_chat_to_keep(chat):
    chat.scene.mixie_chat_messages.clear()
    _send(chat)
    _answer(chat, REFUSED)
    assert len(chat.sent) == 2 and not _history() and _texts(chat.scene) == ['make it red']


@pytest.mark.parametrize('queued', [False, True])
def test_the_draft_written_meanwhile_stays(chat, queued):
    scene = chat.scene
    _send(chat)
    scene.mixie_chat_input = 'next: a table'
    scene.mixie_chat_pending_attachments.add().image_path = '/tmp/table.png'
    if queued:
        held_sends.hold(scene, 'and a shade')
    _answer(chat, REFUSED)
    assert scene.mixie_chat_input == ('and a shade\n' if queued else '') + 'next: a table'
    assert [a.image_path for a in scene.mixie_chat_pending_attachments] == ['/tmp/table.png']
    assert _texts(scene, 'USER') == ['make it red']
    entry, = _history()
    assert entry['message_count'] == len(OLD_CHAT)  # the queued bubble is a draft again, not history


def test_new_chat_still_clears_the_draft(chat):
    chat.scene.mixie_chat_input = 'draft'
    session_ops.start_new_chat(chat.scene)
    assert chat.scene.mixie_chat_input == '' and chat.cancelled == [OLD]
    assert [entry['session_id'] for entry in _history()] == [OLD]


def test_the_first_turn_of_the_new_chat_can_be_reverted(chat):
    _send(chat)
    old, = turn_checkpoints.list_checkpoints(OLD)
    _answer(chat, REFUSED)
    scene, (_, _, command_id) = chat.scene, chat.sent[1]
    record, = turn_checkpoints.list_checkpoints(scene.mixie_session_id)
    assert record['request_id'] == command_id and record['label'] == 'make it red'
    assert (record['turn_index'], record['session_was_new'], record['message_count']) == (1, True, 0)
    with open(checkpoint_store._file_path(record), encoding='utf-8') as handle:
        assert json.load(handle) == {'session': scene.mixie_session_id, 'chat': []}
    line = turn_checkpoints.timeline(scene.mixie_session_id, scene)
    assert turn_checkpoints.describe_jump(line, record) == ('revert', 1, 1)
    # The refused turn never ran: its snapshot is gone, file included.
    assert not turn_checkpoints.list_checkpoints(OLD)
    assert not (turn_checkpoints.os.path.exists(checkpoint_store._file_path(old)))


def test_only_the_refused_turns_checkpoint_is_dropped(chat):
    chat.scene.mixie_chat_messages.clear()
    earlier = turn_checkpoints.capture(chat.scene, OLD_CHAT[0])
    turn_checkpoints.bind_request(earlier, 'command-0')
    _say(chat.scene, 'USER', OLD_CHAT[0], 'command-0')
    _send(chat)
    assert len(turn_checkpoints.list_checkpoints(OLD)) == 2
    _answer(chat, REFUSED)
    assert [r['request_id'] for r in turn_checkpoints.list_checkpoints(OLD)] == ['command-0']


def test_a_failed_snapshot_never_stops_the_resend(chat, monkeypatch, live_bpy):
    _send(chat)
    monkeypatch.setattr(live_bpy.ops.wm, 'save_as_mainfile', Mock(side_effect=RuntimeError('no space')))
    _answer(chat, REFUSED)
    assert len(chat.sent) == 2 and chat.sent[1][0]['session_id'] == chat.scene.mixie_session_id != OLD


def test_the_resend_keeps_the_folders_chosen_when_it_was_sent(chat, monkeypatch):
    from mixar.modules.context_folder.core import attach as folders
    chosen, seen = ((('folder-1', 'Props'),), '', ()), []
    monkeypatch.setattr(folders, 'selected_context',
                        lambda scene, selection: seen.append(selection) or scene)
    send = turn_transport.TurnTransport._send
    monkeypatch.setattr(turn_transport.TurnTransport, '_send', lambda self, *a, **kw: send(
        self, *a, **{**kw, 'context_selection': kw.get('context_selection') if kw.get('retry_of') else chosen}))
    _send(chat)
    _answer(chat, REFUSED)
    assert len(chat.sent) == 2
    assert seen == [chosen, chosen]


def test_a_skipped_snapshot_is_reported(chat, monkeypatch):
    warned = Mock()
    monkeypatch.setattr(checkpoint_admission, 'warn', warned)
    _send(chat)
    monkeypatch.setattr(turn_checkpoints, 'capture', lambda *a, **kw: None)
    _answer(chat, REFUSED)
    assert len(chat.sent) == 2
    warned.assert_called_once_with()


def test_http_refusal_requires_exact_message():
    match = turn_transport._session_unavailable
    assert match({'status_code': 403, 'message': 'Session unavailable'})
    assert not match({'status_code': 403, 'message': 'Forbidden'})
    assert not match({'status_code': 500, 'message': 'Session unavailable'})
