# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
import ast
import math
from unittest import TestCase

from mixar.modules.space_mixie_chat.core.sandbox_import import make_restricted_import
from mixar.modules.space_mixie_chat.core.sandbox_modules import safe_module
from mixar.modules.space_mixie_chat.core.sandbox_transform import expand_math_imports


class MathImports(TestCase):
    def test_projection_with_restricted_module(self):
        tree = ast.parse("sin = 9\nfrom math import *\nresult = sin(pi / 2), pow(2, 3)\nsin = 12")
        expand_math_imports(tree)
        ns = {"math": safe_module(math)}
        ns["__builtins__"] = {"__import__": make_restricted_import(ns)}
        exec(compile(tree, "<projection>", "exec"), ns)
        self.assertEqual(ns["result"], (1.0, 8.0))
        self.assertIs(type(ns["result"][1]), float)
        self.assertEqual(ns["sin"], 12)
        self.assertEqual({a.name for a in tree.body[1].names},
                         {k for k in dir(math) if not k.startswith("_")})
        self.assertTrue(all(a.lineno == 2 for a in tree.body[1].names))

    def test_other_imports_and_invalid_local_star_unchanged(self):
        tree = ast.parse("from math import cos as x\nfrom .math import *\nfrom bpy import *\n"
                         "from mathutils import *\ndef f():\n    from math import *")
        before = ast.dump(tree)
        expand_math_imports(tree)
        self.assertEqual(ast.dump(tree), before)
        with self.assertRaises(SyntaxError):
            compile(tree, "<invalid>", "exec")
