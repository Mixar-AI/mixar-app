# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

"""One main-thread FIFO for point-in-time captures. No RNA references in a job.

Native jobs can finish out of order. Consume them in capture order so a late
turn cannot truncate its successor. Only immutable paths and detached metadata
cross into the single publication worker. Publish the manifest with a main-
thread compare-and-swap after its slow fsync, never over a newer job/save/load.
"""

from collections import deque
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import dataclass
import os
import time
import uuid

from mixar.config.logging_config import get_logger
from . import journal

logger = get_logger(__name__)
_queue = deque()
_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="snapshot-file")
_epoch = 0
_MAX_PENDING = 8  # Handle bound. Native admission charges outstanding bytes first.


@dataclass
class _Entry:
    ticket: int
    staging: str
    epoch: int
    captured: float
    cost: float
    metadata: dict
    watermark: tuple
    record: dict | None
    publish: object
    future: object = None
    phase: str = "native"
    filed: bool = False
    renewed: float = 0
    destination: str = ""
    point: dict | None = None
    base: dict | None = None
    proposed: dict | None = None
    retired: list | None = None


def invalidate():
    """A file read (even a jump to the same path) or a real user save."""
    global _epoch
    _epoch += 1


def pending_turn():
    return any(job.record is not None for job in _queue)


def discard_turn(session_id, request_id):
    for job in _queue:
        record = job.record
        if (record and record.get("_pending") and record["session_id"] == session_id
                and record["request_id"] == request_id):
            record["_unsent"] = ""
            if job.future is not None:
                job.future.cancel()


def available():
    import bpy
    return "mixar_snapshot_start" in dir(bpy.context.window_manager)


def _ensure_pump():
    import bpy
    if not bpy.app.timers.is_registered(_pump):
        bpy.app.timers.register(_pump, first_interval=0.05, persistent=True)


def resume():
    if _queue:
        _ensure_pump()


def start(staging, *, record=None, publish=None, reasons=()):
    """Return 1 accepted, 0 busy, -1 failed. Called before adding the user bubble."""
    import bpy
    from . import runtime as rt

    turn = record is not None
    _ensure_pump()
    if (_queue and not turn) or len(_queue) >= _MAX_PENDING:
        return 0
    scheduler = rt._state["scheduler"]
    watermark = scheduler.watermark() if scheduler else ()
    started = time.perf_counter()
    metadata = {"original_path": bpy.data.filepath or "",
                "reason": "turn_checkpoint" if turn else ",".join(reasons) or "timer"}
    if rt._state["journal"] is not None:
        metadata.update(scenes=[s.name for s in rt._tab_scenes()], agent_scenes=rt.agent_scenes(),
                        jobs=deepcopy(rt._job_records()))
    handlers = bpy.app.handlers
    if _exit not in handlers.exit_pre:
        handlers.exit_pre.append(handlers.persistent(_exit))
    captured = time.time()
    begin = time.perf_counter()
    ticket = bpy.context.window_manager.mixar_snapshot_start(staging, turn=turn)
    if os.getenv("MIXAR_SNAPSHOT_PROFILE") == "1":
        logger.info(f"[SNAPSHOT] kind={metadata['reason']} ticket={ticket} "
                    f"metadata_ms={(begin-started)*1000:.2f} "
                    f"native_ms={(time.perf_counter()-begin)*1000:.2f}")
    if ticket <= 0:
        return ticket
    _queue.append(_Entry(ticket, staging, _epoch, captured, time.perf_counter() - begin,
                         metadata, watermark, record, publish))
    return 1


def _file(staging, publish, record, directory, seq, fields, destination=""):
    """Only recovery captures refresh paint. Never retire one for a turn."""
    if publish is not None:
        try:
            saved = publish(staging, record)
            return saved, dict(fields, file=saved["path"]) if directory else None
        finally:
            journal._remove(staging)
    # Native success means closed and synced. From here on the staging
    # file itself is a fallback if even stat or rename fails.
    size = os.path.getsize(staging)
    journal.move_file(staging, destination)
    return None, dict(fields, file=destination, bytes=size, seq=seq)


def _stage_manifest(job, jr):
    job.base = deepcopy(jr.data)
    job.proposed = dict(job.base)
    if "seq" in job.point:
        points = job.base["save_points"] + [job.point]
        job.proposed["save_points"] = points[-journal.KEEP_SAVE_POINTS:]
        job.retired = jr.detach_inherited(job.proposed)
    else:
        snaps = [p for p in job.base["snapshots"] if p["file"] != job.point["file"]]
        job.proposed["snapshots"] = (snaps + [job.point])[-journal.KEEP_SNAPSHOTS:]
    job.phase = "manifest"
    job.future = _pool.submit(journal.stage_manifest, jr.dir, job.proposed)


def _discard_files(staging, destination, manifest):
    """Queued behind the move or manifest write on the single file worker."""
    if manifest is not None:
        try:
            tmp = manifest.result()
        except Exception:
            pass  # stage_manifest removes its own failed temporary file.
        else:
            journal._remove(tmp)
    data = journal.read_manifest(os.path.dirname(staging))
    if data is None:
        return  # The durable ownership record cannot be verified.
    named = {p.get("file") for key in ("save_points", "snapshots", "inherited_points")
             for p in data.get(key, ())}
    for path in (staging, destination):
        if path and path not in named:
            journal._remove(path)


def _discard(job, wm):
    if job.phase == "sync":
        return  # Manifest replacement already transferred ownership to the journal.
    if job.phase == "native" and wm.mixar_snapshot_poll(job.ticket, wait=False) != 1:
        return  # finish cancels an unclaimed writer. Only it owns the exclusive path.
    if job.record is not None:
        _pool.submit(journal._remove, job.staging)
        return
    if job.future is not None:
        job.future.cancel()
    _pool.submit(_discard_files, job.staging, job.destination,
                 job.future if job.phase == "manifest" else None)


def _advance(job, wait):
    import bpy
    from . import runtime as rt

    jr = rt._state["journal"] if job.epoch == _epoch else None
    wm = bpy.context.window_manager
    # Send binds synchronously before returning to the event loop. An unbound
    # provisional receipt must never reach the branch-pruning publisher.
    unsent = job.record and "_unsent" in job.record
    if (job.record is None and jr is None) or (unsent and (job.future is None or job.future.cancelled())):
        _discard(job, wm)
        return True
    if job.phase != "native" and time.monotonic() - job.renewed >= 30:
        # Keep later tickets behind this publisher even on slow storage.
        wm.mixar_snapshot_poll(job.ticket, wait=False)
        job.renewed = time.monotonic()
    if job.phase == "native":
        result = wm.mixar_snapshot_poll(job.ticket, wait=wait)
        if result == 0:
            return False
        if result < 0:
            raise OSError("native snapshot failed")
        seq = jr.reserve_sequence() if job.record is None else 0
        if seq:
            job.destination = os.path.join(jr.dir, f"sp-{seq}.mixar")
        fields = dict(job.metadata, at=job.captured, cost_s=round(job.cost, 4))
        job.future = _pool.submit(_file, job.staging, job.publish,
                                  dict(job.record) if job.record is not None else None,
                                  jr.dir if jr else "", seq, fields, job.destination)
        job.renewed = time.monotonic()
        job.phase = "file"
    if not wait and not job.future.done():
        return False
    if job.phase == "file":
        saved, job.point = job.future.result()
        if saved:
            if unsent:  # Publication was already running at refusal.
                from mixar.modules.space_mixie_chat.core.turn_checkpoints import _drop_record
                _drop_record(job.record["session_id"], saved["record"])
                return True
            bound = job.record["request_id"]
            job.record.update(saved["record"])
            job.record.pop("_pending", None)
            if bound and bound != job.record["request_id"]:
                # A late bind during the hash must not be lost.
                from mixar.modules.space_mixie_chat.core.turn_checkpoints import bind_request
                bind_request(job.record, bound)
        if not job.point or jr is None:
            return True
        _stage_manifest(job, jr)
        return False

    if job.phase == "sync":
        job.future.result()
        if jr is None:
            return True
        jr._retire([p for p in job.base["save_points"] if p not in jr.data["save_points"]])
        if "seq" in job.point:
            scheduler = rt._state["scheduler"]
            if scheduler and job.watermark:
                scheduler.record_capture(job.captured, job.cost, job.watermark)
            job.filed = True
            jr.retire_inherited(job.retired)
        return True

    tmp = job.future.result()
    try:
        if jr is None:
            return True
        if job.base != jr.data:
            _stage_manifest(job, jr)
            return False
        journal.replace(tmp, os.path.join(jr.dir, journal.MANIFEST))
        tmp = None
    finally:
        if tmp:
            _pool.submit(journal._remove, tmp)
    # Commit before retiring anything. Never unlink a published file on a
    # subsequent notification/cleanup error.
    jr.data.update(job.proposed)
    job.phase = "sync"
    job.future = _pool.submit(journal.sync_directory, jr.dir)
    return False


def _pump(wait=False):
    import bpy
    from . import runtime as rt

    while _queue:
        job = _queue[0]
        try:
            if not _advance(job, wait):
                if wait:
                    continue
                return 0.05
        except Exception as error:
            logger.warning("Snapshot not filed", exc_info=True)
            try:
                if job.record is not None:
                    if job.record.pop("_pending", None) and not wait:
                        from mixar.modules.space_mixie_chat.core.checkpoint_admission import warn
                        warn()
                elif job.epoch == _epoch and rt._state["scheduler"]:
                    rt._state["scheduler"].record_save(rt._mono(), job.cost, False)
                    rt.telemetry.save_point_write_failed(rt._state["journal"].dir + os.sep if rt._state["journal"] else "",
                                                         str(error), False)
            except Exception:
                logger.warning("Snapshot failure notification failed", exc_info=True)
        _queue.popleft()
        try:
            if job.ticket:
                bpy.context.window_manager.mixar_snapshot_finish(job.ticket, filed=job.filed)
            if not wait and job.record is not None and not pending_turn():
                _refresh_card()
        except Exception:
            logger.warning("Snapshot notification failed", exc_info=True)
    if not wait and _exit in bpy.app.handlers.exit_pre:
        bpy.app.handlers.exit_pre.remove(_exit)
    return None


def _refresh_card():
    """The card mirrors the index only when opened. Unlock a still-open card."""
    import bpy
    wm = bpy.context.window_manager
    if (getattr(wm, "mixie_chat_history_visible", False)
            and wm.mixie_chat_history_mode == "CHECKPOINTS"):
        from mixar.modules.space_mixie_chat.ui.operators.checkpoint_ops import sync_checkpoint_entries
        from mixar.modules.space_mixie_chat.core.checkpoint_timeline import _main_window
        from mixar.modules.space_mixie_chat.core.ui_utils import redraw_chat_areas
        window = _main_window()
        if window:
            with bpy.context.temp_override(window=window):
                sync_checkpoint_entries(bpy.context)
            redraw_chat_areas()


def keep_before_jump(staging, publish, record):
    """A destructive jump cannot yield to further edits between capture and read."""
    import bpy
    wm = bpy.context.window_manager
    ticket = wm.mixar_snapshot_start(staging, turn=True)
    if ticket <= 0:
        return None
    try:
        if wm.mixar_snapshot_poll(ticket, wait=True) != 1:
            return None
        saved, _ = _pool.submit(_file, staging, publish, dict(record), "", 0, {}).result()
        record.update(saved["record"])
        return saved
    finally:
        wm.mixar_snapshot_finish(ticket, filed=False)


def _exit(*_args):
    # Last chance to finish accepted turns while RNA is still live.
    _pump(wait=True)


def drain():
    import bpy
    if _queue:
        _pump(wait=True)
    if _exit in bpy.app.handlers.exit_pre:
        bpy.app.handlers.exit_pre.remove(_exit)
    if bpy.app.timers.is_registered(_pump):
        bpy.app.timers.unregister(_pump)


def schedule(reasons):
    """Return whether the point was accepted. Publication runs through _pump."""
    from mixar.modules.space_mixie_chat.core.checkpoint_admission import waiting
    if waiting():
        return False
    from . import runtime as rt
    jr = rt._state["journal"]
    resume()
    if jr is None or _queue:
        return False
    staging = os.path.join(jr.dir, uuid.uuid4().hex + ".part")
    ticket = start(staging, reasons=reasons)
    if ticket < 0:
        rt._state["scheduler"].record_save(rt._mono(), 0, False)
        rt.telemetry.save_point_write_failed(staging, "", False)
    return ticket > 0


def maintenance(fn, *args, **kwargs):
    _pool.submit(fn, *args, **kwargs)
