# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The user's answer to "Publish this game?" (``core/approvals.py``).

The toast's Publish button opens a dialog, and the dialog's button approves.
The dialog is the click that counts: a toast runs its operator from a timer a
moment later, when nobody can tell any more who pressed it, and a script could
reach that same call. The dialog's button runs ``execute`` within the click.

The dialog also names the version: when the game changed after the question was
asked it says so, and a change made while it is open publishes nothing. The
question stays, and pressing Publish again shows it as it is then.
"""

import bpy

from mixar.modules.common.i18n import iface_, n_, rpt_

NOTHING_WAITING = n_("There is no game waiting to be published")
CHANGED = n_("The game changed while you were being asked, so nothing was published. Press Publish again.")


class MIXAR_OT_game_publish_approve(bpy.types.Operator):
    """Put your game online"""

    bl_idname = "mixar.game_publish_approve"
    bl_label = "Publish Game"
    bl_options = {"INTERNAL"}

    # Set by invoke on this instance only: calling the operator to execute at
    # once has nothing to approve, and no property can carry an id in.
    _publish_id = ""
    _game = ""  # the version the dialog is about
    _input = None  # the app's input when the dialog opened

    def invoke(self, context, event):
        from ...core import approvals, publish_job, publish_toasts
        from ...core.publish_state import store

        try:
            approvals.check_user()
            self._input = approvals.mark_input()
        except approvals.NotTheUser as exc:
            self.report({"WARNING"}, rpt_(str(exc)))
            return {"CANCELLED"}
        publish = store.waiting()
        if publish is None:
            publish_toasts.dismiss()
            self.report({"INFO"}, rpt_(NOTHING_WAITING))
            return {"CANCELLED"}
        self._publish_id = publish.publish_id
        self._game = publish_job.game_now(publish)
        # The toast stays until this is answered, so closing the dialog
        # leaves the question on screen.
        return context.window_manager.invoke_confirm(
            self, event,
            title=iface_("Publish “{title}”?").format(title=publish.title),
            message=publish_toasts.question(publish, changed=self._game not in ("", publish.game)),
            confirm_text=iface_("Publish"),
            translate=False,
        )

    def execute(self, context):
        from ...core import approvals, publish_job, publish_toasts
        from ...core.publish_state import store

        try:
            approvals.check_user(self._input)
            waiting = store.waiting()
            if waiting is not None and waiting.publish_id == self._publish_id:
                publish_job.check_can_build(waiting)
                if publish_job.game_now(waiting) != self._game:
                    raise publish_job.NotReady(CHANGED)
            publish = approvals.approve(self._publish_id, self._input)
        except (approvals.NotTheUser, publish_job.NotReady) as exc:
            self.report({"WARNING"}, rpt_(str(exc)))
            return {"CANCELLED"}
        if publish is None:
            if store.waiting() is None:
                publish_toasts.dismiss()
            self.report({"INFO"}, rpt_(NOTHING_WAITING))
            return {"CANCELLED"}
        return {"FINISHED"} if publish_job.begin(publish) else {"CANCELLED"}


class MIXAR_OT_game_publish_cancel(bpy.types.Operator):
    """Do not publish, or stop the upload"""

    bl_idname = "mixar.game_publish_cancel"
    bl_label = "Cancel Publishing"
    bl_options = {"INTERNAL"}

    def execute(self, _context):
        from ...core import publish_job
        from ...core.publish_state import store

        if publish_job.cancel_by_user():
            return {"FINISHED"}
        if store.running():
            self.report({"INFO"}, "Too late to cancel: the game is going online")
        else:
            self.report({"INFO"}, rpt_(NOTHING_WAITING))
        return {"CANCELLED"}


classes = (
    MIXAR_OT_game_publish_approve,
    MIXAR_OT_game_publish_cancel,
)
