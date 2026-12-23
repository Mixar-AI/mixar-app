# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Prepare dictation after login; never request permission or record at startup."""
from concurrent.futures import ThreadPoolExecutor

import bpy

_permission_status = None
_pool = None
_pending = None


def _prepare():
    global _permission_status, _pool, _pending
    from mixar.modules.space_mixie_chat.core import voice
    from mixar.modules.space_mixie_chat.core.voice_input import warmup
    from mixar.modules.auth.core.auth import get_access_token, try_credential_generation
    from mixar.config.config import get_server_url
    if not voice.available():
        _pending = None
        return None
    try:
        if _permission_status is None:
            import aud
            check = getattr(aud, '_mixar_capture_permission_status', None)
            _permission_status = check() if check else 0
        if _pending is None:
            with try_credential_generation() as generation:
                if generation is None:
                    return 5.0
            if _pool is None:
                _pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="voice-auth")
            _pending = get_server_url(), _pool.submit(get_access_token), generation
            return 0.1
        url, lookup, generation = _pending
        if not lookup.done():
            return 0.25
        _pending = None
        token = lookup.result()
        # A sign-out or account switch can land after the worker read the token.
        # Keep the check and socket handoff together, without waiting on login or refresh.
        eligible = not voice.is_listening() and url == get_server_url()
        with try_credential_generation() as current:
            if not token or current != generation:
                warmup.shutdown()
            elif eligible:
                warmup.prepare(url, token)
    except Exception:
        # Bootstrap is opportunistic. Voice still has a complete click path.
        pass
    return 5.0


def _tick():
    global _pending
    wm = getattr(bpy.context, "window_manager", None)
    if not getattr(wm, "mixie_chat_is_logged_in", False) or getattr(wm, "mixie_chat_session_expired", False):
        from mixar.modules.space_mixie_chat.core.voice_input import warmup
        _pending = None
        warmup.shutdown()
        return None
    return _prepare()


def register():
    if not bpy.app.background and not bpy.app.timers.is_registered(_tick):
        bpy.app.timers.register(_tick, first_interval=3, persistent=True)


def unregister():
    global _pending, _pool
    from mixar.modules.space_mixie_chat.core.voice_input import warmup
    if bpy.app.timers.is_registered(_tick):
        bpy.app.timers.unregister(_tick)
    _pending = None
    if _pool is not None:
        _pool.shutdown(wait=False, cancel_futures=True)
        _pool = None
    warmup.shutdown()
