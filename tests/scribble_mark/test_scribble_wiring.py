# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Source-level contracts for the parts of Scribble Marks that need Blender.

``bpy`` is a MagicMock in this suite, so an operator's ``execute`` cannot be
exercised — a mock accepts every call and returns another mock, which would
make these tests pass no matter what the code did. The repo's answer, used by
the moodboard and job-queue suites, is to pin the contract at the source
level instead. That is what this file does, and it is aimed at the mistakes
that are silent in Blender:

* a positional argument added to one of four call sites and not the others;
* a draw callback that writes scene state;
* session state accidentally saved into the .blend, or scene state that isn't.
"""

import ast
import pathlib

import pytest


REPO = pathlib.Path(__file__).resolve().parents[2]
SRC = REPO / "src/scripts/mixar/modules"
MODULE = SRC / "scribble_mark"


def source(path):
    return (REPO / path).read_text()


def tree(path):
    return ast.parse(source(path))


# =============================================================================
# The WebSocket payload chain
# =============================================================================

class TestStreamArgumentChain:
    def test_mark_context_and_preferences_survive_payload_building(self):
        from mixar.modules.space_mixie_chat.core.chat_payloads import build_chat_payload
        mark = {"view": "qa-view", "marks": [{"point": [1, 2]}]}
        prefs = {"asset_match_threshold": 0.5}
        payload = build_chat_payload(message="use this", instance_id="i", session_id="s",
            plan_required=True, execution_required=True, approval_required=True,
            mark_context=mark, user_preferences=prefs)
        assert payload["mark_context"] == mark
        assert payload["user_preferences"] == prefs

    def test_start_stream_forwards_context_by_keyword(self):
        path = "src/scripts/mixar/modules/space_mixie_chat/core/turn_transport.py"
        start = next(n for n in ast.walk(tree(path))
                     if isinstance(n, ast.FunctionDef) and n.name == "start_stream")
        assert "mark_context" in [a.arg for a in start.args.args]
        call = next(n for n in ast.walk(start) if isinstance(n, ast.Call)
                    and isinstance(n.func, ast.Name) and n.func.id == "build_chat_payload")
        keywords = {k.arg: k.value for k in call.keywords}
        assert keywords["mark_context"].id == "mark_context"
        assert not call.args


# =============================================================================
# The send path
# =============================================================================

CHAT_OPS = "src/scripts/mixar/modules/space_mixie_chat/ui/operators/chat_ops.py"


class TestSendPath:
    def test_marks_are_prepared_before_attachments_are_encoded(self):
        """prepare_for_send appends the frozen frames to pending_attachments.
        Running it after the encoding pass would send the marks with no
        picture of them."""
        text = source(CHAT_OPS)
        prepare = text.index("chat_bridge.prepare_for_send")
        encode = text.index("image_encoding_total")
        assert prepare < encode

    def test_nothing_can_cancel_the_send_after_the_frames_are_attached(self):
        """The window between attaching and sending must be empty of
        bail-outs. A pre-flight check cancelling after prepare_for_send leaves
        the frozen frames queued for the NEXT message, carrying marks that
        were never settled — and the user sees them appear on a message they
        did not mark."""
        import re

        text = source(CHAT_OPS)
        prepare = text.index("chat_bridge.prepare_for_send")
        # The one dispatch call (core/composer_send.send_user_message):
        # input answer, interjection into the open run, or a fresh stream.
        send = text.index("send_user_message(scene, payload)")
        assert text.index("checkpoint_admission.admit(") < prepare < text.index("checkpoint_admission.freeze(") < send

        for match in re.finditer(r"return \{'CANCELLED'\}", text):
            if not (prepare < match.start() < send):
                continue
            # The one legal exception: the modify / awaiting-input branch,
            # which prepare_for_send never runs for.
            preceding = text[prepare:match.start()]
            assert "if is_modify or is_awaiting_input:" in preceding, (
                "a cancelling return sits between attaching the frozen frames "
                "and sending them"
            )

    def test_the_websocket_preflight_runs_before_the_frames_are_attached(self):
        """The commonest cancel of all — no connection — must land before
        anything is queued."""
        text = source(CHAT_OPS)
        assert text.index("WebSocket not ready") < text.index(
            "chat_bridge.prepare_for_send"
        )

    def test_mark_context_reaches_start_stream(self):
        assert "mark_context=mark_context" in source(CHAT_OPS)

    def test_marks_are_settled_after_the_send(self):
        text = source(CHAT_OPS)
        assert "chat_bridge.finish_send" in text
        assert text.index("send_user_message(") < text.index("chat_bridge.finish_send")

    def test_the_marks_never_break_a_send(self):
        """The words are a complete request on their own. Every mark call in
        the send path is wrapped."""
        node = None
        for candidate in ast.walk(tree(CHAT_OPS)):
            if isinstance(candidate, ast.FunctionDef) and candidate.name == "execute":
                node = candidate
                break
        assert node is not None

        guarded = []
        for handler in ast.walk(node):
            if isinstance(handler, ast.Try):
                body = ast.dump(ast.Module(body=handler.body, type_ignores=[]))
                if "chat_bridge" in body:
                    guarded.append(handler)
        assert len(guarded) >= 2, "mark calls in the send path must be wrapped"


# =============================================================================
# Property lifetimes
# =============================================================================

PROPS = "src/scripts/mixar/modules/scribble_mark/ui/properties/mark_props.py"


class TestPropertyLifetimes:
    def test_marks_are_saved_with_the_file(self):
        """A mark is a scene noun the agent addresses turns later, and the
        vertex groups and cameras it names are saved beside it."""
        text = source(PROPS)
        for name in ("mixar_marks", "mixar_mark_serial", "mixar_mark_frame_name"):
            assert f"bpy.types.Scene.{name}" in text

    def test_the_armed_flag_is_session_only_and_never_saved(self):
        """A .blend reopened mid-freeze — viewport blocked, no modal left to
        unblock it — would be a file the user could not navigate."""
        text = source(PROPS)
        assert "bpy.types.WindowManager.mixar_feedback_armed" in text
        armed = text.index("mixar_feedback_armed")
        following = text[armed:armed + 800]
        assert "SKIP_SAVE" in following

    def test_every_registered_property_is_unregistered(self):
        text = source(PROPS)
        registered = set()
        for line in text.splitlines():
            for owner in ("bpy.types.Scene.", "bpy.types.WindowManager."):
                if line.strip().startswith(owner):
                    registered.add(line.strip()[len(owner):].split()[0].split("=")[0].strip())
        unreg = text.split("def unregister")[1]
        for name in registered:
            assert name in unreg, f"{name} is registered but never unregistered"


# =============================================================================
# Draw-callback discipline
# =============================================================================

OVERLAY = "src/scripts/mixar/modules/scribble_mark/core/overlay.py"


class TestDrawCallback:
    def test_the_draw_pass_writes_no_scene_state(self):
        """Draw callbacks run on every mouse move. The repo's rule is
        absolute: handlers read, timers and operators write."""
        node = None
        for candidate in ast.walk(tree(OVERLAY)):
            if isinstance(candidate, ast.FunctionDef) and candidate.name == "_draw_callback":
                node = candidate
        assert node is not None

        for assignment in ast.walk(node):
            if isinstance(assignment, ast.Assign):
                for target in assignment.targets:
                    assert not isinstance(target, ast.Attribute), (
                        "the draw pass assigns to an attribute — scene writes "
                        "belong in the operator, not the handler"
                    )

    def test_the_draw_pass_cannot_raise(self):
        """A raising draw handler takes the viewport with it."""
        for node in ast.walk(tree(OVERLAY)):
            if isinstance(node, ast.FunctionDef) and node.name == "_draw_callback":
                assert any(isinstance(n, ast.Try) for n in node.body)
                return
        raise AssertionError("_draw_callback not found")

    def test_blend_state_is_restored_even_on_failure(self):
        """Leaving ALPHA blending on bleeds into every later viewport draw."""
        text = source(OVERLAY)
        assert "finally:" in text
        assert text.count("blend_set('NONE')") >= 1


# =============================================================================
# Freeze discipline
# =============================================================================

class TestFreezeDiscipline:
    def test_feedback_only_commits_marks_with_a_captured_frame(self):
        """Opening is cheap. A failed capture cannot strand earlier comments."""
        operator = source(MODULE / 'ui/operators/feedback_ops.py')
        assert 'capture_region_still' not in operator
        text = source(MODULE / 'core/feedback.py')
        add = text[text.index('def add('):text.index('def undo(')]
        assert add.index('self.images.ensure') < add.index('if not capture:') < add.index('facts.pin(')
        assert 'return None' in add

    def test_render_settings_are_restored(self):
        text = source("src/scripts/mixar/modules/scribble_mark/core/freeze.py")
        assert "finally:" in text
        for setting in ("resolution_x", "resolution_y", "file_format",
                        "resolution_percentage", "filepath"):
            assert text.count(setting) >= 2, f"{setting} saved but not restored"

    @pytest.mark.parametrize("module", ["freeze", "annotate"])
    def test_frames_are_packed_through_the_shared_loader(self, module):
        """Both frames live in bpy.app.tempdir, which is cleaned on exit, and
        a mark referencing a vanished image loses the one thing a VLM can
        read. `load_image_from_file` already packs and clears the temp path;
        a second copy of those steps is a second place for them to drift."""
        text = source(f"src/scripts/mixar/modules/scribble_mark/core/{module}.py")
        assert "load_image_from_file" in text
        assert ".pack()" not in text, "packing is the shared loader's job"

    def test_the_shared_loader_still_packs_and_clears_the_temp_path(self):
        """Pinned here because the freeze relies on it: if that helper ever
        stops clearing filepath_raw, a reload after tempdir cleanup reports a
        missing file for an image that is fully present."""
        text = source("src/scripts/mixar/modules/common/utils/image_utils.py")
        loader = text[text.index("def load_image_from_file"):]
        loader = loader[:loader.index("\ndef ", 1)] if "\ndef " in loader[1:] else loader
        assert ".pack()" in loader
        assert "filepath_raw" in loader

    def test_a_file_load_cannot_leave_the_viewport_frozen(self):
        """The modal dies on load but the overlay handler and the running
        guard are module state that survives."""
        text = source("src/scripts/mixar/modules/scribble_mark/ui/mark_lifecycle.py")
        assert "load_post" in text
        assert "feedback.reset()" in text
        assert "overlay_providers.discard" in text
        assert "overlay.remove" in text


# =============================================================================
# Resolution honesty
# =============================================================================

class TestResolutionHonesty:
    def test_a_vertex_group_is_only_written_for_a_partial_selection(self):
        """When the mark encloses the whole object its name is already the
        precise handle, and an identical group is noise to reason about."""
        text = source("src/scripts/mixar/modules/scribble_mark/core/resolve.py")
        marker = text.index("def _attach_vertex_group")
        body = text[marker:marker + 900]
        assert 'partial' in body

    def test_resolution_reports_why_it_found_nothing(self):
        text = source("src/scripts/mixar/modules/scribble_mark/core/resolve.py")
        assert "empty_reason" in text
        assert "_empty(" in text

    def test_the_overlay_preview_never_writes_vertex_groups(self):
        """resolve_mark takes write_vertex_group so a preview can measure
        without leaving a trail of groups behind it."""
        text = source("src/scripts/mixar/modules/scribble_mark/core/resolve.py")
        assert "write_vertex_group=True" in text

    def test_marks_are_kept_after_send_not_cleared(self):
        """A follow-up turn refers back to them, and the groups and cameras
        they name are still live."""
        text = source("src/scripts/mixar/modules/scribble_mark/core/chat_bridge.py")
        marker = text.index("def finish_send")
        body = text[marker:marker + 900]
        assert "mark_all_sent" in body
        assert "clear(" not in body


# =============================================================================
# Attachment split
# =============================================================================

class TestFrameAttachments:
    def test_clean_companions_are_only_encoded_for_the_agent(self):
        text = source("src/scripts/mixar/modules/space_mixie_chat/ui/operators/chat_ops.py")
        assert 'outgoing_attachments = chat_bridge.preview.outgoing_attachments(scene)' in text
        history = text[text.index('# Copy attachments to message history'):text.index('# Temporary "Thinking...')]
        assert 'for att in pending_attachments:' in history
        assert 'outgoing_attachments' not in history


    def test_annotation_flips_v_for_pil(self):
        """The payload is v bottom-up; PIL rows are top-down. Skipping the
        flip draws every mark mirrored across the horizon."""
        text = source("src/scripts/mixar/modules/scribble_mark/core/annotate.py")
        assert "1.0 - float(v)" in text


@pytest.mark.parametrize("path", sorted(
    p for p in MODULE.rglob("*.py")
))
def test_no_module_file_exceeds_the_line_limit(path):
    assert len(path.read_text().splitlines()) <= 500, path.name


class TestVisibleControlsAndRecovery:
    def test_the_feedback_overlay_draws_the_hint_and_controls(self):
        callback = source(MODULE / "core/overlay.py")
        assert "feedback_draw.draw(area, region, draft, scale)" in callback
        text = source(MODULE / "core/feedback_draw.py")
        assert "feedback_controls.draw(draft, geometry, colors)" in text
        assert "_hint(region, top, scale, hint, colors)" in text
        assert "Enter to save" in text

    def test_undo_and_discard_are_reachable_from_the_frozen_view(self):
        controls = source(MODULE / "core/feedback_bar.py")
        assert "'UNDO'" in controls and "'DISCARD'" in controls
        modal = source(MODULE / "ui/operators/feedback_ops.py")
        assert "event.type == 'Z'" in modal
        assert "self._dispatch('UNDO')" in modal
        assert "draft.undo(context)" in modal

    def test_queued_feedback_can_be_cleared_without_rearming(self):
        preview = source(MODULE / "core/preview.py")
        assert "if view.startswith(feedback.PREFIX)" in preview
        assert "feedback.discard(scene, wm)" in preview


class TestReviewFindings:
    """Regressions found by adversarial review of the diff. Each of these is
    invisible in this suite's mocked world and only shows up in Blender, which
    is exactly why they are pinned at the source level."""

    MODAL = "src/scripts/mixar/modules/scribble_mark/ui/operators/feedback_ops.py"
    FREEZE = "src/scripts/mixar/modules/scribble_mark/core/freeze.py"
    OVERLAY = "src/scripts/mixar/modules/scribble_mark/core/overlay.py"

    def test_the_modal_is_bound_to_the_window_owning_the_viewport(self):
        """The Agent Bubble is its own wmWindow. Blender binds a modal to
        CTX_wm_window(C) and dispatches each window's events only against its
        own handlers, so arming from the bubble without an override registers
        the modal where no viewport event will ever arrive: nothing is
        captured, Esc does nothing, and the freeze blocks no input at all."""
        finder = source("src/scripts/mixar/modules/scribble_mark/core/freeze_session.py")
        signature = finder[finder.index("def find_view3d"):]
        signature = signature[:signature.index("return best")]
        assert "window" in signature

        text = source(self.MODAL)
        invoke = text[text.index("def invoke"):text.index("def modal")]
        assert "window, area, region = _viewport" in invoke
        assert "temp_override(window=window" in invoke
        assert "window=window" in invoke, "the timer must be on that window too"

    def test_the_capture_override_names_the_window(self):
        """An area/region override that disagrees with the context window is
        not a coherent context."""
        text = source(self.FREEZE)
        assert "temp_override(window=window, area=area, region=region)" in text

    def test_camera_view_arms_and_captures_the_whole_region(self):
        """Camera view used to be refused because render.opengl captures only
        the letterboxed camera frame. The capture now swaps the view's camera
        for one framing the region, so arming is allowed there."""
        invoke = source(self.MODAL)
        invoke = invoke[invoke.index("def invoke"):invoke.index("def modal")]
        assert "view_perspective" not in invoke
        text = source(self.FREEZE)
        assert "_camera_view_matches_region(scene, area, region)" in text
        # The view's camera is what render.opengl reads; the scene camera and
        # the user's camera object are restored, the stand-in removed
        # (behaviour pinned in test_sketch_capture_camera_swap.py).
        assert "space.camera = temp" in text
        assert '_quietly(setattr, space, "camera", previous)' in text
        assert "_quietly(bpy.data.objects.remove, temp, do_unlink=True)" in text
        assert "_quietly(source.hide_set, False" in text

    def test_media_type_is_set_before_and_restored_after_the_format(self):
        """Blender 5 rejects PNG on a scene whose output is FFMPEG until the
        media type is IMAGE — so arming would die on any scene that has been
        through a video render. The restore order mirrors the set order."""
        text = source(self.FREEZE)
        assert "media_type" in text
        set_media = text.index('settings.media_type = "IMAGE"')
        set_format = text.index('settings.file_format = "PNG"')
        assert set_media < set_format
        restore = text[text.index("finally:"):]
        assert restore.index('settings.media_type = saved["media_type"]') < \
               restore.index('settings.file_format = saved["file_format"]')

    def test_frames_are_named_per_freeze_not_recycled(self):
        """A fixed name means re-arming silently repoints an image an earlier
        chat message (and the backend's attachment_names) already refers to."""
        text = source(self.FREEZE)
        assert "def frame_name(serial)" in text
        assert "def annotated_name(serial)" in text
        session = source("src/scripts/mixar/modules/scribble_mark/core/freeze_session.py")
        assert "freeze.frame_name(serial)" in session

    def test_the_overlay_paints_only_the_frozen_viewport(self):
        """A POST_PIXEL handler on SpaceView3D runs for EVERY 3D viewport, so
        without this the still of one is stretched over all of them —
        including ones that are still live and navigable."""
        text = source(self.OVERLAY)
        assert "def set_target" in text
        callback = text[text.index("def _draw_callback"):]
        assert "_target_area_ptr" in callback
        assert "as_pointer()" in callback

    def test_a_resize_preserves_the_original_draft_without_refreezing(self):
        text = source(self.MODAL)
        body = text[text.index("def _handle"):]
        assert body.index("freeze.window_resizing(context)") < body.index("draft.preview(scene)")
        assert "capture_region_still" not in body

    def test_a_freeze_still_referenced_by_a_mark_is_not_released(self):
        """A mark drawn before a resize is still going to be sent, and its
        still and camera have to survive until it is."""
        session = source("src/scripts/mixar/modules/scribble_mark/core/freeze_session.py")
        take = session[session.index("def take"):session.index("def matches")]
        assert "view_used" in take
        release = session[session.index("def release_if_unused"):]
        assert "if self.view_used" in release

    def test_the_per_turn_cap_counts_only_this_session(self):
        code = source(MODULE / "core/feedback.py")
        assert "len(self.marks) + 1" in code
        assert "if index > MAX_PINS:" in code

    def test_every_exit_path_clears_the_armed_flag(self):
        text = source(self.MODAL)
        finish = text[text.index("def _finish"):text.index("def cancel")]
        assert "wm.mixar_feedback_armed = False" in finish
        assert "overlay.remove()" in finish
        assert "self._finish(context)" in text[text.index("def cancel"):text.index("def modal")]

    def test_an_unused_freeze_is_released(self):
        text = source(MODULE / "core/feedback.py")
        discard = text[text.index("def discard"):text.index("def forget")]
        assert "draft.images.release()" in discard
        views = source(MODULE / "core/feedback_views.py")
        assert "freeze.release(record.frame)" in views
        assert "freeze.release(record.images.preview)" in views
