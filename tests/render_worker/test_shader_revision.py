# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
"""A shader assignment in a private scene need not advance the viewport graph."""
import ast
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from mixar.modules.space_mixie_chat.core import preview_render
from mixar.modules.space_mixie_chat.core.sandbox_transform import track_shader_writes


class ShaderRevision(TestCase):
    def test_reads_and_skipped_writes_reuse_but_partial_edits_advance(self):
        def run(source):
            tree = ast.parse(source)
            ns = {"socket": socket}
            track_shader_writes(tree, ns, preview_render.note_shader_write)
            exec(compile(tree, "<test>", "exec"), ns)

        socket = SimpleNamespace(default_value=[0.1, 0.2, 0.3, 1])
        with patch.object(preview_render, "_revision", 5):
            run("def unused(): socket.default_value = []\nseen = socket.default_value[:]")
            self.assertEqual(preview_render._revision, 5)
            run("socket.default_value[1] += 0.5")
            self.assertEqual(preview_render._revision, 6)
            with self.assertRaises(ValueError):
                run("socket.default_value = 0.6\nsocket.default_value = 0.7\nraise ValueError")
            self.assertEqual(socket.default_value, 0.7)
            self.assertEqual(preview_render._revision, 7)
