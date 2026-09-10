# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Real client dispatch/handshake contracts with an in-memory socket."""
import json
from types import SimpleNamespace as NS

import pytest

from mixar.modules.space_mixie_chat.core.jsonrpc_client import JSONRPCWebSocketClient
from mixar.modules.space_mixie_chat.core.jsonrpc_frames import HANDSHAKE_OK


class Socket:
    def __init__(self):
        self.sent = []

    def send(self, payload):
        self.sent.append(json.loads(payload))

    def settimeout(self, _):
        pass

    def recv_data(self, control_frame=False):
        from websocket import ABNF
        return ABNF.OPCODE_TEXT, json.dumps({'result': {'success': True}}).encode()


@pytest.mark.parametrize('enabled', [False, True])
def test_capability_requires_explicit_bridge_and_retains_existing_handshake(enabled):
    bridge = NS(client=None) if enabled else None
    client = JSONRPCWebSocketClient('http://localhost', 'qa', parallel_rpc=bridge)
    client._ws = Socket()
    assert client._perform_handshake() == HANDSHAKE_OK
    capabilities = client._ws.sent[0]['params']['capabilities']
    assert ('parallel_bpy_v1' in capabilities) is enabled
    assert {'script_execution', 'local_llm', 'liveness', 'addon_project_v1'} <= set(capabilities)
    if enabled:
        assert bridge.client is client


def test_unavailable_requests_reply_to_zero_id_and_notifications_do_not_reply():
    client = JSONRPCWebSocketClient('http://localhost', 'qa')
    message = {'jsonrpc': '2.0', 'method': 'blender.parallel.submit', 'params': {}}
    client._handle_message(dict(message, id=0))
    response = json.loads(client._outbound.get_nowait())
    assert response['id'] == 0
    assert response['result']['error']['code'] == 'capability_unavailable'
    client._handle_message(message)
    assert client._outbound.empty()


def test_deferred_result_is_sent_once_by_the_originating_bridge():
    queued = []
    bridge = NS(client=None, queue=lambda *args: queued.append(args))
    client = JSONRPCWebSocketClient('http://localhost', 'qa', parallel_rpc=bridge)
    client._handle_message({'jsonrpc': '2.0', 'id': 0, 'method': 'blender.parallel.status', 'params': {'batch_key': 'asset'}})
    assert queued == [('blender.parallel.status', {'batch_key': 'asset'}, 0)]
    assert client._outbound.empty()
    bridge.client.queue_response(0, {'success': True, 'state': 'finished'})
    assert json.loads(client._outbound.get_nowait())['result']['state'] == 'finished'
    assert client._outbound.empty()
