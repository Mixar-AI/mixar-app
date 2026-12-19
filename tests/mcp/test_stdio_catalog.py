# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""The launcher passes the backend's discovery hints through and indexes its own UI tools."""

import asyncio
import json

from mcp import Client

from mixar.modules.mcp_bridge.core import stdio_server

BACKEND_TOOLS = [
    {"name": "execute_bpy_script", "description": "Run bpy.\nMixar credits: free.",
     "inputSchema": {"type": "object", "properties": {"code": {"type": "string"}},
                     "additionalProperties": False},
     "_meta": {"mixar/domain": "build", "anthropic/alwaysLoad": True}},
    {"name": "mixar_tool_catalog", "description": "Index of Mixar tools.\nMixar credits: free.",
     "inputSchema": {"type": "object", "properties": {
         "query": {"type": "string"}, "domain": {"enum": ["account", "build"]}},
         "additionalProperties": False},
     "_meta": {"mixar/domain": "account"}},
]


class FakeConnector:
    def __init__(self):
        self.tasks, self.calls = set(), []
        self.health = {"ui_control": True}

    def catalog(self):
        return json.loads(json.dumps(BACKEND_TOOLS))

    def call(self, name, arguments, call_id):
        self.calls.append((name, arguments))
        payload = {"result": {"domains": {"build": 1}, "tools": [
            {"name": "execute_bpy_script", "domain": "build", "summary": "Run bpy.",
             "read_only": False, "credits": "free."}]}}
        # The backend's minimized envelope: a free call's receipt is in _meta only.
        return {"content": [{"type": "text", "text": json.dumps(payload["result"])}],
                "structuredContent": payload, "isError": False,
                "_meta": {"mixar/usage": {"call_id": call_id, "credits_charged": 0}}}

    def cancel(self, call_id=None):
        pass


def run(check):
    connector = FakeConnector()

    async def main():
        async with Client(stdio_server.create_server(connector)) as client:
            await check(client, connector)
    asyncio.run(main())


#: Claude Code keeps only this many characters of server instructions and of
#: each tool description; the full playbook is the backend's mixar_guide tool.
CLAUDE_CODE_TEXT_CAP = 2048


def test_instructions_teach_the_scene_workflow_within_claude_codes_cap():
    assert len(stdio_server.GUIDE) <= CLAUDE_CODE_TEXT_CAP
    for tool in ("mixar_guide", "mixar_scene_new", "scene_overview", "execute_bpy_script",
                 "render_viewport", "enqueue_generation", "get_all_queue_status",
                 "create_layered_material", "mixar_call_status"):
        assert tool in stdio_server.GUIDE
    flat = " ".join(stdio_server.GUIDE.split())
    assert "Splat worlds (world_labs) and videos only when the user wants one" in flat
    assert "Ask the user when an open choice matters" in flat and "never use OS-level computer use" in flat
    assert 'Choose each part\'s approach by judgement (notes in mixar_guide("generate"))' in flat
    import re
    assert not re.search(r"Blender\s+\d+\.\d+", stdio_server.GUIDE)
    from mixar.modules.common.ui_control.core import schema
    assert all(len(tool["description"]) <= CLAUDE_CODE_TEXT_CAP for tool in schema.tools())


def test_backend_discovery_hints_survive_the_launcher():
    async def check(client, connector):
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
        assert tools["execute_bpy_script"].meta["anthropic/alwaysLoad"] is True
        assert tools["mixar_ui_act"].meta["mixar/domain"] == "ui"
        assert tools["mixar_tool_catalog"].input_schema["properties"]["domain"]["enum"][-2:] == ["ui", "scenes"]
        assert tools["mixar_scene_new"].meta["mixar/domain"] == "scenes"
    run(check)


def test_catalog_index_merges_ui_tools_and_answers_the_ui_domain_locally():
    async def check(client, connector):
        merged = (await client.call_tool("mixar_tool_catalog", {})).structured_content["result"]
        assert merged["domains"] == {"build": 1, "ui": 5, "scenes": 6}
        assert {"mixar_ui_observe", "execute_bpy_script"} <= {entry["name"] for entry in merged["tools"]}
        ui_only = (await client.call_tool("mixar_tool_catalog", {"domain": "ui"})).structured_content
        assert {entry["domain"] for entry in ui_only["result"]["tools"]} == {"ui"}
        assert len(connector.calls) == 1  # domain="ui" never reaches the backend
        build_only = (await client.call_tool("mixar_tool_catalog", {"domain": "build"})).structured_content
        assert "ui" not in build_only["result"]["domains"]
    run(check)


def test_ui_input_tools_stay_hidden_until_the_selected_app_allows_them():
    """Several apps open and none chosen leaves health empty: nothing is allowed yet."""
    async def check(client, connector):
        from mixar.modules.common.ui_control.core import schema
        for health in ({}, {"ui_control": None}, {"ui_control": False}):
            connector.health = health
            listed = {tool.name for tool in (await client.list_tools()).tools}
            assert not listed & schema.UI_INPUT and "mixar_ui_context" in listed
            for query in ({"domain": "ui"}, {}):
                result = (await client.call_tool("mixar_tool_catalog", query)).structured_content["result"]
                assert not {entry["name"] for entry in result["tools"]} & schema.UI_INPUT
    run(check)


def test_changing_ui_control_updates_both_catalog_searches():
    async def check(client, connector):
        from mixar.modules.common.ui_control.core import schema
        for enabled in (False, True, False):
            connector.health = {"ui_control": enabled}
            listed = {tool.name for tool in (await client.list_tools()).tools}
            for query in ({"domain": "ui"}, {}):
                result = (await client.call_tool("mixar_tool_catalog", query)).structured_content["result"]
                names = {entry["name"] for entry in result["tools"] if entry["domain"] == "ui"}
                assert names == {name for name in listed if schema.DOMAINS.get(name) == "ui"}
                assert bool(names & schema.UI_INPUT) is enabled
                assert result["domains"]["ui"] == len(names)
    run(check)
