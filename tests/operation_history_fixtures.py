# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Isolate the history writer and its daily worker for standalone tests."""

import pytest

from mixar.modules.operation_history.core import store


@pytest.fixture(name="history_dir")
def isolated_history(tmp_path, monkeypatch):
    monkeypatch.setenv(store.ENV_BASE_DIR, str(tmp_path))
    monkeypatch.setattr(store, "PRUNE_PAUSE_SECONDS", 0.0)
    store.reset_cache()
    yield tmp_path
    store.stop_writer()
    worker = store._cleanup_thread
    if worker is not None:
        worker.join(10)
        assert not worker.is_alive()
    store.reset_cache()
