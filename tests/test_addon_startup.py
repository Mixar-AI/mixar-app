# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later

"""backend#2356: one add-on that fails while startup loads it must not stop the others.

Runs the real ``_initialize_once`` and ``enable`` from ``addon_utils.py`` with Blender stubbed.
"""

import ast
import importlib
import os
import sys
from contextlib import nullcontext
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

ADDON_UTILS = Path(__file__).resolve().parents[1] / "src/scripts/modules/addon_utils.py"
FUNCTIONS = {"_print_safe", "_enable_at_startup", "_initialize_once", "enable"}


class DeadConsole:
    """stdout or stderr after its terminal or pipe has gone."""

    def write(self, _text):
        raise OSError(5, "Input/output error")

    flush = write


@pytest.fixture
def startup(monkeypatch, tmp_path, capsys):
    tree = ast.parse(ADDON_UTILS.read_text(encoding="utf8"))
    tree.body = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in FUNCTIONS]
    addons = []
    ns = {
        "_ext_base_pkg_idname_with_dot": "bl_ext.",
        "_extensions_incompatible": {},
        "_addons_hidden_core": set(),
        "_preferences": SimpleNamespace(addons=addons),
        "_bpy": SimpleNamespace(app=SimpleNamespace(debug_python=False)),
        "_stale_pending_check_and_remove_once": lambda: None,
        "_initialize_extensions_repos_once": lambda: None,
        "paths": lambda: (),
    }
    exec(compile(tree, str(ADDON_UTILS), "exec"), ns)
    monkeypatch.setitem(sys.modules, "_bpy_restrict_state", SimpleNamespace(RestrictBlend=nullcontext))
    monkeypatch.setitem(sys.modules, "_bpy", SimpleNamespace(
        _bl_owner_id_get=lambda: "", _bl_owner_id_set=lambda _owner: None))
    monkeypatch.syspath_prepend(str(tmp_path))

    def add(name, register="pass", *, core=False, imported=False):
        """An add-on on disk; ``imported``: another add-on already imported it, so ``enable`` reloads it."""
        (tmp_path / f"{name}.py").write_text(
            f"calls = 0\ndef register():\n    global calls\n    calls += 1\n    {register}\ndef unregister(): pass\n")
        # A new file can share a directory timestamp with the last import.
        importlib.invalidate_caches()
        monkeypatch.delitem(sys.modules, name, raising=False)
        if imported:
            __import__(name)
        ns["_addons_hidden_core"].add(name) if core else addons.append(SimpleNamespace(module=name))

    def loaded(name):
        return getattr(sys.modules.get(name), "__addon_enabled__", False)

    yield SimpleNamespace(run=ns["_initialize_once"], enable=ns["enable"], ns=ns, add=add, loaded=loaded,
                          prefs=lambda: [a.module for a in addons], errors=lambda: capsys.readouterr().err)
    for name in [n for n in sys.modules if n.startswith("qa2356_")]:
        del sys.modules[name]


@pytest.mark.parametrize("core", (True, False))
def test_an_unexpected_error_does_not_stop_the_other_addons(startup, monkeypatch, core):
    startup.add("qa2356_a_bad", core=core)
    startup.add("qa2356_b_core", core=True)
    startup.add("qa2356_c_good")
    # `enable` reads `__file__` outside any handler: a module without one makes it raise.
    monkeypatch.setitem(sys.modules, "qa2356_a_bad", bad := ModuleType("qa2356_a_bad"))
    bad.__addon_enabled__ = True

    startup.run()

    assert startup.loaded("qa2356_b_core") and startup.loaded("qa2356_c_good")
    assert not startup.loaded("qa2356_a_bad")
    errors = startup.errors()
    assert "qa2356_a_bad" in errors and "AttributeError" in errors
    assert ("qa2356_a_bad" in startup.prefs()) is not core

    del sys.modules["qa2356_a_bad"]
    assert startup.enable("qa2356_a_bad", refresh_handled=True) and startup.loaded("qa2356_a_bad")


@pytest.mark.parametrize("streams", (("stdout",), ("stdout", "stderr")))
def test_a_dead_console_fails_no_addon(startup, monkeypatch, streams):
    startup.add("qa2356_a_bad", "if calls == 1: raise RuntimeError('real failure')")
    startup.add("qa2356_b_imported", imported=True)
    startup.add("qa2356_c_good")
    with monkeypatch.context() as patch:
        for stream in streams:
            patch.setattr(sys, stream, DeadConsole())
        startup.run()

    assert startup.loaded("qa2356_b_imported") and startup.loaded("qa2356_c_good")
    assert not startup.loaded("qa2356_a_bad") and "qa2356_a_bad" in startup.prefs()
    if "stderr" not in streams:
        assert "real failure" in startup.errors()


def test_unreadable_file_of_an_imported_addon(startup, monkeypatch):
    startup.add("qa2356_a_bad", imported=True)
    startup.add("qa2356_b_good")
    target, getmtime = sys.modules["qa2356_a_bad"].__file__, os.path.getmtime

    def fail(path):
        if path == target:
            raise OSError(5, "metadata unavailable", path)
        return getmtime(path)

    with monkeypatch.context() as patch:
        patch.setattr(os.path, "getmtime", fail)
        startup.run()
        logged, passed_on = startup.errors(), []
        assert startup.enable("qa2356_a_bad", refresh_handled=True, handle_error=passed_on.append) is None
    assert [type(e) for e in passed_on] == [OSError]
    assert startup.loaded("qa2356_b_good") and not startup.loaded("qa2356_a_bad")
    assert "qa2356_a_bad" in logged and "metadata unavailable" in logged

    assert startup.enable("qa2356_a_bad", refresh_handled=True) and startup.loaded("qa2356_a_bad")


@pytest.mark.parametrize("stop", (KeyboardInterrupt, SystemExit))
def test_quitting_is_not_swallowed(startup, stop):
    startup.add("qa2356_a_quit", f"raise {stop.__name__}")
    with pytest.raises(stop):
        startup.run()
