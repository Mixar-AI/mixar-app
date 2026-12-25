# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Feedback toolbar, numbered pins and the one comment being edited."""
import sys

import bpy
import blf

from mixar.modules.common.i18n import iface_
from mixar.modules.common.notifications.toast_renderer_shapes import draw_circle, draw_rounded_rect
from mixar.modules.common.utils.ui_utils import top_header_overlap_px
from . import feedback, feedback_controls, feedback_navigation as navigation, feedback_pins, feedback_theme, overlay
from ..constants import MARK_HINT_VOICE


def label(draft, index, scene):
    text = scene.mixie_chat_input if index == draft.active else draft.text[index]
    text = ' '.join(text.split())
    if not index:
        return iface_("Whole view") + ("   " + text if text else "")
    if not text:
        text = {'point': iface_("Add a comment"), 'move': iface_("Move here"),
                'outline': iface_("New outline"), 'keep': iface_("Keep unchanged")
                }[draft.notes[index-1]['kind']]
    return f"{index}    {text}"


def rect(x, y, w, h, color):
    draw_rounded_rect(x, y, w, h, 10 * overlay.ui_scale(), color)


def _text(x, y, text, color):
    blf.color(0, *color)
    blf.position(0, x, y, 0)
    blf.draw(0, text)


def _fit(text, width):
    if blf.dimensions(0, text)[0] <= width:
        return text
    low, high = 0, len(text)
    while high - low > 1:
        mid = (low + high) // 2
        test = text[:mid] + "…"
        if blf.dimensions(0, test)[0] <= width:
            low = mid
        else:
            high = mid
    return text[:low] + "…"


def writing_area(draft, scale):
    width, height = draft.camera['image_w'], draft.camera['image_h']
    w, h = min(width * .85, 430 * scale), min(height * .28, 130 * scale)
    u, v = draft.marks[draft.active-1]['region']['anchor'] if draft.active else (.5, .5)
    x = min(width-w, max(0, u*width - w/2))
    y = v*height + 50*scale if v < .45 else v*height - h - 24*scale
    return int(x), int(max(0, min(height-h, y))), int(w), int(h)


def pin_layout(draft, area, region, scale):
    marks = navigation.visible(draft, region, area.spaces.active.region_3d)
    return list(feedback_pins.pins(marks, region.width, region.height, scale,
                                   top_header_overlap_px(area, region)))


def qa_targets(region_ptr, add):
    scene = bpy.context.scene
    draft = feedback.current(scene)
    if not draft or not draft.live or draft.region != region_ptr:
        return
    for area in bpy.context.screen.areas:
        if area.as_pointer() == draft.area:
            for region in area.regions:
                if region.as_pointer() == region_ptr:
                    geometry = feedback_controls.layout(draft, area, region, overlay.ui_scale())
                    names = feedback_controls.labels(draft)
                    for item in geometry.items + geometry.rows:
                        add('feedback_bar', names[item.action], item.action, item.rect)
                    if draft.before or draft.writing or draft.bar.menu:
                        return
                    pins = pin_layout(draft, area, region, overlay.ui_scale())
                    card = editor_rect(draft, area, region, pins, overlay.ui_scale(), geometry.bounds)
                    if card:
                        add('feedback_editor', str(draft.active), str(draft.active), card)
                    for i, x, y, r in pins:
                        add('feedback_pin', str(i), str(i), (x-r, y-r, 2*r, 2*r))
                    return


def _lines(words, width):
    """Wrap the latest text to the card, bounding work even on a large paste."""
    result = []
    for line in words[-256:].split('\n'):
        while line and blf.dimensions(0, line)[0] > width:
            length = max(1, len(_fit(line, width))-1)
            cut = line.rfind(' ', 0, length+1)
            if cut < length // 2 or cut == 0:
                cut = length
            result.append(line[:cut])
            line = line[cut:].lstrip()
        result.append(line)
    if len(result) > 4 or len(words) > 256:
        result = result[-4:]
        result[0] = _fit('…' + result[0], width)
    return result


def _editor_layout(region, top, draft, pins, s, bounds):
    """One rectangle for drawing, clicking and QA."""
    words = bpy.context.scene.mixie_chat_input
    if (not draft.active and not words) or (draft.saved and draft.text[0] == words):
        return
    pad = 12*s
    w = min(region.width - 2*pad, 272*s)
    if w < 100*s:
        return
    blf.size(0, round(14*s))
    lines = _lines(words or iface_("Type a comment…"), w-2*pad-4*s)
    h = (60 + 19*(len(lines)-1))*s
    anchor = next((pin for pin in pins if pin[0] == draft.active), None)
    if anchor:
        _, cx, cy, radius = anchor
        gap = radius + 7*s
        candidates = [(cx+gap, cy-h/2), (cx-gap-w, cy-h/2),
                      (cx-w/2, cy+gap), (cx-w/2, cy-gap-h)]
    else:
        candidates = [(region.width/2-w/2, top-h-46*s)]
    def clamp(point):
        return max(pad, min(region.width-pad-w, point[0])), max(pad, min(top-h-44*s, point[1]))
    def overlaps(point):
        x, y = point
        left, bottom, width, height = bounds
        toolbar = x < left+width and x+w > left and y < bottom+height and y+h > bottom
        return 20*toolbar + sum(10 if i == draft.active else 1 for i, a, b, r in pins
                   if x-r < a < x+w+r and y-r < b < y+h+r)
    x, y = min(map(clamp, candidates), key=overlaps)
    return (x, y, w, h), lines


def editor_rect(draft, area, region, pins, scale, bounds):
    if draft.writing or draft.before or draft.retarget or draft.bar.menu:
        return None
    top = region.height - top_header_overlap_px(area, region)
    layout = _editor_layout(region, top, draft, pins, scale, bounds)
    return layout[0] if layout else None


def _editor(region, top, draft, pins, s, bounds, colors):
    layout = _editor_layout(region, top, draft, pins, s, bounds)
    if not layout:
        return
    (x, y, w, h), lines = layout
    words = bpy.context.scene.mixie_chat_input
    heading = iface_("Whole view")
    if draft.active:
        obj = draft.notes[draft.active-1].get("object")
        heading = navigation.title(obj and obj["name"]) if not draft.stale else iface_("Comment {number}").format(number=draft.active)
    pad = 12*s
    draw_rounded_rect(x-s, y-s, w+2*s, h+2*s, 11*s, colors.toolbar_border)
    rect(x, y, w, h, colors.toolbar_background)
    blf.size(0, round(11*s))
    save = (iface_("Esc to cancel") if draft.empty_tap(bpy.context.scene)
            else iface_("Enter to save · Esc to cancel"))
    available = w-3*pad-blf.dimensions(0, save)[0]
    _text(x+pad, y+h-22*s, _fit(heading, available if available > 62*s else w-2*pad), colors.text_strong)
    if available > 62*s:
        _text(x+w-pad-blf.dimensions(0, save)[0], y+h-22*s, save, colors.text_secondary)
    blf.size(0, round(14*s))
    for offset, line in enumerate(reversed(lines)):
        _text(x+pad, y+(13+19*offset)*s, line, colors.toolbar_text if words else colors.text_secondary)
    caret = blf.dimensions(0, lines[-1])[0] if words else 0
    draw_rounded_rect(x+pad+caret+s, y+10*s, 1.5*s, 17*s, .5*s, colors.text_strong)


def draw(area, region, draft, scale):
    colors = feedback_theme.palette()
    geometry = feedback_controls.layout(draft, area, region, scale)
    saved = draft.saved and draft.text[0] == bpy.context.scene.mixie_chat_input
    if draft.confirm_discard:
        hint = iface_("Press Esc again to discard all feedback")
    elif draft.before:
        hint = iface_("Before · Select Show current to continue")
    elif draft.writing:
        hint = iface_("Write in the box · Enter to convert · Esc to cancel")
    elif draft.retarget:
        hint = iface_("Point to the new target · Esc to cancel")
    elif draft.stale:
        hint = iface_("Scene changed · Sending the picture without live targets")
    elif draft.waiting or draft.pending:
        hint = iface_("Preparing feedback · Esc to cancel")
    else:
        hint = {
            'point': iface_("Tap or circle to add a comment"),
            'move': iface_("Drag from the object to its destination"),
            'outline': iface_("Draw the new silhouette"),
            'keep': iface_("Mark what should stay unchanged"),
        }[draft.mode]
        if not draft.marks and not saved and draft.mode == 'point':
            hint = iface_("Type for the whole view · Click or circle to start a comment")
        if draft.empty_tap(bpy.context.scene):
            hint = iface_("Type a comment or click elsewhere to move the pin")
        if saved:
            hint = (iface_("Saved · Orbit or zoom to mark another angle")
                    if draft.marks else iface_("Saved · Mark an area or send the whole view"))
        if draft.adjust:
            hint = iface_("Using previous targets") + "  ·  " + hint
        shortcut = iface_("⌘ Enter to send") if sys.platform == "darwin" else iface_("Ctrl Enter to send")
        hint = overlay._hint_voice(hint + "  ·  " + MARK_HINT_VOICE + "  ·  " + shortcut)
    top = region.height - top_header_overlap_px(area, region)
    if not draft.before:
        navigation.draw_target(region, area.spaces.active.region_3d, draft, scale, colors)
        pins = pin_layout(draft, area, region, scale)
        if not draft.writing and not draft.retarget and not saved and not draft.bar.menu:
            _editor(region, top, draft, pins, scale, geometry.bounds, colors)
        blf.size(0, round(14 * scale))
        pending = draft.empty_tap(bpy.context.scene)
        for i, x, y, r in pins:
            active = (draft.bar.hover == f'NOTE_{i}' if draft.bar.hover.startswith("NOTE_")
                      else i == draft.active)
            draw_circle(x, y-1.5*scale, r+scale, (0, 0, 0, .35), 36)
            fill, ink = colors.toolbar_background, colors.text_strong
            if active:
                fill, ink = ink, fill
            draw_circle(x, y, r, ink, 36)
            draw_circle(x, y, r-1.5*scale, fill, 36)
            glyph = "+" if pending and i == draft.active else str(i)
            w, h = blf.dimensions(0, glyph)
            _text(x-w/2, y-h/2, glyph, ink)
    if not draft.bar.menu and not draft.bar.drag:
        _hint(region, top, scale, hint, colors)
    feedback_controls.draw(draft, geometry, colors)


def _hint(region, top, scale, hint, colors):
    blf.size(0, round(12 * scale))
    hint = _fit(hint, region.width-36*scale)
    w = blf.dimensions(0, hint)[0]
    y = top-38*scale
    draw_rounded_rect((region.width-w)/2-12*scale, y, w+24*scale, 26*scale, 13*scale, colors.toolbar_background)
    _text((region.width-w)/2, y+8*scale, hint, colors.toolbar_text)
