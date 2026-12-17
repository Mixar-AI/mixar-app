# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Check expanding NumPy expressions before the native loop can stall the UI.

A script deadline can interrupt Python at its next checkpoint, but not a
single C loop already allocating and filling an accidental outer product.
Only target elementwise binary syntax. This is not a general memory limit.
"""
import ast
import math
import operator

import numpy as np

_CALL = "_mixar_array_binary"
_OPS = {
    "Add": operator.add, "Sub": operator.sub, "Mult": operator.mul,
    "Div": operator.truediv, "FloorDiv": operator.floordiv, "Mod": operator.mod,
    "Pow": operator.pow, "BitAnd": operator.and_, "BitOr": operator.or_,
    "BitXor": operator.xor, "Lt": operator.lt, "LtE": operator.le,
    "Gt": operator.gt, "GtE": operator.ge, "Eq": operator.eq, "NotEq": operator.ne,
}
_UFUNCS = {
    "Add": np.add, "Sub": np.subtract, "Mult": np.multiply,
    "Div": np.true_divide, "FloorDiv": np.floor_divide, "Mod": np.remainder,
    "Pow": np.power, "BitAnd": np.bitwise_and, "BitOr": np.bitwise_or,
    "BitXor": np.bitwise_xor, "Lt": np.less, "LtE": np.less_equal,
    "Gt": np.greater, "GtE": np.greater_equal, "Eq": np.equal, "NotEq": np.not_equal,
}
# An 8K scalar image still fits. Guard substantial cross-products, not
# same-size image edits or scalar arithmetic, even on existing large meshes.
_MAX_ELEMENTS = 64 * 1024 * 1024
_MAX_BYTES = 256 * 1024 * 1024


def _width(kind, left, right):
    try:
        return _UFUNCS[kind].resolve_dtypes((left.dtype, right.dtype, None))[-1].itemsize
    except (TypeError, ValueError, AttributeError):
        # Older NumPy or custom dispatch. Leave incompatible types to the operator.
        return max(left.itemsize, right.itemsize)


def _binary(kind, left, right):
    if (isinstance(left, np.ndarray) and isinstance(right, np.ndarray)
            and left.ndim and right.ndim and left.shape != right.shape):
        # A full outer product bounds any possible broadcast. Avoid shape
        # calculation on small vectors in tight loops.
        upper = left.size * right.size
        width = max(32, left.itemsize, right.itemsize)
        if upper <= _MAX_ELEMENTS and upper * width <= _MAX_BYTES:
            return _OPS[kind](left, right)
        try:
            shape = np.broadcast_shapes(left.shape, right.shape)
        except ValueError:
            # Incompatible operands cannot allocate a broadcast result.
            # Preserve the native exception and subclass dispatch.
            pass
        else:
            size = math.prod(shape)
            if size > max(left.size, right.size) and (
                    size > _MAX_ELEMENTS or size * _width(kind, left, right) > _MAX_BYTES):
                raise ValueError(
                    f"Array broadcast {left.shape} with {right.shape} would expand to "
                    f"{shape} ({size:,} values). Check singleton axes, keep shared batch "
                    "indices aligned and process smaller tiles."
                )
    return _OPS[kind](left, right)


class _ArrayExpressions(ast.NodeTransformer):
    def _wrap(self, node, op, left, right):
        kind = type(op).__name__
        if (kind not in _OPS or isinstance(left, ast.Constant)
                or isinstance(right, ast.Constant)):
            return node
        check = ast.Call(func=ast.Name(id=_CALL, ctx=ast.Load()),
                         args=[ast.Constant(kind), left, right], keywords=[])
        return ast.copy_location(check, node)

    def visit_BinOp(self, node):
        self.generic_visit(node)
        return self._wrap(node, node.op, node.left, node.right)

    def visit_Compare(self, node):
        self.generic_visit(node)
        # Chained comparisons have short-circuit and single evaluation rules.
        if len(node.ops) != 1:
            return node
        return self._wrap(node, node.ops[0], node.left, node.comparators[0])


def guard_array_expressions(tree, namespace):
    """Install only in scripts that actually refer to NumPy."""
    if not any(
        (isinstance(n, ast.Name) and n.id == "numpy")
        or (isinstance(n, ast.alias) and n.name.split(".")[0] == "numpy")
        or (isinstance(n, ast.ImportFrom) and (n.module or "").split(".")[0] == "numpy")
        for n in ast.walk(tree)
    ):
        return tree
    namespace[_CALL] = _binary
    return ast.fix_missing_locations(_ArrayExpressions().visit(tree))
