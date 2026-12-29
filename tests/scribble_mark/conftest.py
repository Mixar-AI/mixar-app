# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Exercise the actual Feedback modal against minimal window and event doubles."""
import ast
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest


@pytest.fixture
def feedback_modal():
    from mixar.modules.scribble_mark.core import feedback_bar, feedback_navigation, prompt_input
    path = Path(__file__).parents[2] / 'src/scripts/mixar/modules/scribble_mark/ui/operators/feedback_ops.py'
    node = next(n for n in ast.walk(ast.parse(path.read_text()))
                if isinstance(n, ast.FunctionDef) and n.name == '_handle')
    region = NS(x=100, y=20, width=800, height=500)
    area = NS(regions=[], spaces=NS(active=NS(region_3d=NS(view_perspective='PERSP'))))
    scene = NS(session_uid=1, mixie_session_id='s', mixie_chat_input='Build ')
    ctx = NS(window_manager=NS(mixar_feedback_armed=True), scene=scene)
    draft = NS(uid=1, session='s', area=123, region=456, live=True, camera=dict(image_w=800, image_h=500),
               waiting=False, pending='', bar=feedback_bar.Bar(), before=False, writing=False,
               writing_strokes=[], retarget=False, marks=[], prior=[], previous='', save_comment=Mock(),
               drop_empty_tap=Mock(), original=scene.mixie_chat_input, adjust=[], hover_target=None)
    op = NS(ink=NS(drawing=False, extend=Mock(), clear=Mock()), draft=draft,
            talk=NS(handle=Mock(return_value=False)), cancel=Mock(), report=Mock(), _finish=Mock(), _dispatch=Mock())
    overlay = NS(point_in_region=lambda r, x, y: r.x <= x < r.x+r.width and r.y <= y < r.y+r.height,
                 ui_scale=lambda: 1, tag_redraw=Mock(), set_live_strokes=Mock())
    freeze = NS(window_resizing=lambda c: getattr(c.window_manager, 'resizing', False))
    controls = NS(layout=lambda d, a, r, s: feedback_bar.Layout(d, r.width, r.height, s, True))
    ns = dict(overlay=overlay, freeze=freeze, feedback_controls=controls, prompt_input=prompt_input,
              navigation=feedback_navigation,
              feedback=NS(redraw=Mock(), busy=lambda: False),
              freeze_session=NS(resolve=lambda *a: (None, area, region)), island=NS(reveal_draft=Mock()),
              bpy=NS(ops=NS(mixar=NS(feedback_action=Mock()))))
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(path), 'exec'), ns)
    return NS(op=op, ctx=ctx, region=region, handle=lambda e: ns['_handle'](op, ctx, e),
              action=ns['bpy'].ops.mixar.feedback_action, reveal=ns['island'].reveal_draft)
