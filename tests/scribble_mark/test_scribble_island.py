# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
"""Sketch minimizes once; leaving an unsent sketch reveals its preview."""
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

from mixar.modules.scribble_mark.core import island, marks
from mixar.modules.space_mixie_chat.core import scribble


def test_only_a_successful_freeze_minimizes_the_island():
    from pathlib import Path
    path = Path(__file__).parents[2] / 'src/scripts/mixar/modules/scribble_mark/ui/operators/feedback_ops.py'
    src = path.read_text()
    invoke = src[src.index("    def invoke"):src.index("    def _finish")]
    assert invoke.count('island.minimize()') == 1
    assert invoke.index('wm.modal_handler_add(self)') < invoke.rindex("return {'CANCELLED'}") < invoke.index('island.minimize()')


def test_minimizing_commits_the_existing_composer_edit_first(monkeypatch):
    release = Mock()
    monkeypatch.setattr(scribble, 'release_composer', release)
    minimize = Mock(side_effect=lambda: release.assert_called_once())
    monkeypatch.setattr(island.bpy.ops.mixar, 'bubble_minimise', minimize)
    island.minimize()
    minimize.assert_called_once()


@pytest.mark.parametrize('text,drafts,expected', [('', 0, False), ('typed', 0, True),
                                                ('', 1, True), ('typed', 1, True)])
def test_reveal_unsent_text_or_sketch_but_not_a_completed_send(monkeypatch, text, drafts, expected):
    monkeypatch.setattr(marks, 'count', lambda *a, **kw: drafts)
    restore = Mock()
    monkeypatch.setattr(island.bpy.ops.mixar, 'bubble_restore', restore)
    island.reveal_draft(NS(scene=NS(mixie_chat_input=text)))
    assert restore.call_count == int(expected)
