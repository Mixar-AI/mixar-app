# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Official SDK stdio endpoint combining local UI and existing backend tools."""

import asyncio
import json
import uuid

from mcp import types
from mcp.server import Server
from mcp.server.stdio import stdio_server

from mixar.modules.common.ui_control.core import schema
from . import availability, presentation
from .connector import LOCAL_PREFIXES, Connector, Unconfirmed, instances, signed_in, usable

# Clients put server instructions in the model's system prompt, and Claude Code
# keeps only their first 2,048 characters: core rules first, the full playbook
# is the backend's free mixar_guide tool.
GUIDE = """\
Mixar is an AI-native 3D editor built on Blender. These tools act on the
user's open, signed-in Mixar desktop. Call mixar_guide first, then
mixar_guide(topic) before planning that kind of work (build, generate,
characters, environments, materials, delivery).

Each connection works in one scene tab; every tool and generation result
follows it. Start separate work in a new tab with
mixar_scene_new (never bpy.data.scenes.new); mixar_scenes,
mixar_scene_switch and mixar_scene_close manage tabs;
mixar_projects and mixar_project_open continue a saved project.

1. Inspect: scene_overview, then scene_hierarchy or get_object_details.
2. Build in small steps with execute_bpy_script: one part per script, real
   size in metres, exact names, print what you check.
3. Verify every visible change with render_viewport and inspect_geometry; fix
   problems first and never report what you have not seen.
4. Choose each part's approach by judgement (notes in mixar_guide("generate")):
   scripts, existing assets or AI generation, which usually suits organic
   subjects. Ask when the choice matters and the request does not settle it.
   Splat worlds (world_labs) and videos only when the user wants one.
   enqueue_generation returns at once; check get_all_queue_status later and
   never resubmit a running job.
5. Before modelling props or plants, try search_asset_library and
   list_terrain_assets. Realistic materials: create_layered_material.
6. Deliver with render_scene_image / render_scene_video or export_scene /
   export_asset.

Ask the user when an open choice matters (method, style, scale, detail, a
large credit spend); settle small details yourself.
Native UI tools (mixar_ui_*, if the user allows them) cover what no other
tool does; never use OS-level computer use on Mixar.
Only generation costs Mixar credits (its job price, as does
create_layered_material); everything else is free. After an uncertain outcome, inspect and use
mixar_call_status or mixar_ui_call_status with the same call UUID; never
blindly repeat an edit.
"""
#: For a launcher that hides AI image and video generation (the Claude plugin's,
#: constants.HIDE_MEDIA_ENV). Native renders (render_scene_video) stay.
GUIDE_NO_MEDIA = GUIDE.replace("Splat worlds (world_labs) and videos only", "Splat worlds (world_labs) only")
#: Such a launcher neither lists nor runs the interface tools that act
#: (schema.UI_ACTIONS): a click on Generate would make an image or a video.
NO_MEDIA_UI = ("{name} is not available in this connection: acting on Mixar's interface could start "
               "AI image or video generation. Use Mixar's scene tools; mixar_ui_observe still shows the interface.")
#: Domains of the tools this launcher serves locally (the backend never sees them).
LOCAL_DOMAINS = tuple(dict.fromkeys(schema.DOMAINS.values()))


def ui_index(query="", domain=None, hidden=frozenset()):
    """Compact catalog entries for the local tools (less ``hidden``)."""
    query = query.casefold()
    entries = [{"name": tool["name"], "domain": tool["_meta"]["mixar/domain"],
                "summary": tool["description"].split(". ", 1)[0].rstrip(".") + ".",
                "read_only": tool["annotations"]["readOnlyHint"], "credits": "free."}
               for tool in schema.tools()
               if tool["name"] not in hidden and domain in (None, tool["_meta"]["mixar/domain"])
               and (query in tool["name"].casefold() or query in tool["description"].casefold())]
    return entries


def with_ui_domain(tools):
    """Let mixar_tool_catalog's advertised domain filter name the local domains."""
    for tool in tools:
        domain = tool.get("inputSchema", {}).get("properties", {}).get("domain")
        if tool["name"] == "mixar_tool_catalog" and domain:
            domain["enum"] = [*domain.get("enum", []),
                              *(name for name in LOCAL_DOMAINS if name not in domain.get("enum", []))]
    return tools


def local_result(result, call_id):
    """A free answer the launcher gives itself, shaped like the backend's: the result
    for the model, the call UUID and zero-credit receipt in ``_meta`` alone."""
    usage = {"call_id": call_id, "status": "succeeded", "surface": "local_ui",
             "invocation_credits": 0, "credits_charged": 0}
    # ``usage`` stays as {}: sessions that listed backend tools before it became
    # optional hold an outputSchema that requires it.
    return types.CallToolResult(content=[types.TextContent(type="text", text=json.dumps(result))],
                                structured_content={"result": result, "usage": {}},
                                meta={"mixar/request-id": call_id, "mixar/usage": usage})


def failure(exc, call_id):
    """A refusal, or (``Unconfirmed``) a call that reached Mixar and whose answer
    was lost: only then does the model need the call UUID, to recover it with
    mixar_call_status / mixar_ui_call_status instead of repeating it."""
    payload = {"result": {"error": str(exc)}}
    usage = {"call_id": call_id, "status": "failed", "credits_charged": 0}
    if isinstance(exc, Unconfirmed):
        payload["result"]["note"] = ("No automatic retry occurred. Inspect the current state and check this "
                                     "call's status before repeating any change.")
        payload["usage"] = {"call_id": call_id, "status": "unknown"}
        usage = {"call_id": call_id, "status": "unknown"}
    text = json.dumps(payload)
    payload.setdefault("usage", {})  # required by pre-minimization outputSchemas
    return types.CallToolResult(content=[types.TextContent(type="text", text=text)],
                                structured_content=payload, is_error=True,
                                meta={"mixar/request-id": call_id, "mixar/usage": usage})


def create_server(connector):
    status = {"listed": False, "readiness": "starting"}
    scene_only = getattr(connector, "scene_only", False)
    hide_media = getattr(connector, "hide_media", False)
    guide = GUIDE_NO_MEDIA if hide_media else GUIDE
    if getattr(connector, "operations", False):
        guide = guide.replace("enqueue_generation returns", "Each queue_<job_type> tool returns")
    hidden = frozenset(schema.UI_ACTIONS) if hide_media else frozenset()

    def hidden_tools():
        # Opt-in: shown only once the selected Mixar says UI control is on. No
        # app chosen yet (several open, none open) means not allowed yet.
        if getattr(connector, "health", {}).get("ui_control") is not True:
            return hidden | schema.UI_INPUT
        return hidden

    async def list_tools(ctx, params):
        # Every tool at once (live, or the copy saved while signed in); never wait.
        backend, status["readiness"] = await availability.fetch_tools(connector)
        tools = schema.tools() + (with_ui_domain(backend) if backend is not None else [])
        status["listed"] = backend is not None
        unavailable = hidden_tools()
        tools = presentation.tools_for_client([t for t in tools if t["name"] not in unavailable], presentation.client_name(ctx))
        return types.ListToolsResult(tools=[types.Tool.model_validate(t) for t in tools])

    async def call_tool(ctx, params):
        result = await _call_tool(ctx, params)
        shaped = presentation.for_client(result.model_dump(by_alias=True, exclude_none=True),
                                         presentation.client_name(ctx))
        return types.CallToolResult.model_validate(shaped)

    async def _call_tool(ctx, params):
        call_id = str(uuid.uuid4())
        try:
            call_id = str(uuid.UUID((ctx.meta or {}).get("mixar/request-id", call_id)))
            args = params.arguments or {}
            if scene_only and params.name.startswith(LOCAL_PREFIXES) and params.name not in schema.SCHEMAS:
                raise ValueError("Unknown Mixar scene tool.")
            if params.name in hidden:
                reason = ("Interface actions are unavailable in the Claude scene connection." if scene_only
                          else NO_MEDIA_UI.format(name=params.name))
                raise ValueError(reason)
            if params.name in schema.SCHEMAS:
                schema.validate(params.name, args)
            if params.name == "mixar_tool_quote" and args.get("tool") in schema.SCHEMAS:
                if scene_only and args["tool"] in hidden:
                    raise ValueError("This tool is unavailable in the Claude scene connection.")
                if set(args) != {"tool"}:
                    raise ValueError("Specify only the tool to quote")
                return local_result({"tool": args["tool"], "invocation_credits": 0, "generation_credits": 0,
                                     "total_credits": 0, "generation_billing": "included"}, call_id)
            if params.name == "mixar_ui_context":
                if args.get("instance"):
                    available = await asyncio.to_thread(instances)
                    if args["instance"] not in {r["instance_id"] for r, _ in available}:
                        raise ValueError("Selected Mixar instance is unavailable")
                    await asyncio.to_thread(connector.cancel)
                    with connector.lock:
                        connector.instance, connector.record = args["instance"], None
                        connector.upstream_version = None
                        connector.bound_session = connector.session
                    args = {k: v for k, v in args.items() if k != "instance"}
                elif connector.record is None:
                    available = await asyncio.to_thread(instances)
                    if (len(available) > 1 and usable(available) is None) or (connector.instance and available and
                            connector.instance not in {r["instance_id"] for r, _ in available}):
                        result = {"instances": [{"instance": r["instance_id"], "scene_name": h.get("scene_name"),
                                                 "signed_in": signed_in(h), "connected": bool(h.get("connected"))}
                                                for r, h in available]}
                        return types.CallToolResult(content=[types.TextContent(type="text", text=json.dumps(result))],
                                                    structured_content=result)
                if args.get("session"):
                    _, health = await asyncio.to_thread(connector.attach)
                    if args["session"] != health.get("session_id"):
                        raise ValueError("Select the current Mixar scene session returned by context")
                    connector.bound_session = args["session"]
                    args = {k: v for k, v in args.items() if k != "session"}
            if params.name == "mixar_tool_catalog" and args.get("domain") in LOCAL_DOMAINS:
                # This local-only search does not attach through connector.call.
                if hasattr(connector, "readiness"):
                    await asyncio.to_thread(connector.readiness)
                entries = ui_index(args.get("query", ""), args["domain"], hidden_tools())
                return local_result({"domains": {args["domain"]: len(entries)}, "tools": entries}, call_id)
            connector.client = presentation.client_info(ctx)
            result = await asyncio.to_thread(connector.call, params.name, args, call_id)
            payload = result.get("structuredContent") or {}
            if params.name == "mixar_ui_context" and isinstance(payload.get("result"), dict):
                # Say whether scene work is possible in THIS session, and why not;
                # also when the interface controller itself is still starting.
                readiness, _ = await asyncio.to_thread(connector.readiness)
                if readiness == "ready" and status["readiness"] == "incompatible":
                    readiness = "incompatible"
                payload["result"].update(availability.scene_tools(status["listed"], readiness, connector.health))
                result["content"][0] = {"type": "text", "text": json.dumps(payload)}
            if params.name == "mixar_tool_catalog" and not result.get("isError"):
                payload = result["structuredContent"]["result"]
                if "domains" in payload:
                    entries = ui_index(args.get("query", ""), args.get("domain"), hidden_tools())
                    payload["tools"].extend(entries)
                    for entry in entries:
                        payload["domains"][entry["domain"]] = payload["domains"].get(entry["domain"], 0) + 1
                else:  # An older backend returns full tool definitions.
                    query = args.get("query", "").casefold()
                    unavailable = hidden_tools()
                    payload["tools"].extend(t for t in schema.tools() if t["name"] not in unavailable and (
                        query in t["name"].casefold() or query in t["description"].casefold()))
                result["content"][0] = {"type": "text", "text": json.dumps(payload)}
            return types.CallToolResult.model_validate(result)
        except asyncio.CancelledError:
            await asyncio.shield(asyncio.to_thread(connector.cancel, call_id))
            raise
        except Exception as exc:
            return failure(exc, call_id)

    async def list_resources(ctx, params):
        return types.ListResourcesResult(resources=[types.Resource(uri="mixar://guide", name="Mixar guide",
                                                                   mime_type="text/markdown")])

    async def read_resource(ctx, params):
        if str(params.uri) != "mixar://guide":
            raise ValueError("Unknown Mixar resource")
        return types.ReadResourceResult(contents=[types.TextResourceContents(
            uri=params.uri, mime_type="text/markdown", text=guide)])

    async def list_prompts(ctx, params):
        return types.ListPromptsResult(prompts=[types.Prompt(name="build-and-verify",
            description="Inspect, build with scene tools and native UI, and verify the result.",
            arguments=[types.PromptArgument(name="goal", required=True)])])

    async def get_prompt(ctx, params):
        args = params.arguments or {}
        goal = args.get("goal", "")
        if (params.name != "build-and-verify" or set(args) != {"goal"}
                or not goal.strip() or len(goal) > 8000):
            raise ValueError("Specify build-and-verify with a nonempty goal of at most 8000 characters")
        return types.GetPromptResult(messages=[types.PromptMessage(role="user",
            content=types.TextContent(type="text", text="Complete this task in Mixar: " + goal +
                "\n\n" + guide + "Inspect the scene with Mixar's tools (render_viewport, mixar_ui_observe) before and after editing. "
                "Check tool costs and report credits and any unverified outcomes."))])

    if scene_only:
        # The reviewed playbook is bundled with the plugin. Register only tools.
        return Server("Mixar", version="1", on_list_tools=list_tools, on_call_tool=call_tool)
    return Server("Mixar", version="1", instructions=guide,
                  on_list_tools=list_tools, on_call_tool=call_tool,
                  on_list_resources=list_resources, on_read_resource=read_resource,
                  on_list_prompts=list_prompts, on_get_prompt=get_prompt)


async def run(instance=None, session=None, *, scene_only=False, operations=False):
    connector = Connector(instance, session, scene_only=scene_only, operations=operations)
    server = create_server(connector)
    try:
        async with stdio_server() as (read, write):
            await server.run(read, write, server.create_initialization_options())
    finally:
        for task in list(connector.tasks):
            task.cancel()
        if connector.tasks:
            await asyncio.gather(*connector.tasks, return_exceptions=True)
        await asyncio.to_thread(connector.cancel)
