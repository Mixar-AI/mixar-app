# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Scene and WindowManager state for Scribble Marks.

Split by lifetime, which is the whole reason there are two homes:

* **Scene** — the marks themselves, their serial counter, and the name of the
  frozen frame. These belong to the .blend: a mark is a scene noun the agent
  can address turns later, and the vertex groups and cameras it names are
  saved alongside it. Losing them on file reload would make "make it a bit
  taller" unresolvable.
* **WindowManager** — the temporary viewport feedback flag. New feedback
  remains in memory and never creates legacy scene marks.

The structured half of each mark is a JSON string rather than nested
PropertyGroups. The payload shape is versioned and shared with the backend
schema; mirroring it into RNA would give it a second definition to drift
against, and every field move would need a .blend migration.
"""

import bpy
from bpy.props import (
    BoolProperty,
    CollectionProperty,
    IntProperty,
    StringProperty,
)
from bpy.types import PropertyGroup

class MixarScribbleMark(PropertyGroup):
    """One thing the user pointed at."""

    serial: IntProperty(
        name="Serial",
        description="Stable id — also names this mark's vertex group",
        default=0,
    )
    state: StringProperty(
        name="State",
        description="DRAFT until the message carrying it is sent, then SENT",
        default="DRAFT",
    )
    gesture: StringProperty(
        name="Gesture",
        description="How the mark was read: circle, arrow, point, strike, stroke",
        default="",
    )
    view_name: StringProperty(
        name="View Camera",
        description="Camera baked at the moment this mark's frame was frozen",
        default="",
    )
    mark_json: StringProperty(
        name="Mark",
        description="The serialized mark — region, gesture and resolved objects",
        default="",
    )
    view_json: StringProperty(
        name="View",
        description="The serialized frozen frame this mark was drawn on",
        default="",
    )


classes = (MixarScribbleMark,)


def register():
    from bpy.utils import register_class
    for cls in classes:
        register_class(cls)

    # --- saved with the file: marks are addressable scene nouns ---------
    bpy.types.Scene.mixar_marks = CollectionProperty(type=MixarScribbleMark)
    bpy.types.Scene.mixar_mark_serial = IntProperty(
        name="Last Mark Serial",
        description=(
            "Monotonic mark counter. Never reused even after marks are "
            "cleared — an earlier mark's vertex group may still be referenced "
            "in the conversation, and reusing its name would repoint that "
            "reference at different geometry"
        ),
        default=0,
    )
    bpy.types.Scene.mixar_mark_frame_name = StringProperty(
        name="Frozen Frame",
        description="bpy.data.images name of the still the marks were drawn on",
        default="",
    )

    # --- session only: an in-progress gesture, never the saved document --
    bpy.types.WindowManager.mixar_feedback_armed = BoolProperty(
        name="Viewport feedback", default=False, options={'SKIP_SAVE'})


def unregister():
    from bpy.utils import unregister_class

    if hasattr(bpy.types.WindowManager, "mixar_feedback_armed"):
        del bpy.types.WindowManager.mixar_feedback_armed
    for attr in ("mixar_marks", "mixar_mark_serial", "mixar_mark_frame_name"):
        if hasattr(bpy.types.Scene, attr):
            delattr(bpy.types.Scene, attr)

    for cls in reversed(classes):
        unregister_class(cls)
