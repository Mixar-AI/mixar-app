# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later
"""One mask-tool cut-out request, prepared on a worker thread.

The request captures everything on the main thread (the prepared source and
the user's selection); :func:`build_request_payload` draws the red marker and
shapes the ``image_gen`` payload off the main thread. The job itself then runs
through the unified queue (``segment_mask_job``). No ``bpy`` here.
"""

import uuid
from dataclasses import dataclass, field
from typing import Mapping, Optional, Sequence

from . import model_segment

#: Queue-row and toast names per selection kind (translated at display time).
TOOL_MAGIC_SELECT = "Magic Select"
TOOL_BOX = "Box Mask"
TOOL_LASSO = "Lasso Mask"


@dataclass
class SegmentRequest:
    """Everything one cut-out needs, captured on the main thread."""

    source: bytes
    model: str
    image_name: str = ""
    box: Optional[Mapping[str, float]] = None
    points: Optional[Sequence[Mapping[str, float]]] = None
    mask: Optional[bytes] = None
    prompt: str = ""
    idempotency_key: str = field(default_factory=lambda: str(uuid.uuid4()))
    payload: Optional[dict] = field(default=None, repr=False)

    def tool_label(self) -> str:
        if self.mask:
            return TOOL_LASSO
        if self.box:
            return TOOL_BOX
        return TOOL_MAGIC_SELECT


def build_request_payload(request: SegmentRequest) -> dict:
    """The ``image_gen`` payload: the source plus a copy marked in red."""
    marker = model_segment.draw_marker(
        request.source, box=request.box, points=request.points, mask=request.mask,
    )
    return model_segment.segment_payload(request.source, marker, request.prompt)
