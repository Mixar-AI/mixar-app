# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later

"""Width tiers for the Zen scene toolbar (pure; widths in logical pixels).

The toolbar is three lanes: left (Add Objects, render settings, Feedback), the
centred shading cluster and the right lane (Cinema, playback, Sky Light,
Export). A tier is chosen by summing the lanes' laid-out widths, so the
widest layout that actually fits is always shown; narrower tiers move
controls into native popovers rather than letting the header clip them.
Lane widths are measured at 1x in the running app (layout-time, so the Scene
button counts at its reserved hover width) and include each lane's internal
row gaps; re-measure them when a toolbar control changes width. Scenes are
not on the toolbar: they are the tab rail at the viewport's left edge.
"""

FULL = "FULL"
"""Inline render engine + samples; every right-lane control inline."""
COMPACT = "COMPACT"
"""Render settings collapse into a labelled popover."""
NARROW = "NARROW"
"""Render popover becomes an icon; playback, Sky Light and Export move into
the Scene Controls overflow popover."""
TIGHT = "TIGHT"
"""Cinema Mode also moves into the overflow popover."""
MINIMAL = "MINIMAL"
"""The grid/X-ray chips join the overflow and the shading row shrinks to its
popover, leaving Add Objects, render, shading and overflow."""

_ORDER = (FULL, COMPACT, NARROW, TIGHT, MINIMAL)

LEFT_BASE_PX = 164.0
"""Header inset, Add Objects and the gap before render settings (the retired
Scene button's 85 reserved pixels are gone)."""

RENDER_PX = {FULL: 457.0, COMPACT: 160.0}
"""Inline engine + samples, or the labelled popover; icon-only below."""
RENDER_ICON_PX = 40.0

OBJECT_CONTROLS_PX = {FULL: 140.0, COMPACT: 140.0}
"""The Object Controls restore button, shown while the floating selection
menu is closed; icon-only (below) from NARROW on."""
OBJECT_CONTROLS_ICON_PX = 36.0

FEEDBACK_PX = 100.0
FEEDBACK_ICON_PX = 28.0
"""The Feedback button. Every tier has room for its icon; the label shows
where the tier has room to spare for it."""

CENTER_PX = 165.0
"""Grid, X-ray, the four shading modes and the shading popover."""
CENTER_MINIMAL_PX = 32.0

RIGHT_FULL_PX = 584.0
"""Cinema + playback + Sky Light + Export, with trailing inset."""
RIGHT_NARROW_PX = 312.0
"""Compact playback, Cinema and the overflow popover."""
RIGHT_TIGHT_PX = 124.0
"""Compact playback and the overflow popover."""

MIN_GAP_PX = 14.0
"""Smallest flexible gap kept on each side of the centred cluster."""


def logical_width(pixels, ui_scale, pixel_size=1.0):
    """Header width in logical pixels, 20 to a widget unit.

    Blender rounds the unit to whole pixels, so at scales such as 0.8 a control
    is up to 5% wider than `ui_scale` says.
    """
    unit = int(18.0 * ui_scale + 0.5) + 2.0 * pixel_size
    return pixels * 20.0 / unit


def required_width(tier, *, object_controls=False):
    """Logical header width the lanes of `tier` need, gaps included."""
    left = LEFT_BASE_PX + RENDER_PX.get(tier, RENDER_ICON_PX) + FEEDBACK_ICON_PX
    if object_controls:
        left += OBJECT_CONTROLS_PX.get(tier, OBJECT_CONTROLS_ICON_PX)
    center = CENTER_MINIMAL_PX if tier == MINIMAL else CENTER_PX
    if tier in (FULL, COMPACT):
        right = RIGHT_FULL_PX
    elif tier == NARROW:
        right = RIGHT_NARROW_PX
    else:
        right = RIGHT_TIGHT_PX
    return left + center + right + 2 * MIN_GAP_PX


def tier_for_width(width, *, object_controls=False):
    """The widest tier whose lanes fit in `width`."""
    for tier in _ORDER[:-1]:
        if width >= required_width(tier, object_controls=object_controls):
            return tier
    return MINIMAL


def feedback_label_fits(width, *, object_controls=False):
    """Whether Feedback shows its label; like the other labels, not from NARROW on."""
    tier = tier_for_width(width, object_controls=object_controls)
    need = required_width(tier, object_controls=object_controls) + FEEDBACK_PX - FEEDBACK_ICON_PX
    return not at_most(tier, NARROW) and width >= need


def at_most(tier, limit):
    """True when `tier` is `limit` or narrower."""
    return _ORDER.index(tier) >= _ORDER.index(limit)


def overflow_sections(tier):
    """Controls drawn in the Scene Controls popover for `tier`, in order."""
    if not at_most(tier, NARROW):
        return ()
    sections = []
    if at_most(tier, TIGHT):
        sections.append("CINEMA")
    if at_most(tier, MINIMAL):
        sections.append("GUIDES")
    sections += ["PLAYBACK", "SKY", "EXPORT"]
    return tuple(sections)
