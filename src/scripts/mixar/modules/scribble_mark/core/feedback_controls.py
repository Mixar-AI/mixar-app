# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Paint Feedback controls using the exact layout consumed by the modal."""
import blf
import bpy

from mixar.modules.common.i18n import iface_, tip_
from mixar.modules.common.notifications.toast_renderer_shapes import draw_circle, draw_rounded_rect as box
from mixar.modules.common.utils.ui_utils import top_header_overlap_px
from mixar.modules.space_mixie_chat.core import voice
from . import feedback_bar, overlay

# Icon paths in logical pixels around the centre, positive y up.
PATHS = {
    'DISCARD': (((-5, -5), (5, 5)), ((-5, 5), (5, -5))),
    'UNDO': (((-3, 8), (-8, 3), (-3, -2)), ((-8, 3), (3, 3), (6, 2), (8, -1),
              (8, -4), (6, -7), (3, -8), (-2, -8))),
    'TOOLS': (((-7, -7), (-6, -2), (4, 8), (8, 4), (-2, -6), (-7, -7)), ((2, 6), (6, 2))),
    'DOWN': (((-4, 2), (0, -2), (4, 2)),),
    'SEND': (((0, -7), (0, 7)), ((-6, 1), (0, 7), (6, 1))),
    'VOICE': (((-7, 1), (-7, -1), (-5, -4), (-3, -5), (3, -5), (5, -4),
               (7, -1), (7, 1)), ((0, -5), (0, -9))),
    'CHECK': (((-6, 0), (-2, -4), (6, 5)),),
}


def layout(draft, area, region, scale):
    return feedback_bar.Layout(draft, region.width, region.height-top_header_overlap_px(area, region),
                               scale, voice.available())


def _icon(code, x, y, s, color):
    if code == 'GRIP':
        for dx in (-2.5, 2.5):
            for dy in (-5, 0, 5):
                draw_circle(x+dx*s, y+dy*s, 1.25*s, color)
        return
    if code == 'VOICE':
        if voice.is_listening():
            box(x-6*s, y-6*s, 12*s, 12*s, 2*s, color)
            return
        box(x-3.5*s, y-2*s, 7*s, 11*s, 3.5*s, color)
    lines = [[(x+dx*s, y+dy*s) for dx, dy in path] for path in PATHS[code]]
    overlay._draw_smoothed(lines, color, 1.65*s)


def _surface(rect, s, colors):
    x, y, w, h = rect
    r = 16*s
    box(x-3*s, y-5*s, w+6*s, h+6*s, r+3*s, (0, 0, 0, .25))
    box(x-s, y-s, w+2*s, h+2*s, r+s, colors.toolbar_border)
    box(x, y, w, h, r, colors.toolbar_background)


def labels(draft):
    whole = draft.text[0] if draft.active else bpy.context.scene.mixie_chat_input
    pins = len(draft.marks) - int(draft.empty_tap(bpy.context.scene))
    count = pins + int(bool(whole.strip()))
    titles = {
        'GRIP': tip_("Drag to move the toolbar"),
        'DISCARD': tip_("Discard feedback"),
        'VOICE': tip_("Stop dictation") if voice.is_listening() else tip_("Dictate a comment"),
        'UNDO': tip_("Undo the last stroke") if draft.writing else tip_("Undo the last mark"),
        'point': iface_("Mark an area"), 'keep': iface_("Keep unchanged"),
        'move': iface_("Move here"), 'outline': iface_("Draw new outline"),
        'WRITE': iface_("Convert writing") if draft.writing else iface_("Handwrite"),
        'CANCEL_INK': iface_("Cancel"), 'RETARGET': iface_("Change target"),
        'COMPARE': iface_("Show current") if draft.before else iface_("Before"),
        'ADJUST': iface_("Adjust again"), 'RESET': iface_("Clear previous targets"),
        'TOOLS': {'point': iface_("Mark"), 'move': iface_("Move"), 'keep': iface_("Keep"),
                  'outline': iface_("Outline")}[draft.mode],
        'COMMENTS': iface_("Comments ({count})").format(count=count) if count else iface_("Comments"),
        'SEND': iface_("Send all") if pins else iface_("Send"),
    }
    if draft.bar.menu == 'COMMENTS':
        from .feedback_draw import label
        for i in range(len(draft.text)):
            titles[f'NOTE_{i}'] = label(draft, i, bpy.context.scene)
    return titles


def _button(code, rect, title, draft, s, colors):
    from .feedback_draw import _fit, _text
    x, y, w, h = rect
    cx, cy = x+w/2, y+h/2
    hot = draft.bar.hover == code
    primary = code == 'SEND' or (draft.before and code == 'COMPARE') or (draft.writing and code == 'WRITE')
    disabled = code == 'UNDO' and not (draft.writing_strokes if draft.writing else draft.marks)
    color = colors.toolbar_text
    if primary:
        box(x, y, w, h, 11*s, colors.toolbar_primary_border)
        fill = colors.toolbar_selected if hot else colors.toolbar_primary
        box(x+s, y+s, w-2*s, h-2*s, 10*s, fill)
        color = colors.text_strong
    elif draft.bar.menu == code or (hot and not disabled):
        box(x, y, w, h, 10*s, colors.control)
    elif code == 'TOOLS':
        box(x, y, w, h, 10*s, colors.panel)
    if code in ('GRIP', 'DISCARD', 'UNDO', 'VOICE'):
        if disabled:
            color = colors.toolbar_muted
        elif code == 'GRIP' and not hot:
            color = colors.text_secondary
        elif code == 'VOICE' and voice.is_listening():
            color = colors.danger
        _icon(code, cx, cy, s, color)
        return
    if code == 'TOOLS':
        _icon(code, x+20*s, cy, s, color)
        _icon('DOWN', x+w-15*s, cy, s, color)
        cx += 4*s
        w -= 58*s
    elif code == 'SEND':
        _icon(code, x+w-18*s, cy, s, color)
        cx -= 10*s
        w -= 28*s
    title = _fit(title, w-10*s)
    _text(cx-blf.dimensions(0, title)[0]/2, cy-5*s, title, color)


def draw(draft, geometry, colors):
    from .feedback_draw import _fit, _text
    s = geometry.scale
    names = labels(draft)
    _surface(geometry.bounds, s, colors)
    blf.size(0, max(1, round(14*s)))
    for code, rect in geometry.items:
        _button(code, rect, names[code], draft, s, colors)
    if geometry.popup:
        _surface(geometry.popup, s, colors)
        for code, (x, y, w, h) in geometry.rows:
            active = code == draft.mode or code == f'NOTE_{draft.active}' and not draft.saved
            if active or draft.bar.hover == code:
                box(x, y, w, h, 8*s, colors.control if active else colors.panel)
            if active:
                _icon('CHECK', x+w-17*s, y+h/2, s, colors.text_strong)
            font = max(1, round(min(14*s, h*.55)))
            blf.size(0, font)
            _text(x+11*s, y+h/2-font*.35, _fit(names[code], w-42*s),
                      colors.text_strong if active else colors.toolbar_text)
    elif draft.bar.hover in ('GRIP', 'DISCARD', 'UNDO', 'VOICE') and not draft.bar.drag:
        title = names[draft.bar.hover]
        x, y, w, h = next(i.rect for i in geometry.items if i.action == draft.bar.hover)
        blf.size(0, max(1, round(12*s)))
        width = blf.dimensions(0, title)[0]+20*s
        left = min(geometry.width-width-4*s, max(4*s, x+(w-width)/2))
        bottom = y+h+16*s if y+h+44*s < geometry.height else y-42*s
        box(left, bottom, width, 26*s, 9*s, colors.toolbar_background)
        _text(left+10*s, bottom+8*s, title, colors.toolbar_text)
