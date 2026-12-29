# SPDX-FileCopyrightText: 2025 Mixar Authors
# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""
Asset Search & Status Operators

Modal operators for searching indexed assets and checking whether
the training embeddings are stale.
"""

import json
import threading
from types import SimpleNamespace

from mixar.modules.asset_search.core import library_scan
from mixar.modules.asset_search.core.training_runtime import update_fields, update_results
from mixar.modules.asset_search.core.status_check import _start_auto_check, _auto_check_poll

import bpy
from bpy.types import Operator

from mixar.config.config import get_server_url
from mixar.config.logging_config import get_logger
from mixar.modules.asset_search.core.api_client import metered_client
from mixar.modules.common.api.client import HTTPClient
from mixar.modules.common.i18n import n_, rpt_

logger = get_logger(__name__)
from mixar.modules.asset_search.constants import (
    ASSET_SEARCH_ENDPOINT,
    ASSET_STATUS_ENDPOINT,
)


# ======================================================================
# Search Operator
# ======================================================================

class MIXIE_OT_search_assets(Operator):
    """Search indexed assets by text prompt or image"""

    bl_idname = "mixie.search_assets"
    bl_label = "Search Assets"
    bl_description = "Search the trained asset index using text and/or an image"
    bl_options = {"REGISTER"}

    _timer = None
    _phase = 'INIT'
    _thread = None
    _image_bytes = None  # extracted on main thread before background work

    @classmethod
    def poll(cls, context):
        state = getattr(context.scene, 'mixie_asset_training', None)
        if not state or state.is_searching:
            return False
        has_text = bool(state.search_prompt.strip())
        has_image = state.search_image is not None
        return has_text or has_image

    def execute(self, context):
        state = context.scene.mixie_asset_training
        update_fields(state, search_message="", is_searching=True)
        self._phase = 'INIT'
        self._thread = None
        self._reply = None
        self._image_bytes = None

        # An imported AxF material's packed scan sits in an Image datablock; it is
        # never sent (the picker does not offer it, but a script can assign it).
        from mixar.modules.axf.constants import is_source_archive

        if state.search_image is not None and is_source_archive(state.search_image):
            state.is_searching = False
            self.report({'ERROR'}, rpt_("'{name}' is an imported AxF scan, not a picture, and is "
                                        "never uploaded. Pick an image to search with.").format(
                name=state.search_image.name))
            return {'CANCELLED'}

        # Extract image bytes on main thread (bpy.data access required)
        if state.search_image is not None:
            self._image_bytes = _extract_search_image_bytes(state.search_image)
            if self._image_bytes is None:
                # An unreadable reference image (e.g. no pixel data) must not
                # degrade to a text-only search silently — say so, or cancel
                # when there is nothing else to search with.
                if not state.search_prompt.strip():
                    update_fields(state, is_searching=False)
                    self.report(
                        {'ERROR'},
                        "Could not read the reference image — it has no "
                        "usable pixel data. Re-save the image or search "
                        "with a text prompt.",
                    )
                    return {'CANCELLED'}
                self.report(
                    {'WARNING'},
                    "Reference image could not be read — searching with "
                    "the text prompt only",
                )

        wm = context.window_manager
        self._timer = wm.event_timer_add(0.1, window=context.window)
        wm.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        if event.type != 'TIMER':
            return {"PASS_THROUGH"}

        state = context.scene.mixie_asset_training

        if self._phase == 'INIT':
            prompt = state.search_prompt.strip()
            self._reply = SimpleNamespace(_result=None)
            self._thread = threading.Thread(
                target=_search_api,
                args=(prompt, self._image_bytes, self._reply),
                daemon=True,
            )
            self._thread.start()
            self._phase = 'WAITING'
            return {"RUNNING_MODAL"}

        if self._phase == 'WAITING':
            if self._thread and self._thread.is_alive():
                return {"RUNNING_MODAL"}

            res = self._reply._result or {}
            update_fields(state, search_message=res.get("message", n_("Search failed")))
            update_results(state, res.get("results", []))
            self._cleanup(context)

            report_type = "INFO" if res.get("success") else "WARNING"
            self.report({report_type}, state.search_message)
            return {"FINISHED"}

        return {"RUNNING_MODAL"}

    def _cleanup(self, context):
        state = context.scene.mixie_asset_training
        update_fields(state, is_searching=False)
        wm = context.window_manager
        if self._timer:
            wm.event_timer_remove(self._timer)
            self._timer = None
        self._thread = None
        self._reply = None
        self._image_bytes = None
        for area in context.screen.areas:
            if area.type == 'FILE_BROWSER':
                area.tag_redraw()


# ======================================================================
# Refresh Status Operator
# ======================================================================

class MIXIE_OT_refresh_asset_status(Operator):
    """Refresh asset library status to check if retraining is needed"""

    bl_idname = "mixie.refresh_asset_status"
    bl_label = "Refresh Asset Status"
    bl_description = (
        "Scan asset libraries and check the server to see if "
        "retraining is needed"
    )
    bl_options = {"REGISTER"}

    _timer = None
    _phase = 'INIT'
    _thread = None
    _metadata = None

    @classmethod
    def poll(cls, context):
        state = getattr(context.scene, 'mixie_asset_training', None)
        if not state or state.is_refreshing or context.window_manager.mixie_training_progress.is_training:
            return False
        return True

    def execute(self, context):
        state = context.scene.mixie_asset_training
        state.is_refreshing = True
        self._phase = 'INIT'
        self._thread = None
        self._reply = None
        self._metadata = None

        wm = context.window_manager
        self._timer = wm.event_timer_add(0.1, window=context.window)
        wm.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        if event.type == 'ESC':
            self.cancel(context)
            return {"CANCELLED"}
        if event.type != 'TIMER':
            return {"PASS_THROUGH"}

        state = context.scene.mixie_asset_training

        if self._phase == 'INIT':
            self._scan = library_scan.start_scan(context)
            self._phase = 'SCANNING'
            return {"RUNNING_MODAL"}

        if self._phase == 'SCANNING':
            if not self._scan.done.is_set():
                return {"RUNNING_MODAL"}
            if not self._scan.valid(context) or self._scan.failures:
                self._cleanup(context)
                self.report({"WARNING"}, n_("Could not check status"))
                return {"CANCELLED"}
            self._metadata = self._scan.metadata
            self._reply = SimpleNamespace(_result=None)
            self._thread = threading.Thread(
                target=_status_api,
                args=(self._metadata, self._reply),
                daemon=True,
            )
            self._thread.start()
            self._phase = 'WAITING'
            return {"RUNNING_MODAL"}

        if self._phase == 'WAITING':
            if self._thread and self._thread.is_alive():
                return {"RUNNING_MODAL"}

            res = self._reply._result or {}
            if not self._scan.valid(context):
                self._cleanup(context)
                return {"CANCELLED"}
            success = res.get("success")
            update_fields(state,
                          needs_retraining=res.get("needs_retraining", False) if success else True,
                          retraining_message=res.get("message", "" if success else n_("Could not check status")))

            self._cleanup(context)
            report_type = "INFO" if not state.needs_retraining else "WARNING"
            msg = state.retraining_message or n_("Embeddings are up to date")
            self.report({report_type}, msg)
            return {"FINISHED"}

        return {"RUNNING_MODAL"}

    def cancel(self, context):
        if getattr(self, "_scan", None):
            self._scan.cancelled.set()
        self._cleanup(context)

    def _cleanup(self, context):
        state = context.scene.mixie_asset_training
        update_fields(state, is_refreshing=False)
        wm = context.window_manager
        if self._timer:
            wm.event_timer_remove(self._timer)
            self._timer = None
        self._thread = None
        self._reply = None
        self._metadata = None
        for area in context.screen.areas:
            if area.type == 'FILE_BROWSER':
                area.tag_redraw()


# ======================================================================
# Background-thread helpers (no bpy access)
# ======================================================================

def _extract_search_image_bytes(img):
    """Extract JPEG bytes from a Blender image for search queries.

    Must be called on the main thread (accesses bpy.data).
    """
    import os
    import tempfile

    from mixar.modules.axf.constants import is_source_archive

    # A packed original .axf (a customer's scan) is not a picture: never upload it.
    if is_source_archive(img):
        return None

    # Try packed data first
    if img.packed_file and img.packed_file.data:
        return bytes(img.packed_file.data)

    # Fall back to saving a render to a temp file. mkstemp: a predictable
    # name in the shared tempdir invites collisions and symlink attacks
    # (the rest of the module uses mkdtemp for the same reason).
    fd, tmp_path = tempfile.mkstemp(prefix="mixar_search_", suffix=".jpg")
    os.close(fd)
    try:
        # save_render writes in the SCENE's image format (PNG by default,
        # worse: a user's EXR), while the upload is always image/jpeg —
        # force JPEG the way render_to_jpeg() does, then restore.
        settings = bpy.context.scene.render.image_settings
        orig_media_type = getattr(settings, "media_type", None)
        orig_format = settings.file_format
        # media_type first: a video-output scene rejects JPEG on Blender 5.
        if orig_media_type is not None:
            settings.media_type = 'IMAGE'
        settings.file_format = 'JPEG'
        try:
            img.save_render(filepath=tmp_path)
        finally:
            if orig_media_type is not None:
                settings.media_type = orig_media_type
            settings.file_format = orig_format
        with open(tmp_path, "rb") as fh:
            return fh.read()
    except Exception as exc:
        logger.error("[Asset Search] Could not extract image bytes: %s", exc)
        return None
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)


def _search_api(prompt, image_bytes, operator):
    """POST a search query to the backend proxy in a background thread."""
    try:
        # Credit-metered per call — never auto-retried (see core/api_client).
        client = metered_client()
        form_data = {"prompt": prompt or ""}
        files = None
        if image_bytes:
            files = {"image": ("search_query.jpg", image_bytes, "image/jpeg")}

        resp = client.post(
            ASSET_SEARCH_ENDPOINT,
            data=form_data,
            files=files,
            timeout=30,
            raise_for_status=False,
        )

        if resp.status_code == 404:
            operator._result = {
                "success": False,
                "message": n_("No trained model found. Please train first."),
            }
            return

        if not resp.success:
            msg = resp.message or rpt_("Server returned {status}").format(status=resp.status_code)
            operator._result = {"success": False, "message": msg}
            return

        data = resp.data or {}
        # Backend wraps: {status, message, data: {results: [...]}}
        inner = data.get("data", data)
        results = inner.get("results", [])
        if not results:
            operator._result = {
                "success": True,
                "message": n_("No matching assets found"),
                "results": [],
            }
            return

        # Structured rows: the panel renders these with score bars and a
        # "locate in browser" action, not raw text.
        rows = []
        for r in results:
            meta = r.get("metadata", {}) or {}
            rows.append({
                "name": meta.get("name") or r.get("model_name", "?"),
                "score": float(r.get("similarity_score", 0) or 0),
                "library": meta.get("library", ""),
                "blend_file": meta.get("blend_file", ""),
                "type": meta.get("type", ""),
            })
        operator._result = {
            "success": True,
            "message": rpt_("Found {count} matching asset(s)").format(count=len(rows)),
            "results": rows,
        }
    except Exception as exc:
        operator._result = {
            "success": False,
            "message": rpt_("Search failed: {error}").format(error=exc),
        }


def _status_api(metadata, operator):
    """POST metadata to the backend status proxy in a background thread."""
    try:
        client = HTTPClient(base_url=get_server_url())
        resp = client.post(
            ASSET_STATUS_ENDPOINT,
            data={"metadata": json.dumps(metadata)},
            timeout=30,
            raise_for_status=False,
        )

        if resp.status_code == 404:
            operator._result = {
                "success": True,
                "needs_retraining": True,
                "message": n_("No trained model found. Please train first."),
            }
            return

        if not resp.success:
            msg = resp.message or rpt_("Server returned {status}").format(status=resp.status_code)
            operator._result = {"success": False, "message": msg}
            return

        data = resp.data or {}
        inner = data.get("data", data)
        operator._result = {
            "success": True,
            "needs_retraining": inner.get("needs_retraining", False),
            "message": inner.get("message", ""),
        }
    except Exception as exc:
        operator._result = {
            "success": False,
            "message": rpt_("Status check failed: {error}").format(error=exc),
        }


def _start_generation_library():
    """Deferred startup: register the Mixar Generations library + attach the
    queue listener that archives generations and triggers incremental
    embedding when the generation queue drains. One-shot, non-fatal."""
    try:
        from mixar.modules.asset_search.core import generation_library
        generation_library.ensure_registered()
        # Self-heal stale/uncreated library folders so agent saves that default
        # to a missing directory don't fail with an opaque write error.
        generation_library.ensure_library_dirs()
        generation_library.attach_listeners()
    except Exception as exc:
        logger.warning("[Asset Search] Generation library init failed: %s", exc)
    return None  # one-shot


@bpy.app.handlers.persistent
def _auto_train_on_load(_dummy):
    """After a file loads, catch library changes made while the app was closed
    by scheduling a debounced auto-train (silent no-op if nothing changed)."""
    try:
        # A file read discards the modal, even when it reuses a window manager.
        progress = getattr(bpy.context.window_manager, "mixie_training_progress", None)
        if progress is not None:
            update_fields(progress, is_training=False, cancel_requested=False)
        from mixar.modules.asset_search.core.auto_train import schedule_auto_train
        schedule_auto_train("file_load")
    except Exception:  # noqa: BLE001 — a load handler must never raise
        pass


classes = (
    MIXIE_OT_search_assets,
    MIXIE_OT_refresh_asset_status,
)


def register():
    """Register operator classes and auto-check timer"""
    from bpy.utils import register_class
    for cls in classes:
        register_class(cls)
    bpy.app.timers.register(
        _start_auto_check, first_interval=2.0, persistent=True,
    )
    # Register the Mixar Generations library + generation-archive listener.
    # Slightly after the auto-check so preferences/queues are settled.
    bpy.app.timers.register(
        _start_generation_library, first_interval=3.0, persistent=True,
    )
    # Auto-train on file open so a library altered while the app was closed is
    # re-embedded without a manual Train click.
    if _auto_train_on_load not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(_auto_train_on_load)


def unregister():
    """Unregister operator classes and timers"""
    if _auto_train_on_load in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(_auto_train_on_load)
    for fn in (_start_auto_check, _auto_check_poll, _start_generation_library):
        if bpy.app.timers.is_registered(fn):
            bpy.app.timers.unregister(fn)

    from bpy.utils import unregister_class
    for cls in reversed(classes):
        unregister_class(cls)
