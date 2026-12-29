# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""A long expression is one level deeper per term, and it is not an attack.

``1 + 1 + ...`` and ``x.a().b()...`` nest to the left: the FIRST term is the
deepest node. The check of a script must not depend on Python's recursion limit."""

import ast
import sys

import pytest
from test_sandbox_reads import executor, refused, run  # noqa: F401 - fixtures

from mixar.modules.space_mixie_chat.core import sandbox_validator

validate = sandbox_validator.validate_script_ast
LONG = {
    "3,000-term sum": "x = " + " + ".join(["1"] * 3000),
    "3,000-part string": "x = " + " + ".join(["'a'"] * 3000),
    "1,000 chained calls": "x = 'a'" + ".strip()" * 1000,
    "2,000 attributes": "x = a" + ".real" * 2000,
    "1,000 elif": "if a: x = 0\n" + "elif a: x = 1\n" * 1000,
    # As deep as Python's parser goes.
    "200 nested calls": "x = " + "f(" * 200 + "1" + ")" * 200,
    "200 nested parentheses": "x = " + "(" * 200 + "1" + ")" * 200,
    "90 nested lists": "x = " + "[" * 90 + "1" + "]" * 90,
}
# What staging ran, end to end. Its own rewriting passes stop deeper scripts.
RAN = {
    "400-term sum": ("__RESULT__ = " + " + ".join(["1"] * 400), 400),
    "150 chained calls": ("__RESULT__ = ' a '" + ".strip()" * 150, "a"),
    "200 nested calls": ("f = lambda v: v + 1\n__RESULT__ = " + "f(" * 200 + "1" + ")" * 200, 201),
    "200 nested parentheses": ("__RESULT__ = " + "(" * 200 + "1" + ")" * 200, 1),
    "2,000-item list": ("__RESULT__ = len([" + ", ".join(["(1.0, 2.0)"] * 2000) + "])", 2000),
}
# A refused expression, and the words of its refusal.
BLOCKED = {
    "dunder": ("f.__globals__", "access to '__globals__' is blocked"),
    "name": ("bpy.utils.execfile", "'execfile' is blocked"),
    "ops": ("bpy.ops.wm.open_mainfile", "open_mainfile"),
    "ops argument": ("bpy.ops.node.add_node(settings=[])", "settings=...) is blocked"),
    "types": ("bpy.types.WM_OT_context_set_value", "WM_OT_context_set_value"),
    "format": ("'{0.__class__}'", "format string reaches '__class__'"),
    "builtins": ("__builtins__", "using '__builtins__' is blocked"),
}
PLACES = {
    "first term of a sum": "x = {} + " + " + ".join(["1"] * 3000),
    "last term of a sum": "x = " + " + ".join(["1"] * 3000) + " + {}",
    "receiver of a chain": "x = ({})" + ".a()" * 1000,
    "end of a chain": "x = a" + ".a()" * 1000 + ".b({})",
    "inside nested calls": "x = " + "f(" * 150 + "{}" + ")" * 150,
}


@pytest.mark.parametrize("script", LONG.values(), ids=LONG)
def test_what_python_compiles_passes_the_check(script):
    try:
        compile(script, "<test>", "exec")
    except (RecursionError, MemoryError, SyntaxError) as e:
        pytest.skip(f"too deep for this Python: {e}")
    assert validate(script) is None


def test_the_check_needs_no_recursion():
    """Whatever the caller has already used of Python's limit."""
    frames = 0
    frame = sys._getframe()
    while frame:
        frames, frame = frames + 1, frame.f_back
    limit = sys.getrecursionlimit()
    sys.setrecursionlimit(frames + 60)
    try:
        assert validate(LONG["3,000-term sum"]) is None
    finally:
        sys.setrecursionlimit(limit)


@pytest.mark.parametrize("script, value", RAN.values(), ids=RAN)
def test_a_long_script_runs(run, script, value):  # noqa: F811
    result = run(script)
    assert result.success and result.return_value == value, result.error


@pytest.mark.parametrize("place", PLACES.values(), ids=PLACES)
@pytest.mark.parametrize("code, why", BLOCKED.values(), ids=BLOCKED)
def test_a_blocked_name_is_found_at_any_depth(code, why, place):
    message = validate(place.format(code))
    assert message and message.startswith("Script blocked by sandbox:") and why in message


def test_the_executor_refuses_it_too(run):  # noqa: F811
    assert "access to '__globals__' is blocked" in refused(run(PLACES["receiver of a chain"].format("f.__globals__")))


def test_violations_keep_the_order_of_the_script():
    script = "a.__dict__ + b.__code__\nf(c.__self__).__globals__\nfor x in d.__mro__:\n    e.__spec__\ng.__bases__"
    names = [line.split("'")[1] for line in validate(script).splitlines()[1:]]
    assert names == ["__dict__", "__code__", "__globals__", "__self__", "__mro__", "__spec__", "__bases__"]


def test_the_tree_is_taken_apart(monkeypatch):
    """Python frees a nested tree recursively in C, which overflows the stack
    of the app some thousands of levels down: no node may still hold another."""
    nodes = []

    def parse(*args, **kwargs):
        tree = real(*args, **kwargs)
        nodes.extend(ast.walk(tree))
        return tree

    real = ast.parse
    monkeypatch.setattr(sandbox_validator.ast, "parse", parse)
    assert validate("def f(a, *b):\n    return [a.c(d, e=1) for d in b if d]\n") is None
    assert nodes and not [n for n in nodes if vars(n)]
