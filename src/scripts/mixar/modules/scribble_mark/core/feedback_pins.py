# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pin positions shared by the frozen viewport, click targets and sent image."""
from math import cos, pi, sin


def pins(marks, width, height, scale, top=0):
    """Keep nearby comments separately reachable. Offsets never change the raycast."""
    r = min(13 * scale, width / 2, max(1, (height-top) / 2))
    placed = []
    for mark in marks:
        u, v = mark['region']['anchor']
        x = min(width-r, max(r, u*width))
        y = min(height-top-r, max(r, v*height))
        for dx, dy in _offsets(r):
            cx = min(width-r, max(r, x+dx))
            cy = min(height-top-r, max(r, y+dy))
            if all((cx-a)**2 + (cy-b)**2 >= (2.2*r)**2 for a, b in placed):
                break
        placed.append((cx, cy))
        yield mark['pin'], cx, cy, r


def _offsets(r):
    yield 0, 0
    for distance in (2.4, 4.8, 7.2):
        for i in range(12):
            yield distance*r*cos(i*pi/6), distance*r*sin(i*pi/6)


def at(layout, point):
    for index, x, y, r in layout:
        if (point[0]-x)**2 + (point[1]-y)**2 <= r*r:
            return index
    return None
