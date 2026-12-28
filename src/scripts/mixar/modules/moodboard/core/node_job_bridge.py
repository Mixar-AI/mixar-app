# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Mirror unified queue jobs onto their persistent moodboard action nodes."""

import bpy

from mixar.modules.common.job_queue.core.queue_download import job_scene
from mixar.modules.common.i18n import iface_, rpt_
from mixar.modules.common.job_queue.core.job import JobState, RUNNING_STATES
from .node_graph import action_node_by_id
from .canvas_context import redraw_moodboard_canvases


_STATE_MAP = {
    JobState.PENDING: 'QUEUED',
    JobState.PAUSED_AUTH: 'QUEUED',
    JobState.SUCCESS: 'SUCCESS',
    JobState.FAILED: 'FAILED',
    JobState.CANCELLED: 'CANCELLED',
}

# Redraw pump for the running-node glow (C++ draw_running_glow). 15 fps is
# visually smooth for its slow ~2.9s alpha breathe, and a generation runs for
# minutes — pumping the full canvas repaint at 30 fps doubled the draw cost of
# every generating session for no visible gain. Job-state changes alone only
# repaint on discrete edges, hence the timer.
_PULSE_INTERVAL_S = 1.0 / 15.0


def _redraw_mixie_areas() -> None:
    try:
        redraw_moodboard_canvases()
    except Exception:
        pass


def _any_node_generating() -> bool:
    for scene in bpy.data.scenes:
        for node in getattr(scene, "mixie_moodboard_action_nodes", ()):
            if node.state in {'QUEUED', 'RUNNING'}:
                return True
    return False


def _refresh_progress_text() -> bool:
    """Mirror each generating node's live queue state onto it, for the header.

    The queue already knows everything worth showing -- `substate_text()` yields
    "Queued (#3)", "Processing" or download progress -- so this is a projection,
    not new bookkeeping. Runs on the pulse timer, which is already ticking
    whenever any node is generating and stops when none is; a draw callback must
    never write RNA. Returns whether anything changed, so the tick that clears a
    finished node can still ask for the repaint that shows it.
    """
    import time

    try:
        import bpy
        from mixar.modules.common.job_queue.core.labels import format_elapsed
    except Exception:
        return False

    changed = False
    for scene in bpy.data.scenes:
        for node in getattr(scene, "mixie_moodboard_action_nodes", ()):
            if node.state not in {'QUEUED', 'RUNNING'}:
                # A finished card must not keep a stale clock in its header.
                if node.progress_text:
                    node.progress_text = ""
                    changed = True
                continue
            # Returns the (queue, job) PAIR, not a job: unpacking matters,
            # because a tuple answers getattr for nothing and the resulting
            # empty string looked exactly like "no job running".
            _queue, job = find_active_node_job(node.node_id)
            if job is None:
                continue
            # Same two pieces the queue panel's own row shows, in the same
            # order: the status word, then the running clock. `substate_text()`
            # already yields "Queued (#3)" / "Processing" / download progress.
            try:
                substate = job.substate_text()
            except Exception:
                substate = ""
            if not substate:
                substate = iface_("Queued") if node.state == 'QUEUED' else iface_("Processing")
            parts = [substate]
            created = getattr(job, "created_at", 0.0)
            if created:
                # `created_at` is time.monotonic, matching the queue's own
                # clocks -- never an epoch timestamp. `format_elapsed`, not the
                # compact variant: that one degrades to "2h+" for the 148px
                # agent-bubble pill, and the card has room for the real time.
                parts.append(format_elapsed(time.monotonic() - created))
            text = "  ".join(parts)
            if node.progress_text != text:
                node.progress_text = text
                changed = True
    return changed


def _pulse_tick():
    """Repaint the moodboard while any node generates; self-stop when none do."""
    generating = _any_node_generating()
    # Refreshed BEFORE the self-stop check, so the tick that observes the last
    # node finishing is also the one that clears its header clock -- checking
    # first would stop the timer with a stale time frozen on the card.
    changed = _refresh_progress_text()
    if not generating:
        if changed:
            _redraw_mixie_areas()
        return None
    _redraw_mixie_areas()
    return _PULSE_INTERVAL_S


def ensure_pulse_timer() -> None:
    """Start the glow redraw pump if a node is generating and it isn't already
    running. ``_pulse_tick`` unregisters itself once nothing is generating."""
    try:
        if bpy.app.timers.is_registered(_pulse_tick):
            return
        if _any_node_generating():
            bpy.app.timers.register(_pulse_tick)
    except Exception:
        pass


def sync_graph_jobs(queue) -> None:
    changed = False
    # Undo can clear the card's ID. Give the latest run first claim.
    for job in reversed(queue.snapshot()):
        node_id = str(getattr(job, "graph_node_id", "") or "")
        if not node_id:
            continue
        scene = job_scene(job)
        if scene is None:
            continue
        node = action_node_by_id(scene, node_id)
        if node is None:
            continue
        job_id = str(getattr(job, "backend_job_id", "") or job.id)
        if node.job_id and node.job_id not in (job.id, job_id):
            continue
        if not node.job_id and job.state == JobState.CANCELLED:
            continue
        state = 'RUNNING' if job.state in RUNNING_STATES else _STATE_MAP.get(job.state)
        if state and node.state != state:
            node.state = state
            # A finished generation puts the RESULT back on the card, so the
            # edit surface the user opened to launch it has done its job and is
            # folded away -- otherwise the prompt stays parked over the picture
            # that was just generated, hiding the thing the user was waiting for.
            #
            # SUCCESS only. A FAILED or CANCELLED node keeps its editor open,
            # because adjusting the prompt is exactly where that user is headed
            # next, and its error is drawn over the card either way.
            #
            # This is the state TRANSITION, so it fires once: re-opening the
            # editor on a finished node stays open, the toggle is still the
            # user's from here on.
            if state == 'SUCCESS':
                node.edit_mode = False
            changed = True
        if node.job_id != job_id:
            node.job_id = job_id
            changed = True
        # The card draws this verbatim: a fixed user_message is a msgid (n_), so
        # translate it here; a raw error from the backend is shown as sent.
        user_message = str(getattr(job, "user_message", "") or "")
        error = rpt_(user_message) if user_message else str(getattr(job, "error", "") or "")
        if state == 'FAILED':
            # The node draws one line: the sentence plus the provider's reason.
            from mixar.modules.common.job_queue.core.failure_info import (
                failure_message,
                failure_reason,
            )

            reason = failure_reason(job)
            error = rpt_(failure_message(job)) + (f" — {reason}" if reason else "")
        if node.error != error:
            node.error = error
            changed = True

    if changed:
        _redraw_mixie_areas()
    # A node that just entered QUEUED/RUNNING needs the continuous pump so its
    # glow animates; self-gates and no-ops when nothing is generating.
    ensure_pulse_timer()


def ensure_graph_listener(feature_key: str) -> None:
    from mixar.modules.common.job_queue.core.queue_manager import get_queue

    get_queue(feature_key).add_listener(sync_graph_jobs)


def find_active_node_job(node_id: str):
    """The live queue (queue, job) pair driving *node_id*, or (None, None).

    Looked up by ``graph_node_id`` across every feature queue rather than by
    the node's ``job_id`` — the node's stored id flips from the local queue id
    to the backend id once the submit lands, so it cannot address the queue.
    """
    if not node_id:
        return None, None
    from mixar.modules.common.job_queue.core.queue_manager import (
        ACTIVE_JOB_STATES,
        all_queues,
    )

    for queue in all_queues():
        for job in queue.snapshot():
            if (
                str(getattr(job, "graph_node_id", "") or "") == node_id
                and job.state in ACTIVE_JOB_STATES
            ):
                return queue, job
    return None, None


def cancel_node_job(node_id: str) -> bool:
    """Cancel the queue job a node is waiting on. True when one was cancelled.

    The queue's cancel path notifies listeners, so ``sync_graph_jobs`` mirrors
    the CANCELLED state back onto the node without extra wiring.
    """
    try:
        queue, job = find_active_node_job(node_id)
    except Exception:
        return False
    if queue is None or job is None:
        return False
    queue.cancel(job.id)
    return True
