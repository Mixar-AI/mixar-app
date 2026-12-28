# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""A script's decorator can use ``functools.wraps``, and it copies four names.

The real one reads and writes any attribute that its caller names. Each script
runs in the real ``ScriptExecutor``."""

import functools

import pytest
from test_sandbox_reads import executor, refused, run  # noqa: F401 - fixtures

F = "from mixar.modules.game_engine.core import agent_api\nf = agent_api.guide\n"
FORMS = {
    "attribute": "import functools\ndef deco(fn):\n    @functools.wraps(fn)\n    def inner(*a):\n        return fn(*a) + 1\n    return inner\n",
    "from-import": "from functools import wraps\ndef deco(fn):\n    @wraps(fn)\n    def inner(*a):\n        return fn(*a) + 1\n    return inner\n",
    "update_wrapper": "def deco(fn):\n    def inner(*a):\n        return fn(*a) + 1\n    return functools.update_wrapper(inner, fn)\n",
    "star": "from functools import *\ndef deco(fn):\n    @wraps(fn)\n    def inner(*a):\n        return fn(*a) + 1\n    return inner\n",
    "keywords": "def deco(fn):\n    def inner(*a):\n        return fn(*a) + 1\n"
                "    return functools.update_wrapper(wrapper=inner, wrapped=fn)\n",
}
# A script-made wrapper that shows whatever is written on it or merged into it.
CATCH = ("d, seen = {}, []\nP = type('P', (), {'__dict__': property(lambda s: d),\n"
         "                      '__setattr__': lambda s, n, v: seen.append((n, v))})\n")
CALLS = {
    "update_wrapper": "functools.update_wrapper(P(), f, {})",
    "wraps": "functools.wraps(f, {})(P())",
}
OPTIONS = {
    "read by assigned": "assigned=('__glo' + 'bals__',)",
    "merged by updated": "updated=('__glo' + 'bals__',)",
    "both": "assigned=(), updated=('__glo' + 'bals__',)",
    "positional": "('__glo' + 'bals__',)",
    "positional, both": "(), ('__glo' + 'bals__',)",
    "the ordinary names": "assigned=functools.WRAPPER_ASSIGNMENTS",
}


@pytest.mark.parametrize("form", FORMS.values(), ids=FORMS)
def test_an_ordinary_decorator_works(run, form):  # noqa: F811
    result = run(form + "@deco\ndef area(w, h):\n    'The area.'\n    return w * h\n"
                 "__RESULT__ = [area(2, 3), area.__name__, area.__qualname__, area.__doc__]")
    assert result.success and result.return_value == [7, "area", "area", "The area."], result.error


def test_a_missing_docstring_and_a_nameless_callable_are_fine(run):  # noqa: F811
    result = run("def plain(): pass\ndef inner():\n    'Mine.'\nfunctools.update_wrapper(inner, plain)\n"
                 "g = functools.wraps(functools.partial(max, 1))(lambda x: x)\n__RESULT__ = [inner.__doc__, g.__name__, g(4)]")
    assert result.success and result.return_value == [None, "<lambda>", 4], result.error


def test_the_rest_of_the_star_import_is_there(run):  # noqa: F811
    result = run("from functools import *\n__RESULT__ = [reduce(lambda a, b: a + b, [1, 2, 3]), partial(max, 1)(5),\n"
                 "               lru_cache(None)(lambda x: x)(2)]")
    assert result.success and result.return_value == [6, 5, 2], result.error
    assert "name 'cached_property' is not defined" in run("from functools import *\ncached_property").error
    assert "cached_property" in functools.__all__, "the app's own list is untouched"


@pytest.mark.parametrize("option", OPTIONS.values(), ids=OPTIONS)
@pytest.mark.parametrize("call", CALLS.values(), ids=CALLS)
def test_a_script_cannot_name_what_is_copied(run, call, option):  # noqa: F811
    assert "takes no assigned= or updated=" in refused(run(F + CATCH + call.format(option)))


@pytest.mark.parametrize("call", CALLS.values(), ids=CALLS)
def test_only_text_is_written_and_nothing_is_merged(run, call):  # noqa: F811
    """``preview_game`` is decorated: its ``__dict__`` holds the function under
    the checks, and the real ``update_wrapper`` merges that into the wrapper's."""
    from mixar.modules.game_engine.core import agent_api

    assert "__wrapped__" in vars(agent_api.preview_game)
    result = run(F + CATCH + "f = agent_api.preview_game\n" + call.format("").replace(", )", ")")
                 + "\n__RESULT__ = [d, sorted([n, type(v).__name__] for n, v in seen)]")
    assert result.success, result.error
    assert result.return_value == [{}, [["__doc__", "str"], ["__module__", "str"], ["__name__", "str"],
                                        ["__qualname__", "str"]]]


def test_a_value_that_is_not_plain_text_is_left_out(run):  # noqa: F811
    result = run(CATCH + "S = type('S', (str,), {})\n"
                 "W = type('W', (), {'__doc__': 5, '__name__': S('x'), '__module__': None})\n"
                 "functools.update_wrapper(P(), W())\n__RESULT__ = [n for n, v in seen]")
    assert result.success and result.return_value == [], result.error


@pytest.mark.parametrize("script", ["functools.wraps(len).func", "functools.wraps(len).keywords",
                                    "g = functools.wraps(len)(lambda: 0)\ng.__wrapped__",
                                    "functools.wraps.__globals__", "getattr(functools.update_wrapper, '__clo' + 'sure__')"])
def test_the_replacement_gives_nothing_of_itself(run, script):  # noqa: F811
    assert not run(script).success


def test_the_wrapped_function_is_not_kept_or_its_attributes():
    from mixar.modules.space_mixie_chat.core.sandbox_modules import safe_module

    def fn():
        "Doc."

    fn.own = 1
    inner = safe_module(functools).wraps(fn)(lambda: 0)
    assert (inner.__name__, inner.__doc__, vars(inner)) == ("fn", "Doc.", {})


# -- a refused import says why -----------------------------------------------------------


@pytest.mark.parametrize("script, reason", [
    ("from functools import cached_property", "functools.cached_property is not available in the sandbox"),
    ("from functools import wraps, cached_property as c", "functools.cached_property is not available in the sandbox"),
    ("from mixar.config.config import add_config", "mixar.config.config.add_config is not available in the sandbox"),
])
def test_a_refused_name_says_why(run, script, reason):  # noqa: F811
    error = refused(run(script))
    assert reason in error and "unknown location" not in error


def test_a_name_that_does_not_exist_is_not_called_refused(run):  # noqa: F811
    result = run("from functools import nope")
    assert "cannot import name 'nope'" in result.error and "sandbox" not in result.error
