# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The one writer of the ``wm.mixar_agent_cards`` mirror.

The chat's ``todo`` slot carries the running turn's task list — the same list
the orchestrator fans out to parallel agents (``emit_todo`` in the backend,
one entry per ``Task``). ``slot_processor._apply_todo_slot`` hands it here and
this module projects it onto the WindowManager mirror the C++ Parallel Agents
panel draws from.

Membership changes rebuild the collection. Streaming changes patch only the
fields that changed. These fields have no RNA update callbacks. PropertyGroup
uses the same ID properties for subscripts and attributes (rna_ID.cc), so
local writes plus an EXECUTE repaint avoid a global NC_WINDOW broadcast.

Timings are monotonic-clock readings, not wall clock, so the elapsed figure on
a card cannot jump when the system clock is adjusted. They are stamped on
transitions here (the backend streams status, not timing) and carried across a
membership rebuild so a card that survives keeps its clock.
"""

from __future__ import annotations

import re
import time
from typing import Any, Iterable, Optional

import bpy

from mixar.config.logging_config import get_logger
from mixar.modules.common.i18n import iface_

from ..constants import (
    AGENT_NAME_MAXLEN,
    DONE_CARD_DWELL_S,
    DONE_CARD_EXIT_S,
    AGENT_NAME_TARGET_CHARS,
    AGENT_TASK_ID_MAXLEN,
    AGENT_TASK_MAXLEN,
    MIN_CARDS_FOR_PANEL,
)
from . import card_sessions as sessions
from .card_sessions import _sessions, project_foreground  # noqa: F401 — re-exported

logger = get_logger(__name__)

#: Chat todo status -> card status. The chat vocabulary is the backend's
#: ``_TODO_STATUS`` after ``SlotTransformer._map_status`` ("completed" -> "done").
_STATUS_FROM_TODO = {
    'PENDING': 'PENDING',
    'IN_PROGRESS': 'RUNNING',
    'DONE': 'DONE',
    'FAILED': 'FAILED',
}

_TERMINAL = frozenset({'DONE', 'FAILED'})

#: Per-tab dismissal memory and stored task lists live in `card_sessions`.


#: Words kept upper-case when an identifier-shaped label is humanized.
_ACRONYMS = frozenset({
    "2d", "3d", "ai", "bg", "cg", "cpu", "fps", "fx", "gpu", "hdr", "hdri", "hud",
    "id", "ik", "led", "lod", "npc", "pbr", "pc", "rgb", "tv", "ui", "uv", "vfx", "vr",
})

_SEPARATORS = re.compile(r"[_\-]+")
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")


def humanize_label(label: str) -> str:
    """``gaming_pc`` -> ``Gaming PC``; a label that is already prose is unchanged.

    The main agent names its agents with identifiers, and a card is read by
    people. Current backends already send the prose form; this keeps an older
    backend's raw ``task_name`` from reaching the card.
    """
    text = (label or "").strip()
    if not text or any(ch.isspace() for ch in text):
        return text
    if not _SEPARATORS.search(text) and not _CAMEL.search(text):
        return text[:1].upper() + text[1:]
    words = [w for part in _SEPARATORS.split(text) for w in _CAMEL.split(part) if w]
    out = []
    for i, word in enumerate(words):
        low = word.lower()
        if low in _ACRONYMS:
            out.append(low.upper())
        elif word.isupper() and len(word) > 1:
            out.append(word)
        else:
            out.append(low.capitalize() if i == 0 else low)
    return " ".join(out)


def derive_agent_name(task_label: str) -> str:
    """A short display name for the agent that owns ``task_label``.

    The backend's todo label is already the task's human-readable head (a
    sentence like "Build the back window left."), so the name is that sentence
    without its terminal punctuation, elided on a word boundary when long.
    Deriving it here keeps naming a client display concern — the wire contract
    is unchanged.
    """
    label = humanize_label(task_label)
    if not label:
        return iface_("Agent")
    label = label.rstrip(" .!?:;,")
    if len(label) <= AGENT_NAME_TARGET_CHARS:
        return label[:AGENT_NAME_MAXLEN]
    head = label[:AGENT_NAME_TARGET_CHARS]
    cut = head.rfind(" ")
    if cut >= AGENT_NAME_TARGET_CHARS // 2:
        head = head[:cut]
    return (head.rstrip(" .!?:;,") + "…")[:AGENT_NAME_MAXLEN]


def _normalize(todo_items: Iterable[Any]) -> list[dict]:
    """Chat todo items (PropertyGroup rows or plain dicts) -> card records."""
    out: list[dict] = []
    for idx, item in enumerate(todo_items or ()):
        if isinstance(item, dict):
            raw_id = item.get("id") or item.get("item_id") or ""
            text = item.get("text") or item.get("task") or ""
            status = item.get("status") or "PENDING"
        else:
            raw_id = getattr(item, "item_id", "") or ""
            text = getattr(item, "text", "") or ""
            status = getattr(item, "status", "PENDING") or "PENDING"
        task_id = (str(raw_id) or f"idx:{idx}")[:AGENT_TASK_ID_MAXLEN]
        text = str(text)[:AGENT_TASK_MAXLEN]
        out.append({
            "task_id": task_id,
            "name": derive_agent_name(text),
            "task": text,
            "status": _STATUS_FROM_TODO.get(str(status).upper(), 'PENDING'),
        })
    return out


def _revive(mem: sessions.TabMemory, task_id: str) -> None:
    """A dismissed id is working again: forget the dismissal, void its timer."""
    mem.dismissed.discard(task_id)
    mem.exit_epoch[task_id] = mem.exit_epoch.get(task_id, 0) + 1


def _survives_dismissal(mem: sessions.TabMemory, rec: dict) -> bool:
    """Keep ``rec`` unless it is a still-finished card that already left.

    The backend streams the whole task list every update, so a dismissed id
    keeps arriving. It stays filtered while it arrives TERMINAL (the user's
    dismissal and the finished-card auto-exit both hold); arriving PENDING or
    RUNNING means the orchestrator reopened the task, and the card comes back.
    """
    task_id = rec["task_id"]
    if task_id not in mem.dismissed:
        return True
    if rec["status"] in _TERMINAL:
        return False
    _revive(mem, task_id)
    return True


def _run_open(scene=None) -> bool:
    """True while the scene's backend run is open — workers may still build.

    The same flag ``finalize_turn`` checks before settling cards. Imported
    lazily: the chat module imports this one, so a module-level import back
    into it would be circular. No session, no open run.
    """
    try:
        from mixar.modules.space_mixie_chat.core.session import SessionManager

        return SessionManager.run_open(scene if scene is not None else sessions.foreground_scene())
    except Exception:  # noqa: BLE001 — the panel never depends on the chat
        return False


def _window_manager() -> Optional[Any]:
    wm = getattr(bpy.context, "window_manager", None)
    if wm is None or not hasattr(wm, "mixar_agent_cards"):
        return None
    return wm


def _bump_generation(wm: Any) -> None:
    """Mark the panel's contents as a NEW fan-out.

    The C++ side resets scroll and replays the slide-in on a change here. It
    cannot work this out for itself: its card list only re-syncs during a
    draw, and draw does not run while the panel is poll-hidden, so between
    turns it still holds the previous turn's cards.
    """
    if hasattr(wm, "mixar_agent_cards_generation"):
        wm.mixar_agent_cards_generation += 1


def _tag_panel_redraw() -> None:
    """The active-count RNA notifier handles layout. Repaint just the cards."""
    wm = getattr(bpy.context, "window_manager", None)
    if wm is None:
        return
    for window in wm.windows:
        screen = window.screen
        if screen is None:
            continue
        for area in screen.areas:
            if area.type == 'VIEW_3D':
                for region in getattr(area, "regions", ()):
                    if region.type == 'EXECUTE':
                        region.tag_redraw()


def mirror_todo_items(todo_items: Iterable[Any], scene=None) -> int:
    """Project the running turn's task list onto the card mirror.

    ``scene`` is the chat scene the list belongs to. A background tab's list
    is stored and shown when its tab comes to the front; only the visible
    tab's list reaches the WindowManager mirror the panel draws.

    Returns the number of cards the panel will show (0 when the turn is not a
    parallel fan-out). Fail-soft: a mirror failure must never break the chat
    slot that called it.
    """
    if _window_manager() is None:
        return 0
    records = _normalize(todo_items)
    sid = sessions.sid_of(scene) if scene is not None else sessions.foreground_sid()
    sessions.store(sid, records)
    if sid != sessions.foreground_sid():
        return len(records)
    sessions.mark_projected(sid)
    return apply_records(records, sid, scene)


def apply_records(records: list[dict], sid: str, scene=None) -> int:
    """Project one tab's card records onto the mirror (the tab is in front)."""
    wm = _window_manager()
    if wm is None:
        return 0
    mem = sessions.memory(sid)
    if mem.dismissed:
        # The backend streams the whole task list, including the ones that
        # already left the panel; drop them before the membership diff so a
        # rebuild cannot resurrect a card that was clicked or slid away.
        records = [rec for rec in records if _survives_dismissal(mem, rec)]
    if not records or (len(records) < MIN_CARDS_FOR_PANEL and not _run_open(scene)):
        # The minimum keeps a one-task TURN off the viewport; while the RUN is
        # open every task on the list is a delegated worker, and a batch of
        # one is the whole state of the run — it shows, and leaves by its own
        # dwell or dismissal like any other card. Hiding a short list is not a
        # new turn: keep dismissal memory so subsequent full snapshots cannot
        # bring the dismissed cards back.
        return clear_cards(reset_dismissals=False)

    now = time.monotonic()
    cards = wm.mixar_agent_cards
    ids_now = [card.task_id for card in cards]
    ids_next = [rec["task_id"] for rec in records]
    # Empty collection: first fan-out. Disjoint ids: a later turn's tasks
    # arrived while FAILED cards from the previous turn were still up —
    # C++ only resets scroll / entrance animation when generation changes.
    if not ids_now or set(ids_now).isdisjoint(ids_next):
        _bump_generation(wm)

    changed = ids_now != ids_next
    if changed:
        # Membership changed — rebuild, carrying clocks and in-flight
        # dismissals of surviving cards.
        timings = {
            card.task_id: (card.started_at, card.ended_at) for card in cards
        }
        done_before = {card.task_id: card.status == 'DONE' for card in cards}
        dismissing = {card.task_id: bool(card.dismissing) for card in cards}
        cards.clear()
        for rec in records:
            card = cards.add()
            card.task_id = rec["task_id"]
            card.name = rec["name"]
            card.task = rec["task"]
            card.status = rec["status"]
            started, ended = timings.get(rec["task_id"], (0.0, 0.0))
            was_done = done_before.get(rec["task_id"], False)
            card.started_at = started
            card.ended_at = ended
            card.dismissing = dismissing.get(rec["task_id"], False)
            _stamp_clocks(card, rec["status"], now)
            if rec["status"] == 'DONE' and not was_done and not card.dismissing:
                _schedule_exit(card.task_id, sid)
    else:
        for card, rec in zip(cards, records):
            for key in ("status", "name", "task"):
                if getattr(card, key) == rec[key]:
                    continue
                changed = True
                _patch(card, key, rec[key])
                if key == "status":
                    _stamp_clocks(card, rec[key], now)
                    if rec[key] == 'DONE':
                        _schedule_exit(card.task_id, sid)

    count = len(records)
    if wm.mixar_agent_cards_active != count:
        wm.mixar_agent_cards_active = count
        changed = True
    if changed:
        _tag_panel_redraw()
    return count


def begin_dismiss(task_id: str) -> bool:
    """Start a user dismissal: mark, animate, then remove.

    Removing the row on the click would make the card vanish from under the
    cursor. The panel watches `dismissing` and plays the same slide-out a
    finished card gets, so this only marks and schedules.
    """
    wm = _window_manager()
    if wm is None or not task_id:
        return False
    card = next((c for c in wm.mixar_agent_cards if c.task_id == task_id), None)
    if card is None:
        return False
    if card.dismissing:
        return True  # already on its way out; a second click is a no-op
    card.dismissing = True
    _schedule_exit(task_id, sessions.projected_sid(), dwell=0.0)
    _tag_panel_redraw()
    return True


def _schedule_exit(task_id: str, sid: str, dwell: float = DONE_CARD_DWELL_S) -> None:
    """Remove a card once it has had time to slide out.

    Python owns the removal and C++ owns the slide, timed from its own first
    sighting of the DONE status — the two clocks share no epoch, so they are
    never compared, only given matching durations. The timer re-checks the
    card's status when it fires, so a task that goes DONE and is then re-run
    (a retry) keeps its card.
    """
    if not task_id:
        return

    mem = sessions.memory(sid)
    epoch = mem.exit_epoch.get(task_id, 0)

    def _fire():
        if mem.exit_epoch.get(task_id, 0) != epoch or sessions.projected_sid() != sid:
            # The task was reopened after this timer was armed (the card on
            # screen belongs to the new attempt), or another tab is in front
            # and a same-named card there is not this one.
            return None
        wm = _window_manager()
        if wm is None:
            return None
        card = next(
            (c for c in wm.mixar_agent_cards if c.task_id == task_id), None
        )
        if card is not None and (card.dismissing or card.status == 'DONE'):
            dismiss_card(task_id)
        return None

    try:
        bpy.app.timers.register(_fire, first_interval=dwell + DONE_CARD_EXIT_S)
    except Exception:  # noqa: BLE001 — a failed timer just leaves the card up
        logger.debug("Could not schedule card exit for %s", task_id, exc_info=True)


def _patch(card, key, value):
    if not hasattr(card, "bl_rna"):
        setattr(card, key, value)
        return
    if key == "status":
        value = card.bl_rna.properties[key].enum_items[value].value
    card[key] = value


def _stamp_clocks(card: Any, status: str, now: float) -> None:
    """Start the card's clock when it begins, stop it when it settles."""
    if status == 'RUNNING' and card.started_at == 0.0:
        _patch(card, "started_at", now)
    if status in _TERMINAL:
        if card.started_at == 0.0:
            _patch(card, "started_at", now)
        if card.ended_at == 0.0:
            _patch(card, "ended_at", now)
    elif card.ended_at != 0.0:
        # Re-run of a settled task (retry): the clock restarts.
        _patch(card, "ended_at", 0.0)
        _patch(card, "started_at", now if status == 'RUNNING' else 0.0)


def clear_cards(scene=None, *, reset_dismissals: bool = True) -> int:
    """Close the panel; forget dismissals only on an explicit clear/new turn.

    With ``scene``: forget that tab's stored cards, and only touch the visible
    panel when that tab is the one on screen. Without: the visible tab."""
    sid = sessions.sid_of(scene) if scene is not None else sessions.foreground_sid()
    sessions.forget(sid, reset_dismissals=reset_dismissals)
    if scene is not None and sid != sessions.foreground_sid():
        return 0
    return clear_mirror(reset_dismissals=reset_dismissals)


def clear_mirror(*, reset_dismissals: bool = True) -> int:
    if reset_dismissals:
        sessions.memory(sessions.projected_sid()).reset()
    wm = _window_manager()
    if wm is None:
        return 0
    if len(wm.mixar_agent_cards) == 0 and wm.mixar_agent_cards_active == 0:
        return 0
    wm.mixar_agent_cards.clear()
    wm.mixar_agent_cards_active = 0
    _bump_generation(wm)
    _tag_panel_redraw()
    return 0


def any_running() -> bool:
    """True while at least one card is still working — drives the clock pump."""
    wm = _window_manager()
    if wm is None:
        return False
    return any(card.status == 'RUNNING' for card in wm.mixar_agent_cards)


def settle_running(scene=None) -> None:
    """End-of-turn: no card may keep spinning once the turn is over.

    Normal completion already brings a terminal ``todo`` snapshot (the backend
    renders anything not DONE as failed there), so this only bites on abort and
    on a stream that ends without one: a still-RUNNING agent did not finish, and
    saying so is more honest than an elapsed clock that ticks forever.

    With ``scene``: that tab's run ended. Its stored cards settle; the visible
    panel changes only when that tab is the one on screen.
    """
    sid = sessions.sid_of(scene) if scene is not None else sessions.foreground_sid()
    for rec in sessions.records(sid) or ():
        if rec.get("status") not in _TERMINAL:
            rec["status"] = 'FAILED'
    if scene is not None and sid != sessions.foreground_sid():
        return
    wm = _window_manager()
    if wm is None:
        return
    now = time.monotonic()
    changed = False
    for card in wm.mixar_agent_cards:
        if card.status in _TERMINAL:
            continue
        _patch(card, "status", 'FAILED')
        if card.started_at == 0.0:
            _patch(card, "started_at", now)
        _patch(card, "ended_at", now)
        changed = True
    if changed:
        _tag_panel_redraw()


def dismiss_card(task_id: str) -> bool:
    """Remove one card. Returns False when nothing matched.

    Dismissing the last card closes the panel by itself: the region poll reads
    the count this keeps in step, so there is no separate "hide" state to go
    stale against the collection.
    """
    wm = _window_manager()
    if wm is None or not task_id:
        return False
    cards = wm.mixar_agent_cards
    kept = [
        {
            "task_id": card.task_id,
            "dismissing": card.dismissing,
            "name": card.name,
            "task": card.task,
            "status": card.status,
            "started_at": card.started_at,
            "ended_at": card.ended_at,
        }
        for card in cards
        if card.task_id != task_id
    ]
    if len(kept) == len(cards):
        return False

    sessions.memory(sessions.projected_sid()).dismissed.add(task_id)
    cards.clear()
    for rec in kept:
        card = cards.add()
        for key, value in rec.items():
            setattr(card, key, value)
    wm.mixar_agent_cards_active = len(kept)
    _tag_panel_redraw()
    return True
