# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
"""Transient training state belongs to the process. Only results belong to a tab."""


def can_train(wm):
    return (getattr(wm, "mixie_chat_is_logged_in", False)
            and not getattr(wm, "mixie_chat_is_guest", False)
            and not getattr(wm, "mixie_chat_session_expired", False))


def save_result(scenes, uid, success, summary, stamp):
    """Resolve after any tab changes or undo. Never keep a scene pointer in a modal."""
    scene = next((s for s in scenes if s.session_uid == uid), None)
    if scene is None or not scene.is_editable:
        return
    state = scene.mixie_asset_training
    fields = {}
    if success:
        fields.update(needs_retraining=False, retraining_message="")
    if summary:
        fields.update(last_summary=summary, last_summary_success=success)
        if success:
            fields["last_trained_at"] = stamp
    update_fields(state, **fields)


def update_fields(state, **fields):
    """Even an equal Scene RNA assignment can invalidate the evaluated scene."""
    for key, value in fields.items():
        if getattr(state, key) != value:
            setattr(state, key, value)


def update_results(state, hits):
    """Keep row identity and selection when the same search completes again."""
    import struct
    rows = state.search_results
    while len(rows) > len(hits):
        rows.remove(len(rows) - 1)
    for i, hit in enumerate(hits):
        row = rows[i] if i < len(rows) else rows.add()
        # Compare scores at the precision and range of the RNA FloatProperty.
        value = max(0.0, min(1.0, float(hit.get("score", 0.0))))
        score = struct.unpack("f", struct.pack("f", value))[0]
        update_fields(row, name=hit.get("name", "?"), score=score,
                      library=hit.get("library", ""), blend_file=hit.get("blend_file", ""),
                      asset_type=hit.get("type", ""))
