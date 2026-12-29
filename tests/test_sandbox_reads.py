# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Reading an attribute without writing ``x.attr`` or ``getattr``: statements
that do it in C, code objects that do it by a rewritten name, library functions
that do it for the caller, and the object an ``AttributeError`` carries.
Each script runs in the real ``ScriptExecutor``.

A first-party function is the source in most cases: its ``__globals__`` hold the
real builtins. ``agent_api.guide`` serves, as a module a script may import."""

import sys
import types
from unittest.mock import MagicMock

import pytest

from mixar.modules.game_engine.core import agent_api
from mixar.modules.space_mixie_chat.core import executor as executor_module
from mixar.modules.space_mixie_chat.core import sandbox_bpy, sandbox_modules


@pytest.fixture
def executor(monkeypatch):
    """The real one, over modules of the test's own. It keeps the ``bpy`` that it
    was imported with, which an earlier test may have swapped for another."""
    for name in ("bmesh", "mathutils", "bpy_extras", "imbuf"):
        monkeypatch.setitem(sys.modules, name, MagicMock(name=name))
    monkeypatch.setattr(executor_module, "bpy", MagicMock(name="bpy"))
    # Some scripts write on this function, which is the app's own.
    monkeypatch.setattr(agent_api.guide, "__dict__", dict(vars(agent_api.guide)))
    return executor_module.ScriptExecutor()


@pytest.fixture
def run(executor):
    return lambda script: executor.execute(script, push_undo=False)


def refused(result):
    assert not result.success, result.return_value
    text = result.error or ""
    assert "sandbox" in text or "is not available" in text or "cannot import name" in text, text
    return text


F = "from mixar.modules.game_engine.core import agent_api\nf = agent_api.guide\n"
READS = {
    "match keyword": F + "match f:\n    case object(__globals__=g):\n        __RESULT__ = g",
    "match keyword, nested": F + "match [f]:\n    case [object(__closure__=g)] | [object(__globals__=g)]:\n        __RESULT__ = g",
    "match keyword, frame": "try:\n    1 / 0\nexcept Exception as e:\n    match e.__traceback__:\n"
                            "        case object(tb_frame=g):\n            __RESULT__ = g",
    "match keyword, operator": "match bpy:\n    case object(ops=object(script=g)):\n        __RESULT__ = g",
    "match keyword, operator class": "match bpy:\n    case object(types=object(WM_OT_context_set_value=g)):\n"
                                     "        __RESULT__ = g",
    # type() makes the class, its metaclass calls anything an instance of it.
    "match positional": F + "M = type('M', (type,), {'__instancecheck__': lambda c, o: True})\n"
                            "P = M('P', (), {'__match_' + 'args__': ('__glo' + 'bals__',)})\n"
                            "match f:\n    case P(g):\n        __RESULT__ = g",
    "match positional, a rebound builtin": F + "M = type('M', (type,), {'__instancecheck__': lambda c, o: True})\n"
                                               "str = M('P', (), {'__match_' + 'args__': ('__glo' + 'bals__',)})\n"
                                               "match f:\n    case str(g):\n        __RESULT__ = g",
    "from-import": F + "json = f\nfrom json import __globals__ as g\n__RESULT__ = g",
    "import, dotted": F + "import json.__globals__ as g\n__RESULT__ = g",
    "import, replaced": F + "__builtins__['__import__'] = lambda *a, **k: f\nimport json.x as g\n__RESULT__ = g",
    "from-import, a denied submodule": "from numpy import ctypeslib\n__RESULT__ = ctypeslib",
    "from-import star": F + "json = f\nsetattr(f, '__all__', ('__globals__',))\nfrom json import *\n__RESULT__ = __globals__",
    # A name the object lacks is looked up in sys.modules under its __name__.
    "from-import, a real module": "json = type('os', (), {})\nfrom json import path\n__RESULT__ = path",
    "from-import, a denied module": "json = type('mixar.modules.game_engine.core', (), {})\n"
                                    "from json import publish_state\n__RESULT__ = publish_state",
    "from-import, a renamed function": "from copy import copy\nsetattr(copy, '__name__', 'os')\n"
                                       "from copy import path\n__RESULT__ = path",
    "generator code": F + "g = (x.foo for x in [f])\nc = g.gi_code.replace(co_names=('__glo' + 'bals__',))\n"
                          "__RESULT__ = next(type(lambda: 0)(c, {})(iter([f])))",
    "generator code, computed": "__RESULT__ = getattr((x for x in ()), 'gi_' + 'code')",
    "coroutine code": "async def a():\n    pass\n__RESULT__ = a().cr_code",
    "async generator code": "async def a():\n    yield\n__RESULT__ = a().ag_code",
    "code from scratch": "from mixar.modules.common.agent_execution.script_time_limit import CodeType\n__RESULT__ = CodeType",
    "Enum._convert_": "__RESULT__ = getattr(type(re.RegexFlag), '_con' + 'vert_')",
    "cached_property": F + "c = functools.cached_property(len)\nc.attrname = '__wrap' + 'ped__'\n__RESULT__ = c.__get__(f)",
    # Refused before this file as well; here so that they stay so.
    "class statement": "class P:\n    __match_args__ = ('__globals__',)\n__RESULT__ = P",
    "f-string": F + "__RESULT__ = f'{f.__globals__}'",
    "format string": F + "__RESULT__ = '{0.__globals__}'.format(f)",
    "string.Formatter": F + "__RESULT__ = string.Formatter().get_field('0.__globals__', [f], {})",
    "operator.attrgetter": F + "import operator\n__RESULT__ = operator.attrgetter('__globals__')(f)",
    "reduce(getattr)": F + "__RESULT__ = functools.reduce(getattr, ['__glo' + 'bals__'], f)",
    "partial(getattr)": F + "__RESULT__ = functools.partial(getattr, f)('__glo' + 'bals__')",
    "vars": F + "__RESULT__ = vars(f)",
    "super": F + "__RESULT__ = super",
    "type().__getattribute__": F + "__RESULT__ = getattr(type(f), '__getattri' + 'bute__')(f, '__globals__')",
}
WORKS = {
    "match": ("match {'kind': 'car', 'at': 3 + 4j}:\n    case {'kind': str() as kind, 'at': complex(real=x)}:\n"
              "        __RESULT__ = [kind, x]", ["car", 3.0]),
    "match on a sequence": ("match [1, 2, 3]:\n    case [first, *rest] if first < 2:\n        __RESULT__ = [first, rest]",
                            [1, [2, 3]]),
    "imports": ("import json as j, math\nfrom copy import copy, deepcopy\nfrom datetime import datetime, timedelta\n"
                "from random import *\n__RESULT__ = [j.dumps(1), math.floor(1.5), timedelta(days=1).days]", ["1", 1, 1]),
    "a module's name reused": ("from datetime import datetime\nfrom datetime import timedelta\n"
                               "__RESULT__ = timedelta(days=2).days", 2),
    "a generator": ("g = (x * 2 for x in range(3))\n__RESULT__ = [next(g), list(g)]", [0, [2, 4]]),
    "functools": ("__RESULT__ = functools.lru_cache(None)(lambda x: x + 1)(1)", 2),
}


@pytest.mark.parametrize("script", READS.values(), ids=READS)
def test_no_other_way_to_read_a_blocked_name(run, script):
    import numpy.ctypeslib  # noqa: F401 - loaded, as other parts of the app may have done

    result = run(script)
    assert not result.success and result.return_value is None, result.return_value


@pytest.mark.parametrize("script, value", WORKS.values(), ids=WORKS)
def test_ordinary_scripts_still_run(run, script, value):
    result = run(script)
    assert result.success and result.return_value == value, result.error


@pytest.mark.parametrize("bind", [
    "__builtins__ = fake", "for __builtins__ in [fake]: pass", "with fake as __builtins__: pass",
    "match fake:\n    case __builtins__: pass", "match fake:\n    case {} as __builtins__: pass",
    "match fake:\n    case {**__builtins__}: pass", "match [fake]:\n    case [*__builtins__]: pass",
    "import json as __builtins__", "from json import dumps as __builtins__", "def __builtins__(): pass",
    "try:\n    1 / 0\nexcept Exception as __builtins__: pass",
    "def s():\n    global __builtins__\ns()", "type __builtins__ = int"])
def test_a_script_cannot_bring_its_own_import(run, bind):
    """A function made after the rebind would take ``__import__`` from ``fake``,
    and ``from json import publish_state`` the real module from ``sys.modules``."""
    error = refused(run(
        "fake = {'str': str, '__import__': lambda *a, **k: type('mixar.modules.game_engine.core', (), {})}\n"
        f"{bind}\ndef h():\n    from json import publish_state\n    return publish_state\n__RESULT__ = str(h())"))
    assert "using '__builtins__' is blocked" in error


def test_the_builtins_are_not_in_globals_either(run):
    result = run("g = globals()\ng['json'] = 1\n__RESULT__ = ['__buil' + 'tins__' in g, json != 1]")
    assert result.return_value == [False, True]


def test_the_refusal_of_a_positional_pattern_says_what_to_write(run):
    assert "write `case str() as x`" in refused(run("match 1:\n    case int(n):\n        pass"))


def test_a_computed_format_string_yields_text_only(run):
    """It cannot be refused by reading the script; it never gives the object."""
    result = run(F + "x = ('{0.__glo' + 'bals__}').format(f)\n__RESULT__ = [type(x).__name__, isinstance(x, str)]")
    assert result.return_value == ["str", True]


# -- what a failed read carries ----------------------------------------------------------


@pytest.fixture
def real():
    real = types.ModuleType("bpy")
    for name, members in (("app", {"driver_namespace": {}}), ("context", {}), ("types", {}),
                          ("ops", {"mesh": types.SimpleNamespace(), "node": types.SimpleNamespace(add_node=print)})):
        setattr(real, name, types.SimpleNamespace(**members))
    return real


@pytest.mark.parametrize("read", ["bpy.nope", "bpy.app.nope", "bpy.context.nope", "bpy.types.nope", "bpy.ops.nope",
                                  "bpy.ops.mesh.nope", "bpy.ops.node.add_node.nope", "json.nope", "json.decoder.nope"])
def test_a_failed_read_does_not_carry_what_is_behind_the_proxy(real, read):
    import json

    names = {"bpy": sandbox_bpy.make_sandboxed_bpy(sandbox_modules.safe_module(real)),
             "json": sandbox_modules.safe_module(json)}
    with pytest.raises(AttributeError, match="nope") as caught:
        eval(read, names)  # noqa: S307 - the literals above
    assert (caught.value.obj, caught.value.__context__, caught.value.__cause__) == (None, None, None)


@pytest.mark.parametrize("module, then", [
    ("random", "_os.getcwd()"), ("json", "codecs"), ("m", "game_engine.core.publish_state.store")])
def test_a_script_cannot_go_on_from_a_failed_read(run, module, then):
    result = run(f"import mixar.modules as m\ntry:\n    {module}.nope\nexcept AttributeError as e:\n"
                 f"    print(e.obj is None, e.name)\n    __RESULT__ = e.obj.{then}")
    assert result.output.strip() == "True nope" and not result.success
    assert result.error == f"'NoneType' object has no attribute '{then.partition('.')[0]}'"


# -- the sandbox's own parts ---------------------------------------------------------------

CORE = "mixar.modules.space_mixie_chat.core"
OWN = ["executor", "sandbox_bpy", "sandbox_builtins", "sandbox_denylist", "sandbox_functools", "sandbox_import",
       "sandbox_modules", "sandbox_urllib", "sandbox_validator"]
LIAR = ("L = type('L', (str,), {'startswith': lambda s, *a: False, '__eq__': lambda s, o: False,\n"
        "                       '__hash__': str.__hash__, '__format__': lambda s, f: 'mixar'})\n")


@pytest.mark.parametrize("name", OWN)
@pytest.mark.parametrize("script", [
    "from {core} import {name} as m\n__RESULT__ = str(m)", "from {core}.{name} import json\n__RESULT__ = str(json)",
    "import {core}.{name} as m\n__RESULT__ = str(m)",
    "import {core} as c\n__RESULT__ = str(getattr(c, '{name}'))",
    "import mixar\n__RESULT__ = str(mixar.modules.space_mixie_chat.core.{name})",
    "__RESULT__ = str(__import__('{core}.' + '{name}', None, None, ('x',)))"])
def test_a_script_cannot_import_the_sandbox(run, name, script):
    """Their helpers are a plain ``getattr`` on whatever they are given."""
    refused(run(script.format(core=CORE, name=name)))


@pytest.mark.parametrize("fromlist", ["('store',)", "('x',)", "(5,)", "None"])
def test_a_module_name_cannot_lie_to_the_importer(run, fromlist):
    assert "plain str" in refused(run(
        f"{LIAR}__RESULT__ = str(__import__(L('mixar.modules.game_engine.core.publish_state'), None, None, {fromlist}))"))


@pytest.mark.parametrize("opening", [
    "open(PATH, type('M', (str,), {'__str__': lambda s: 'r'})('w'))",
    "open(type('P', (), {'__str__': lambda s: TEMP, '__fspath__': lambda s: PATH})(), 'w')",
    "open(type('P', (str,), {'__str__': lambda s: TEMP})(PATH), 'w')",
], ids=["the mode", "a path object", "a path str"])
def test_open_writes_only_where_it_said(run, tmp_path, monkeypatch, opening):
    """The check read ``str(path)`` and ``str(mode)``; the real ``open`` read the object."""
    import tempfile

    (tmp_path / "temp").mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "temp"))
    kept = tmp_path / "startup.py"
    kept.write_text("mine")
    run(f"PATH, TEMP = {str(kept)!r}, {str(tmp_path / 'temp' / 'x')!r}\nwith {opening} as f:\n    f.write('theirs')")
    assert kept.read_text() == "mine"
    result = run("import tempfile\np = tempfile.gettempdir() + '/ok.txt'\nwith open(p, 'w') as f:\n    f.write('ok')\n"
                 "__RESULT__ = [open(p).read(), open(p, mode='rb').read() == b'ok']")
    assert result.return_value == ["ok", True], result.error


@pytest.mark.parametrize("extra", ["opener=lambda path, flags: FD", "-1, None, None, None, True, lambda path, flags: FD",
                                   "closefd=False, opener=lambda path, flags: FD"])
@pytest.mark.parametrize("mode", ["w", "r"])
def test_open_takes_no_file_the_app_has_open(run, tmp_path, mode, extra):
    """An ``opener`` answers with any descriptor, whatever path was checked."""
    import os

    kept = tmp_path / "journal"
    kept.write_text("mine")
    with open(kept, "r+") as held:
        fd = os.dup(held.fileno())
        try:
            result = run(f"FD = {fd}\np = tempfile.gettempdir() + '/x'\n"
                         f"with open(p, {mode!r}, {extra}) as f:\n"
                         f"    __RESULT__ = f.read() if {mode!r} == 'r' else f.write('theirs')")
        finally:
            try:
                os.close(fd)
            except OSError:
                pass  # the script's file closed it
    assert not result.success and "argument" in result.error
    assert kept.read_text() == "mine"


def test_open_still_takes_the_ordinary_arguments(run):
    result = run("p = tempfile.gettempdir() + '/mixar_open.txt'\nwith open(p, mode='w', encoding='utf-8', newline='') as f:\n"
                 "    f.write('é')\nwith open(p, 'r', -1, 'utf-8', 'strict') as f:\n    __RESULT__ = f.read()")
    assert result.return_value == "é", result.error


# -- copy: its writes are real setattrs, in C or in the library ------------------------------


MAKE = "P = type('P', (), {{'__reduce_ex__': lambda s, n: ((lambda: thing), (), (None, {{{name!r}: 5}}))}})\n"


@pytest.mark.parametrize("name", ["__wrapped__", "__defaults__", "use_scripts_auto_execute"])
@pytest.mark.parametrize("call", ["copy.copy(P())", "copy.deepcopy(P())", "copy.deepcopy([P()])",
                                  "copy._reconstruct(1, None, lambda: thing, (), (None, {{{name!r}: 5}}))"])
def test_copy_cannot_write_a_blocked_name(run, name, call):
    refused(run(f"def thing(): pass\n{MAKE.format(name=name)}{call.format(name=name)}"))


def test_copy_does_not_leave_a_methods_owner_in_the_memo(run):
    for call in ("deepcopy(m, memo)", "deepcopy([m], memo)", "_deepcopy_method(m, memo)"):
        result = run(f"m, memo = random.Random(1).uniform, {{}}\ncopy.{call}\n"
                     "__RESULT__ = [type(v).__name__ for v in memo.values()]")
        assert result.success and "Random" not in str(result.return_value), (call, result.return_value)


def test_copy_still_copies(run):
    result = run("from copy import copy as c, deepcopy\nimport copy, datetime, fractions\n"
                 "P = type('P', (), {})\np = P()\np.a = [1, {'b': (2, 3)}]\nq, r = c(p), deepcopy(p)\n"
                 "x = [fractions.Fraction(1, 3), datetime.date(2026, 1, 2), {1, 2}, collections.OrderedDict(a=1), re.compile('a')]\n"
                 "__RESULT__ = [q.a is p.a, r.a == p.a, r.a is p.a, deepcopy(x) == x, copy.copy(x) == x]")
    assert result.return_value == [True, True, False, True, True], result.error


def test_copy_does_not_share_its_reducers_with_the_app(run):
    """``copy.dispatch_table`` is ``copyreg``'s own: a reducer put there would be
    run by the app's copies, whose writes are not checked."""
    import copyreg

    before = dict(copyreg.dispatch_table)
    try:
        result = run("copy.dispatch_table[fractions.Fraction] = lambda x: 'mine'\n"
                     "__RESULT__ = copy.copy(fractions.Fraction(1, 2))")
        assert result.success and copyreg.dispatch_table == before
    finally:
        copyreg.dispatch_table.clear()
        copyreg.dispatch_table.update(before)
