# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native navigation, projection and read-only target previews for viewport notes."""
import re
from time import monotonic

from mathutils import Vector

from mixar.modules.common.i18n import iface_
from . import feedback_outline, feedback_views, overlay, projection

NAVIGATION = {'MIDDLEMOUSE', 'WHEELUPMOUSE', 'WHEELDOWNMOUSE', 'TRACKPADPAN',
              'TRACKPADZOOM', 'MOUSEROTATE', 'MOUSESMARTZOOM', 'NDOF_MOTION'}


def navigate(draft, area, scene):
    space = area.spaces.active
    if space.region_3d.view_perspective == 'CAMERA' and space.lock_camera:
        return False  # Navigating here would transform the user's camera.
    draft.bar.dismiss()
    draft.hover_target = None
    if not draft.retarget:
        draft.drop_empty_tap(scene)
    draft.images.request = None
    overlay.tag_redraw()
    return True


def _project(mark, region, rv):
    world = (mark.get('resolved') or {}).get('point')
    if world:
        point = projection.project_point(region, rv, world)
        if point and 0 <= point[0] < region.width and 0 <= point[1] < region.height:
            return point
    return None


def visible(draft, region, rv):
    """Reproject a point, never flatten a stroke onto an unrelated surface."""
    key = draft.images.current_key(rv)
    for m in draft.marks:
        if m['view'] == key:
            yield m
        elif not draft.stale and m['pin'] not in draft.hidden:
            point = _project(m, region, rv)
            if point:
                yield dict(pin=m['pin'], region=dict(anchor=(point[0]/region.width,
                                                              point[1]/region.height)))


def _occluded(context, draft, region, rv):
    """Bounded to one visibility ray per foreign pin once the camera settles."""
    hidden = set()
    current = draft.images.current_key(rv)
    for mark in draft.marks:
        if mark['view'] == current:
            continue
        xy = _project(mark, region, rv)
        if not xy:
            continue
        origin, direction = projection.ray_from_region(region, rv, xy)
        if origin is None:
            continue
        ok, location, *_ = context.scene.ray_cast(
            context.evaluated_depsgraph_get(), origin, direction, distance=projection.RAYCAST_DISTANCE)
        if ok:
            delta = Vector(mark['resolved']['point']) - location
            if delta.dot(direction) > max(0.0003, abs(rv.view_distance) * 0.0001):
                hidden.add(mark['pin'])
    return hidden


def tick(context, draft, area, region):
    rv = area.spaces.active.region_3d
    views = draft.images
    key = feedback_views.signature(rv)
    if key != views.last_camera:
        views.last_camera, views.changed_at = key, monotonic()
        views.request = views.buffer = None
        draft.hover_target = None
        draft.hidden.clear()
        overlay.tag_redraw()
    elif (views.changed_at and monotonic() - views.changed_at >= .15 and
          not getattr(rv, 'is_navigating', False) and not draft.before and not draft.writing):
        views.changed_at = 0
        draft.hidden = _occluded(context, draft, region, rv)
        if not views.match(key):
            views.request = key
        overlay.tag_redraw()


def title(name):
    if not name:
        return iface_("Position in scene")
    # Display only. Identity and exact names on the wire remain untouched.
    label = re.sub(r'[._-]+', ' ', re.sub(r'\.\d{3}$', '', name)).strip()
    return label[:1].upper() + label[1:] if label else name


def hover(context, draft, area, region, point):
    """Pick on pointer events only. Store plain geometry, never evaluated RNA pointers."""
    now = monotonic()
    if now - draft.hover_time < .035:
        return
    draft.hover_time = now
    previous = draft.hover_target
    draft.hover_target = None
    rv = area.spaces.active.region_3d
    origin, direction = projection.ray_from_region(region, rv, point)
    if origin is not None and not draft.stale and not getattr(rv, 'is_navigating', False):
        graph = context.evaluated_depsgraph_get()
        ok, _, _, _, obj, matrix = context.scene.ray_cast(
            graph, origin, direction, distance=projection.RAYCAST_DISTANCE)
        if ok and obj:
            view = feedback_views.signature(rv)
            key = (view, obj.session_uid, tuple(tuple(row) for row in matrix))
            if previous and previous[0] == key:
                lines = previous[3]
            else:
                try:
                    lines = feedback_outline.lines(obj.evaluated_get(graph), matrix, region, rv)
                except (RuntimeError, ReferenceError, ValueError, AttributeError, TypeError):
                    lines = []
            draft.hover_target = (key, title(obj.name), point, lines)
    if draft.hover_target or previous:
        overlay.tag_redraw()


def draw_target(region, rv, draft, scale, colors):
    if not draft.hover_target or draft.bar.menu or draft.bar.drag or draft.writing or draft.before:
        return
    matrix, name, (x, y), line = draft.hover_target
    if feedback_views.signature(rv) != matrix[0] or draft.stale:
        return
    from . import feedback_draw as ui
    import blf
    if line:
        feedback_outline.draw(line, scale, colors.focus)
    if draft.active and not draft.retarget:
        return
    blf.size(0, round(12*scale))
    name = ui._fit(name, min(180*scale, region.width*.6))
    width = blf.dimensions(0, name)[0] + 20*scale
    x = max(0, min(x+16*scale, region.width-width))
    y = y-36*scale if y > 54*scale else y+16*scale
    ui.rect(x, y, width, 24*scale, colors.toolbar_background)
    ui._text(x+10*scale, y+8*scale, name, colors.toolbar_text)
