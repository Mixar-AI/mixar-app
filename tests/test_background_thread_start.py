# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
"""A periodic refresh can only enqueue work on a prestarted daemon."""
import threading

import pytest

from mixar.bootstrap import chat_generate_options_cache as CHAT_CACHE
from mixar.bootstrap import generation_catalog_cache as CATALOG_CACHE
from mixar.modules.byok.core import models_cache
from mixar.modules.common.utils import threads
from mixar.modules.space_mixie_chat.core import engine_connect


def forbid_start(*_args, **_kwargs):
    pytest.fail("A timer tried to start a thread")


def test_probes_reuse_workers_and_coalesce(monkeypatch, refresh_workers):
    monkeypatch.setattr(threading.Thread, "start", forbid_start)
    monkeypatch.setattr(engine_connect, "_refresh_job", None)
    monkeypatch.setattr(engine_connect, "_server_supports", True)
    entered, release = threading.Event(), threading.Event()

    def probe():
        entered.set()
        assert release.wait(3)
        return threading.current_thread()

    monkeypatch.setattr(engine_connect, "refresh", probe)
    engine_connect.refresh_async()
    assert entered.wait(2)
    first = engine_connect._refresh_job
    try:
        engine_connect.refresh_async()
        assert engine_connect._refresh_job is first
    finally:
        release.set()
    assert first.result(timeout=2).daemon
    for _ in range(8):
        engine_connect.refresh_async()
        worker = engine_connect._refresh_job.result(timeout=2)
        assert worker in refresh_workers._threads and worker.daemon


def test_shutdown_does_not_join_or_restart(monkeypatch, refresh_workers):
    entered, release = threading.Event(), threading.Event()

    def blocked():
        entered.set()
        return release.wait(3)

    running = threads.submit_refresh(blocked)
    assert entered.wait(2)
    try:
        threads.stop_refresh_workers()
        assert not running.done()
        monkeypatch.setattr(threading.Thread, "start", forbid_start)
        assert threads.submit_refresh(blocked) is None
    finally:
        release.set()
    assert running.result(timeout=2)


@pytest.mark.parametrize("cache", [CHAT_CACHE, CATALOG_CACHE])
def test_periodic_revalidate_keeps_its_timer_when_unavailable(cache, monkeypatch):
    monkeypatch.setattr(cache, "_shutdown_requested", False)
    monkeypatch.setattr(cache, "_is_loading", False)
    monkeypatch.setattr(threads, "_pool", None)
    monkeypatch.setattr(threading.Thread, "start", forbid_start)
    assert cache._start_background_fetch() is None
    assert cache._periodic_revalidate() == cache._REVALIDATE_INTERVAL_S
    assert not cache._is_loading


def test_byok_refresh_stays_retryable_when_unavailable(monkeypatch):
    monkeypatch.setattr(threads, "_pool", None)
    monkeypatch.setattr(threading.Thread, "start", forbid_start)
    models_cache.reset_lifecycle()
    models_cache.refresh()
    assert not models_cache._is_loading
