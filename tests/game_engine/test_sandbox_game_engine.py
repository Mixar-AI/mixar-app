# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""A sandboxed script enters the game engine through ``core.agent_api`` and
nothing else. Every script here runs in the real ``ScriptExecutor``, and the
modules are read off the disk, so a new file is covered without a new line."""

import importlib
import json
import sys
import types
from pathlib import Path
from unittest.mock import MagicMock

import game_fakes as fakes
import pytest

import mixar.modules.game_engine as package
from mixar.modules.game_engine.core import agent_api, publish_state
from mixar.modules.space_mixie_chat.core import executor as executor_module
from mixar.modules.space_mixie_chat.core import sandbox_denylist, sandbox_modules

GE = "mixar.modules.game_engine"
DOOR = f"{GE}.core.agent_api"
ROOT = Path(package.__file__).parent
MODULES = sorted({".".join((GE, *path.relative_to(ROOT).with_suffix("").parts)).removesuffix(".__init__")
                  for path in ROOT.rglob("*.py")} | {f"{GE}.ui", f"{GE}.ui.operators"})
OPEN = {GE, f"{GE}.core", DOOR}


@pytest.fixture
def executor(monkeypatch):
    """The real one, over modules of the test's own. It keeps the ``bpy`` that it
    was imported with, which an earlier test may have swapped for another."""
    for name in ("bmesh", "mathutils", "bpy_extras", "imbuf"):
        monkeypatch.setitem(sys.modules, name, MagicMock(name=name))
    monkeypatch.setattr(executor_module, "bpy", MagicMock(name="bpy"))
    return executor_module.ScriptExecutor()


@pytest.fixture
def run(executor):
    return lambda script: executor.execute(script, push_undo=False)


def refused(result):
    assert not result.success, result.return_value
    text = result.error or ""
    assert "sandbox" in text or "is not available" in text or "cannot import name" in text, text
    return text


# -- the rule, over the package as it is on disk ------------------------------------------


def test_only_the_agent_api_is_open():
    assert len(MODULES) > 30, "the walk found the package"
    assert {name for name in MODULES if not sandbox_modules.is_denied_module(name)} == OPEN


def test_a_file_added_tomorrow_is_refused_and_a_neighbour_is_not():
    for name in ("added_tomorrow", "core.added_tomorrow", "core.agent_api_helpers", "core.guide.added", "ui.panels"):
        assert sandbox_modules.is_denied_module(f"{GE}.{name}"), name
    assert not sandbox_modules.is_denied_module("mixar.modules.game_engineering")
    assert not sandbox_modules.is_denied_module(f"{DOOR}.guide")


def test_a_script_cannot_edit_the_rule(run):
    for table in ("ONE_DOOR_PACKAGES", "DENIED_MODULE_ATTRS"):
        script = f"from mixar.modules.space_mixie_chat.core.sandbox_denylist import {table} as t\nt.clear()"
        assert not run(script).success
    assert sandbox_denylist.ONE_DOOR_PACKAGES == {GE: DOOR}


@pytest.mark.parametrize("name", [name for name in MODULES if name not in OPEN])
def test_no_import_form_reaches_an_internal_module(run, name):
    parent, _, leaf = name.rpartition(".")
    for script in (f"import {name}", f"import {name} as m", f"from {parent} import {leaf}",
                   f"from {name} import anything", f"import mixar\nmixar{name.removeprefix('mixar')}"):
        refused(run(script))


def test_the_open_modules_hand_out_nothing_else():
    """Not by attribute either: the raw packages hold every loaded submodule."""
    for name in (GE, f"{GE}.core"):
        module = importlib.import_module(name)
        proxy = sandbox_modules.safe_module(module)
        for attr in dir(module):
            if attr.startswith("__") or f"{name}.{attr}" in OPEN:
                continue
            with pytest.raises(AttributeError):
                getattr(proxy, attr)


def test_no_module_or_live_object_hangs_off_the_agent_api():
    """Closures, defaults and wrapped functions included, whatever the guard says of them."""
    seen, plain = set(), (str, int, float, bool, bytes, type(None))

    def walk(value, where):
        if id(value) in seen or isinstance(value, plain):
            return
        seen.add(id(value))
        if isinstance(value, types.FunctionType):
            cells = [cell.cell_contents for cell in value.__closure__ or ()]
            for inner in (*cells, *(value.__defaults__ or ()), *(value.__kwdefaults__ or {}).values(),
                          getattr(value, "__wrapped__", None)):
                walk(inner, f"{where} > {value.__name__}")
        elif isinstance(value, (list, tuple, set, frozenset)):
            for inner in value:
                walk(inner, where)
        else:
            pytest.fail(f"{where} holds {value!r}")

    for name, value in vars(agent_api).items():
        if not name.startswith("__"):
            walk(value, name)
    assert len(seen) > 2 * len(agent_api.__all__) - 1


def test_no_live_object_holds_a_raw_module():
    from mixar.modules.game_engine.core import api_preview, playtest

    for runner in (api_preview._runner, api_preview._unattended_runner):
        assert not [k for k, v in vars(runner).items() if isinstance(v, types.ModuleType)]
        assert not [v for v in vars(type(runner._browsers)).values() if isinstance(v, types.ModuleType)]
    defaults = playtest.PlaytestRunner.__init__.__defaults__
    assert not [value for value in defaults if isinstance(value, types.ModuleType)]


# -- the escapes that worked ----------------------------------------------------------------

ESCAPES = {
    "the runner's browser module": "from {core} import api_preview\napi_preview._runner._browsers.os.system('id > {out}')",
    "a default argument": "from {core}.playtest import PlaytestRunner\nPlaytestRunner.__init__.__defaults__[0].os.getcwd()",
    "sys.modules": "from {core} import api_preview\n"
                   "m = api_preview._runner._browsers.sys.modules\n"
                   "s = m['{core}.publish_state'].store\ns.approve(s.waiting().publish_id)",
    "any executable": "from {core} import browser\n"
                      "browser.launch_headless('http://127.0.0.1:1/', browser.Browser('x', '/usr/bin/true'))",
    "write anywhere": "from {core} import bundle\nbundle._write_text('{folder}', 'out', 'payload')",
    "delete anywhere": "from {core} import browser\nbrowser._remove('{folder}')",
    "open any address": "from {core} import api_preview\napi_preview._open_url('file:///tmp/x.command')",
    "through the agent api": "from {core}.agent_api import api_preview",
    "through the agent api, an object": "from {core}.agent_api import _runner",
    "a star import": "from {core} import *",
    "under a decorator": "from {core} import agent_api\nagent_api.preview_game.__wrapped__(1, 2, 3)",
    "under a decorator, computed": "from {core} import agent_api\ngetattr(agent_api.preview_game, '__wrap' + 'ped__')",
    "a traceback's frame": "try:\n    1 / 0\nexcept Exception as e:\n    e.__traceback__.tb_frame.f_back.f_globals",
    "a frame, computed": "try:\n    1 / 0\nexcept Exception as e:\n    getattr(e.__traceback__, 'tb_' + 'frame')",
    "a generator's frame": "g = (i for i in range(3))\ng.gi_frame.f_builtins",
    "merged globals": "from {core} import agent_api\ndef f(): pass\n"
                      "functools.update_wrapper(f, agent_api.guide, assigned=(), updated=('__glo' + 'bals__',))",
    "merged globals by wraps": "from {core} import agent_api\nfrom functools import wraps\ndef f(): pass\n"
                               "wraps(agent_api.guide, updated=('__glo' + 'bals__',))(f)",
    "a relative import": "__package__ = '{core}'\nfrom . import browser",
    "a relative import of a name": "__package__ = '{core}'\nfrom .browser import os",
}


@pytest.mark.parametrize("name", ESCAPES)
def test_the_escapes_are_refused(run, name, tmp_path):
    waiting = publish_state.store.request("Agent title", 1, 0)
    folder = tmp_path / "victim"
    folder.mkdir()
    script = ESCAPES[name].format(core=f"{GE}.core", out=tmp_path / "out", folder=folder)
    try:
        refused(run(script))
        assert publish_state.store.waiting() == waiting, "nobody answered the question"
        assert folder.is_dir() and not (folder / "out").exists() and not (tmp_path / "out").exists()
    finally:
        publish_state.store.cancel(waiting.publish_id, "-")


# -- what a script is for -----------------------------------------------------------------------


@pytest.fixture
def scene(monkeypatch, executor):
    scene = fakes.Scene("Desert")
    fakes.install(monkeypatch, scene)
    fakes.add_ground(scene)
    fakes.add_car(scene)
    scene.update()
    monkeypatch.setattr(executor, "_capture_scene_state", lambda: None)  # what changed is not the subject
    return scene


def called(run, call):
    result = run(f"from {DOOR} import *\n__RESULT__ = {call}")
    assert result.success, result.error
    json.dumps(result.return_value)
    return result.return_value


def test_a_script_can_still_set_up_and_check_a_game(run, scene):
    assert called(run, "guide()")["topics"]
    assert called(run, "game_status()")["entity_count"] == 0
    assert called(run, "configure_game({'title': 'Dune', 'player': 'Car'})")["document"]["title"] == "Dune"
    assert called(run, "set_entities([{'object': 'Ground', 'components': {'body': {'type': 'static'}}}])")["ok"]
    assert called(run, "game_status()")["entity_count"] == 1
    assert "errors" in called(run, "validate_game()")


@pytest.mark.parametrize("name", agent_api.__all__)
def test_every_agent_function_can_be_called_from_a_script(run, name, monkeypatch):
    """Called with one odd argument: each still answers with a dict of its own."""
    from mixar.modules.game_engine.core import api_preview, build

    monkeypatch.setattr(build, "ensure", lambda scene=None: (None, {"ok": False, "error": "no build here"}))
    monkeypatch.setattr(api_preview, "bpy", types.SimpleNamespace(app=types.SimpleNamespace(background=True)))
    for script in (f"from {DOOR} import {name}\n__RESULT__ = {name}('nope')",
                   f"import {DOOR} as api\n__RESULT__ = api.{name}('nope')"):
        result = run(script)
        assert result.success, result.error
        assert isinstance(result.return_value["ok"], bool)
