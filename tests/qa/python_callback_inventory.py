#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""List GUI timer registrations and handler references for stall review.

Run with standalone Python. Output is TSV, one line per source site. Flags
describe possible work, including calls into helpers defined in the same file.
A site can be a removal or a reference in a dynamic registration table.
Imported callbacks, enclosing decorators and native work require live review.
"""
import ast
from collections import defaultdict
from pathlib import Path
import re


ROOT = Path(__file__).resolve().parents[2] / "src/scripts/mixar"
HANDLER = re.compile(r"(?:depsgraph_update|undo|redo|save|load|frame_change)_(?:pre|post|post_fail)$")
SKIP = {"tests", "testing"}
FLAGS = {
    "objects": {"objects", "selected_objects", "all_objects", "meshes", "materials"},
    "updates": {"updates"},
    "rna": {"scene", "scenes", "active_object", "object", "id_data"},
    "draw": {"tag_redraw", "redraw_chat_areas", "redraw_view3d", "redraw_moodboard_canvases"},
    "file": {"open", "write", "write_bytes", "write_text", "read_bytes", "read_text", "unlink",
             "listdir", "scandir", "glob", "makedirs", "copyfile", "copy2", "rmtree", "save_render",
             "save_as_mainfile", "save_mainfile", "pack", "load", "replace"},
    "blocking": {"wait", "join", "urlopen", "requests", "subprocess", "sleep", "download"},
    "render": {"render", "render_preview", "render_image", "export_object_to_asset_library"},
}


def names(node):
    for child in ast.walk(node):
        if isinstance(child, ast.Name):
            yield child.id
        elif isinstance(child, ast.Attribute):
            yield child.attr


def possible_work(callback, functions):
    pending = {callback.split(".")[-1]}
    if not pending.intersection(functions):
        return "resolve"
    seen, touched = set(), set()
    while pending:
        name = pending.pop()
        seen.add(name)
        for func in functions[name]:
            touched.update(names(func))
        pending.update((touched & functions.keys()) - seen)
    return ",".join(flag for flag, fields in FLAGS.items() if fields & touched) or "-"


def sites(source):
    tree = ast.parse(source)
    functions = defaultdict(list)
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            functions[node.name].append(node)
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr in {"modal_handler_add", "event_timer_add"}:
                yield node.lineno, "modal", node.func.attr, ast.unparse(node)
            if node.func.attr == "register" and "timers" in set(names(node.func)):
                target = node.args[0] if node.args else next(
                    (kw.value for kw in node.keywords if kw.arg == "function"), None)
                name = ast.unparse(target) if target else "?"
                persistent = any(k.arg == "persistent" and ast.unparse(k.value) == "True"
                                 for k in node.keywords)
                yield node.lineno, "persistent" if persistent else "timer", name, possible_work(name, functions)
        if isinstance(node, ast.Attribute) and HANDLER.fullmatch(node.attr):
            yield node.lineno, "handler", node.attr, source.splitlines()[node.lineno - 1].strip()
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and HANDLER.fullmatch(node.value):
            yield node.lineno, "dynamic", node.value, source.splitlines()[node.lineno - 1].strip()


def write_sites(source):
    """Conservative field-write candidates, including aliases and user actions.

    Never execute imported modules. Indirect helpers, descriptors and native
    setters require runtime inspection. A candidate is not proof of a write.
    """
    tree = ast.parse(source)
    for func in ast.walk(tree):
        if not isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for node in ast.walk(func):
            if isinstance(node, (ast.Attribute, ast.Subscript)) and isinstance(node.ctx, (ast.Store, ast.Del)):
                target = ast.unparse(node)
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "setattr":
                target = ", ".join(ast.unparse(a) for a in node.args[:2])
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in {
                    "add", "remove", "clear", "move", "update_tag", "keyframe_insert"}:
                target = ast.unparse(node.func)
            else:
                continue
            if target.startswith(("self.", "wm.", "window_manager.", "cls.")):
                continue
            yield node.lineno, "write", func.name, target


def inventory(writes=False):
    for path in sorted(ROOT.rglob("*.py")):
        if SKIP.intersection(path.parts) or path.stem.startswith(tuple(SKIP)):
            continue
        for line, kind, callback, detail in sorted((write_sites if writes else sites)(path.read_text(encoding="utf-8"))):
            yield f"{path.relative_to(ROOT)}:{line}", kind, callback.replace("\n", " "), detail


if __name__ == "__main__":
    print("site", "kind", "callback", "review", sep="\t")
    import sys
    for row in inventory("--writes" in sys.argv):
        print(*row, sep="\t")
