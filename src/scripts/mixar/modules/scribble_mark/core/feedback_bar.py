# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""One shared layout for painting, input and QA in viewport pixels."""
from typing import NamedTuple


class Item(NamedTuple):
    action: str
    rect: tuple


def contains(rect, point):
    x, y, w, h = rect
    return x <= point[0] < x + w and y <= point[1] < y + h


class Bar:
    def __init__(self):
        self.position = None
        self.drag = None
        self.menu = ''
        self.hover = ''
        self.pressed = ''

    def dismiss(self):
        self.menu = self.hover = self.pressed = ''
        self.drag = None

    def pointer(self, layout, event, point, dispatch):
        """Capture the entire click. In particular, never draw through a popup."""
        kind = event.type
        if kind == 'WINDOW_DEACTIVATE':
            self.dismiss()
            return False
        if kind == 'ESC' and event.value == 'PRESS' and (self.menu or self.drag):
            self.dismiss()
            return True
        if kind not in {'LEFTMOUSE', 'RIGHTMOUSE', 'MOUSEMOVE'}:
            return False
        if self.drag:
            dx, dy = self.drag
            self.position = layout.clamp(point[0]-dx, point[1]-dy)
            if kind == 'LEFTMOUSE' and event.value == 'RELEASE':
                self.drag = None
            return True
        hit = layout.hit(point)
        self.hover = hit
        if kind == 'RIGHTMOUSE':
            self.dismiss()
            return True
        if kind == 'MOUSEMOVE':
            return bool(hit or self.pressed)
        if event.value == 'PRESS':
            if hit == 'GRIP':
                x, y, w, _ = layout.bounds
                self.dismiss()
                self.drag = point[0]-x-w/2, point[1]-y
            elif hit:
                self.pressed = hit
            elif self.menu:
                self.dismiss()
            else:
                return False
            return True
        if event.value == 'RELEASE' and self.pressed:
            clicked = self.pressed == hit
            self.pressed = ''
            if clicked and hit in {'TOOLS', 'COMMENTS'}:
                self.menu = '' if self.menu == hit else hit
            elif clicked and hit != 'PANEL':
                self.dismiss()
                dispatch(hit)
            return True
        return bool(hit)


class Layout:
    def __init__(self, draft, width, height, scale, mic):
        self.width, self.height = width, height
        bar = draft.bar
        controls = [('GRIP', 24)]
        if draft.writing:
            controls += [('CANCEL_INK', 88), ('UNDO', 36), ('WRITE', 132)]
        elif draft.before:
            if draft.prior:
                controls.append(('ADJUST', 120))
            controls.append(('COMPARE', 138))
        else:
            controls += [('DISCARD', 34), ('TOOLS', 112), ('UNDO', 36)]
            if mic:
                controls.append(('VOICE', 36))
            controls += [('COMMENTS', 130), ('SEND', 105)]

        units = sum(w for _, w in controls) + 3 * (len(controls)-1) + 16
        s = self.scale = min(scale, width/(units+16), height/80)
        self.w, self.h = units*s, 50*s
        x, y = self.clamp(*(bar.position or (width/2, 24*s)))
        self.bounds = x-self.w/2, y, self.w, self.h
        self.items = []
        left = self.bounds[0] + 8*s
        for code, w in controls:
            self.items.append(Item(code, (left, y+7*s, w*s, 36*s)))
            left += (w+3)*s
        self.popup = None
        self.rows = []
        if bar.menu and not draft.writing and not draft.before:
            self._popup(draft, bar.menu)

    def clamp(self, cx, y):
        pad = 8*self.scale
        margin = self.w/2 + pad
        return max(margin, min(cx, self.width-margin)), max(
            pad, min(y, self.height-self.h-pad))

    def _popup(self, draft, menu):
        x, y, w, _ = next(item.rect for item in self.items if item.action == menu)
        s = self.scale
        if menu == 'TOOLS':
            codes = ['point', 'move', 'outline', 'keep', 'WRITE']
            if draft.previous:
                codes.append('COMPARE')
            if draft.prior:
                codes.append('RESET' if draft.adjust else 'ADJUST')
            width = 232*s
        else:
            codes = [f'NOTE_{i}' for i in range(len(draft.text))]
            if draft.active:
                codes.append('RETARGET')
            width = 312*s
        _, base, _, h = self.bounds
        above, below = self.height-base-h-16*s, base-16*s
        row = min(34*s, max(above, below) / (len(codes)+.4))
        height = row*(len(codes)+.4)
        bottom = base+h+8*s if height <= above or above >= below else base-height-8*s
        left = min(self.width-width-8*s, max(8*s, x+(w-width)/2))
        if menu == 'COMMENTS':
            # Keep the list next to its button, favouring an edge that leaves
            # the numbered pins visible while reviewing the comments.
            targets = [(u*self.width, v*draft.camera['image_h'])
                       for mark in draft.marks for u, v in (mark['region']['anchor'],)]

            def covered(start):
                return sum(start-14*s < px < start+width+14*s and bottom-14*s < py < bottom+height+14*s
                           for px, py in targets)

            left = min([left, min(self.width-width-8*s, x+w-28*s), max(8*s, x+28*s-width)],
                       key=covered)
        self.popup = left, bottom, width, height
        self.rows = [Item(code, (left+6*s, bottom+height-(i+1.2)*row, width-12*s, row))
                     for i, code in enumerate(codes)]

    def hit(self, point):
        for panel, items in ((self.popup, self.rows), (self.bounds, self.items)):
            if panel and contains(panel, point):
                return next((item.action for item in items if contains(item.rect, point)), 'PANEL')
        return ''
