# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Verify broadcast estimates without allocating large results."""
import ast
import importlib.util
from pathlib import Path

import numpy as np
import pytest

_core = Path(__file__).parents[1] / 'src/scripts/mixar/modules/space_mixie_chat/core'
_spec = importlib.util.spec_from_file_location('_arrays', _core / "sandbox_arrays.py")
guard = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(guard)


def run(source, **namespace):
    tree = guard.guard_array_expressions(ast.parse(source), namespace)
    exec(compile(tree, "<agent_script>", "exec"), namespace)
    return namespace


def test_batch_axes(monkeypatch):
    monkeypatch.setattr(guard, '_MAX_ELEMENTS', 512)
    start = """import numpy as np
x = np.arange(45).reshape(15,3)
y = -x
t = np.arange(15)
"""
    with pytest.raises(ValueError, match=r"\(15, 15, 3\).*675 values.*tiles"):
        run(start + 'mask = x**2 + y[:, None, :]**2 < t[:, None, None]**2')
    ns = run(start + 'mask = x[:, None, :]**2 + y[:, :, None]**2 < t[:, None, None]**2')
    assert ns["mask"].shape == (15, 3, 3)


@pytest.mark.parametrize("symbol", ["+", "-", "*", "/", "**", "&", "<", ">=", "==", "!="])
def test_large_outer_product_never_enters_operator(symbol):
    class Trap(np.ndarray):
        def __array_ufunc__(self, *args, **kwargs):
            raise AssertionError('attempted allocation')
    x = np.arange(50000).view(Trap)
    with pytest.raises(ValueError, match="2,500,000,000 values"):
        run("import numpy as np\nresult = x[:, None] " + symbol + " x", x=x)


def test_byte_estimate(monkeypatch):
    monkeypatch.setattr(guard, '_MAX_BYTES', 128)
    with pytest.raises(ValueError, match="25 values"):
        run("from numpy import arange\nx=arange(5, dtype=float)\ny=x+x[:,None]")


def test_no_expansion_and_native_errors(monkeypatch):
    monkeypatch.setattr(guard, '_MAX_ELEMENTS', 8)
    ns = run("x=numpy.ones((4,3))\ny=x+x[0]\nz=y>x\nr=y@x.T", numpy=np)
    assert ns["z"].all()
    np.testing.assert_array_equal(ns["r"], np.full((4,4), 6))
    with pytest.raises(ValueError, match="could not be broadcast"):
        run('import numpy\nx=numpy.ones((4,3))+numpy.ones(4)')


def test_control_flow_and_operand_order():
    ns = run("""import numpy
trace = []
def step(x):
    trace.append(x)
    return x
a = step(1) - step(3)
b = step(6) < step(5) < step(7)
s = 'x' + str(a)
""")
    assert ns["trace"] == [1, 3, 6, 5]
    assert (ns["a"], ns["b"], ns["s"]) == (-2, False, 'x-2')


def test_no_numpy_no_rewrite():
    assert guard._CALL not in run('x = "numpy"\ny=x+x')


def test_budget_accounts_for_output_dtype(monkeypatch):
    monkeypatch.setattr(guard, '_MAX_BYTES', 128)
    start = 'import numpy as np\nx = np.ones(5, dtype=np.int16)\n'
    with pytest.raises(ValueError, match="25 values"):
        run(start + 'y=x/x[:,None]')
    assert run(start + 'x=x.astype(float)\ny=x==x[:,None]')["y"].all()
