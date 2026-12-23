# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Undo checkpoint lifetime for parallel chat sessions."""
from typing import Optional

from mixar.config.logging_config import get_logger

logger = get_logger(__name__)


class TurnMixin:
    @property
    def _in_agent_turn(self) -> bool:
        return self._current_session in self._turns

    def _turn(self) -> Optional[list]:
        return self._turns.get(self._current_session)

    def begin_agent_turn(self, session_id: str = "") -> None:
        """Signal the start of an agent turn (multi-tool sequence).

        Idempotent: the queue processor calls it for every streamed event,
        so the turn begins with the first one and the per-turn undo counters
        reset exactly once per turn.
        """
        if session_id not in self._turns:
            # [checkpoints pushed, push failure logged, scripts ran]
            self._turns[session_id] = [0, False, False]
            logger.debug("Agent turn started (%s)", session_id[:8])

    def end_agent_turn(
        self, session_id: Optional[str] = None, *, checkpoint: bool = False
    ) -> None:
        """Signal the end of an agent turn. ``None`` ends every session's.

        With ``checkpoint=True`` a turn that ran effectful scripts closes with
        one more checkpoint: the state the agent left, so undo reverts the
        turn and redo reapplies it. Only the normal ends pass it (stream
        complete / error, replay-unavailable, user Abort). Tab close, file
        load and the undo/redo handlers end turns WITHOUT a step: a push there
        records a closing tab as still working, or truncates the redo stack
        from inside the undo handler. The end-all (``None``) form never pushes.

        Every way one session's turn ends passes here, so this is where it
        asks for a crash-recovery save point (the end-all form is a file load
        or shutdown: nothing of this document is left to save).
        """
        if session_id is None:
            if self._turns:
                self._turns.clear()
                logger.debug("Agent turns ended (all)")
            return
        try:
            from mixar.modules.session_recovery.runtime import request_save_point
            request_save_point("turn_end")
        except Exception:  # noqa: BLE001 - crash safety never breaks a turn
            logger.debug("save point request on turn end skipped", exc_info=True)
        turn = self._turns.pop(session_id, None)
        if turn is not None:
            logger.debug("Agent turn ended (%s)", session_id[:8])
            if checkpoint and turn[2]:
                self._close_turn_checkpoint(session_id)

    def _close_turn_checkpoint(self, session_id: str = "") -> None:
        if self._lane_pin_blocks_push(session_id):
            logger.debug("Closing undo checkpoint skipped: window pinned to a lane scene")
            return
        if not self._push_undo_checkpoint("Mixie Chat Turn", session_id=session_id):
            logger.warning("Closing undo checkpoint failed - the turn's work may not be redoable")
