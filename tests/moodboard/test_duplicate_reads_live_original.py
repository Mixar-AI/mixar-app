# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later

"""Shift+D on the board must not read an original that add() has moved in memory.

Adding to a Blender collection can reallocate it, and every reference taken before points into
freed memory: on a Mac the app hung for good. The list below does the same without a crash: add()
makes all earlier references stale, and touching a stale one fails the test.
"""

import ast
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from mixar.modules.common.i18n import rpt_


class Item:
    """One collection entry seen through a reference that add() can make stale."""

    def __init__(self, owner, data):
        object.__setattr__(self, '_ref', (owner, owner.generation, data))

    def _data(self):
        owner, generation, data = object.__getattribute__(self, '_ref')
        assert generation == owner.generation, 'read through a reference from before add()'
        return data

    def __getattr__(self, name):
        return self._data()[name]

    def __setattr__(self, name, value):
        self._data()[name] = value


class MovingList:
    """A collection that moves on every add()."""

    def __init__(self, *rows):
        self.generation = 0
        self.rows = list(rows)

    def __len__(self):
        return len(self.rows)

    def __getitem__(self, index):
        return Item(self, self.rows[index])

    def __iter__(self):
        return (self[index] for index in range(len(self.rows)))

    def add(self):
        self.generation += 1
        self.rows.append({'annotations': MovingList(), 'points': MovingList()})
        return self[-1]


def image(name, **extra):
    stroke = {'color': [1, 0, 0, 1], 'width': 3.0, 'points': MovingList({'x': 1.0, 'y': 2.0}, {'x': 3.0, 'y': 4.0})}
    return {'image': name, 'position_x': 10.0, 'position_y': 20.0, 'scale': 1.5, 'rotation': 0.25,
            'flip_horizontal': True, 'flip_vertical': False, 'z_order': 4, 'generation_prompt': 'a chair',
            'component_role': '', 'component_source_item_id': '', 'component_source_segment_id': '',
            'component_name': '', 'show_annotations': True, 'annotations': MovingList(stroke),
            'group_index': 2, 'selected': True, **extra}


def textbox(text):
    return {'text': text, 'position_x': 1.0, 'position_y': 2.0, 'font_size': 14, 'text_color': [1, 1, 1, 1],
            'background_color': [0, 0, 0, 1], 'width': 100.0, 'height': 40.0, 'rotation': 0.0, 'z_order': 7,
            'bold': True, 'italic': False, 'align': 'LEFT', 'selected': True}


@pytest.fixture
def duplicate():
    source = Path(__file__).resolve().parents[2] / (
        'src/scripts/mixar/modules/moodboard/ui/operators/transform_ops.py')
    tree = ast.parse(source.read_text())
    tree.body = [node for node in tree.body if isinstance(node, ast.ClassDef)
                 and node.name == 'MIXIE_OT_moodboard_duplicate']
    grab = Mock()
    scope = {'Operator': object, 'rpt_': rpt_, 'tag_mixie_redraw': Mock(), 'stamp_moodboard_item_added': Mock(),
             'get_all_items_to_transform': lambda scene: (range(len(scene.mixie_moodboard_images)),
                                                          range(len(scene.mixie_moodboard_textboxes))),
             'bpy': SimpleNamespace(ops=SimpleNamespace(mixie=SimpleNamespace(moodboard_grab=grab)))}
    exec(compile(tree, str(source), 'exec'), scope)
    op = scope['MIXIE_OT_moodboard_duplicate']()
    op.report = Mock()
    return op, grab


def test_copies_match_their_originals_when_the_lists_move(duplicate):
    op, grab = duplicate
    scene = SimpleNamespace(mixie_moodboard_images=MovingList(image('first'), image('second', position_x=99.0)),
                            mixie_moodboard_textboxes=MovingList(textbox('one'), textbox('two')),
                            mixie_moodboard_frames=[], mixie_moodboard_action_nodes=[])

    assert op.invoke(SimpleNamespace(scene=scene), None) == {'FINISHED'}

    images, texts = scene.mixie_moodboard_images, scene.mixie_moodboard_textboxes
    assert [i.image for i in images] == ['first', 'second', 'first', 'second']
    assert [i.position_x for i in images] == [10.0, 99.0, 10.0, 99.0]
    assert [i.selected for i in images] == [False, False, True, True]
    assert [i.group_index for i in images] == [2, 2, -1, -1]
    assert [[(p.x, p.y) for p in s.points] for s in images[2].annotations] == [[(1.0, 2.0), (3.0, 4.0)]]
    assert [t.text for t in texts] == ['one', 'two', 'one', 'two']
    assert [t.z_order for t in texts] == [7, 7, 8, 8]
    assert [t.selected for t in texts] == [False, False, True, True]
    grab.assert_called_once_with('INVOKE_DEFAULT')
