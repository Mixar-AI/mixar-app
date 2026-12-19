# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Exercise the packaged Claude plugin against the loopback e2e_backend fixture.

Prepare e2e_backend.py in QA_HOME/.mixar, then start e2e_launch.py on that fixture
with --discovery-dir QA_HOME/.mixar/mcp. Turn on Connect MCP in the QA app.
Uses the MCP SDK and the existing QA scene assertions; no model turn or paid job.
"""
import argparse
import asyncio
import base64
import json
from pathlib import Path
from uuid import uuid4

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from e2e_scene import assert_appearance, assert_scene, cube_script, load_qa


GENERATION_OPERATORS = {
    "model_3d": "mixie.image_to_3d_generate",
    "tripo_texture": "mixie.agent_pbr_generate",
    "mat_gen": "matgen.generate_material",
    "tripo_rig": "mixie.agent_auto_rig",
    "image_gen": "mixie.imagegen_generate",
    "video_gen": "mixie.agent_video_generate",
}


def queued_jobs(qa):
    return qa.eval("from mixar.modules.common.job_queue.core.queue_manager import all_queues\n"
                   "result = sum(len(queue.snapshot()) for queue in all_queues())")


def assert_refused(result, reason):
    assert result.is_error and reason in result.structured_content["result"]["error"]["message"], result
    assert result.meta["mixar/usage"]["credits_charged"] == 0, result.meta


async def run(args):
    qa = load_qa(args.qa_harness, args.qa_port)
    fixture = json.loads((args.qa_home / ".mixar/fixture.json").read_text())
    endpoint = qa.eval("from mixar.config.config import get_server_url\n"
                       "import os\nresult = get_server_url() if os.getenv('MIXAR_QA') == '1' else ''")
    assert endpoint == fixture["backend_url"] and endpoint.startswith("http://127.0.0.1:"), endpoint
    qa.wait("__import__('mixar.modules.mcp_bridge.core.runtime', fromlist=['snapshot']).snapshot().get('connected')",
            timeout=60)
    config = json.loads((args.plugin / ".mcp.json").read_text())["mcpServers"]["mixar"]
    entry = config["command"].replace("${CLAUDE_PLUGIN_ROOT}", str(args.plugin.resolve()))
    server = StdioServerParameters(command=entry, args=config["args"], env={"HOME": str(args.qa_home.resolve())})
    args.out.mkdir(exist_ok=True, parents=True)
    async with stdio_client(server) as (read, write), ClientSession(read, write, read_timeout_seconds=180) as client:
        init = await client.initialize()
        assert not init.instructions and not init.capabilities.resources and not init.capabilities.prompts
        tools = await client.list_tools()
        assert not tools.next_cursor  # The desktop combines all upstream pages.
        names = {tool.name for tool in tools.tools}
        hidden = {"mixar_guide", "enqueue_generation", "get_generation_params", "create_layered_material",
                  "mixar_ui_act", "detect_turnaround_views", "poll_generation"}
        assert not hidden & names and {"execute_bpy_script", "render_viewport", "export_scene"} <= names

        async def call(name, arguments=None, refused=False):
            result = await client.call_tool(name, arguments or {})
            assert bool(result.is_error) == refused, (name, str(result.structured_content)[:1200])
            return result

        await call("mixar_status")
        credits = (await call("mixar_credit_balance")).structured_content["result"]["available_credits"]
        assert credits == 2 and queued_jobs(qa) == 0
        catalog = (await call("mixar_tool_catalog")).structured_content["result"]["tools"]
        assert not hidden & {item["name"] for item in catalog}
        # Empty inputs cannot start a job even on a misconfigured fixture.
        for name in sorted(hidden):
            await call(name, refused=True)
        await call("mixar_tool_quote", {"tool": "enqueue_generation"}, refused=True)
        quote = await call("mixar_tool_quote", {"tool": "execute_bpy_script"})
        assert quote.structured_content["result"]["total_credits"] == 0
        for job_type, operator in GENERATION_OPERATORS.items():
            result = await call("enqueue_generation", {"job_type": job_type, "params": {}}, refused=True)
            assert_refused(result, "unavailable in the Claude scene connection")
            script = f"bpy.ops.{operator}()"
            for arguments in ({"code": script}, {"steps": [script]}):
                result = await call("execute_bpy_script", arguments, refused=True)
                assert_refused(result, "AI generation is unavailable in this connection. No script ran.")
        jobs = queued_jobs(qa)
        assert jobs == 0

        name = "MCP_QA_CUBE_" + uuid4().hex[:8]
        await call("mixar_scene_new", {"name": name})
        await call("execute_bpy_script", {"code": cube_script(name)})
        state = assert_scene(qa, name)
        assert state["exists"] and state["vertices"] == 8
        assert_appearance(state)
        preview = await call("render_viewport", {"view": "hero", "focus_objects": [name], "width": 640, "height": 480})
        image = next(block for block in preview.content if block.type == "image")
        suffix = ".jpg" if image.mime_type == "image/jpeg" else ".png"
        (args.out / ("scene-preview" + suffix)).write_bytes(base64.b64decode(image.data, validate=True))
        qa.cmd("snap", path=str(args.out / "desktop-result.png"))
        remaining = (await call("mixar_credit_balance")).structured_content["result"]["available_credits"]
        assert credits == remaining == 2
        return {"live_tools": len(names), "refused_tools": sorted(hidden),
                "refused_generation_types": list(GENERATION_OPERATORS), "queued_jobs": jobs, "object": name,
                "mesh_vertices": state["vertices"], "credits_before": credits, "credits_after": remaining}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("plugin", "qa-home", "qa-harness", "out"):
        parser.add_argument("--" + option, type=Path, required=True)
    parser.add_argument("--qa-port", type=int, required=True)
    args = parser.parse_args()
    print(json.dumps(asyncio.run(run(args)), indent=2))
