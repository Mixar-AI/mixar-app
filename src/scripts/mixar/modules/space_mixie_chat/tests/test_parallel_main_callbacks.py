# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Queue contracts; real bpy and no-GIL GUI delivery are checked by GUI QA."""
import importlib.util
from pathlib import Path
import queue
import sys
import threading
from types import SimpleNamespace

import pytest


@pytest.fixture
def pump(monkeypatch):
    registered = []
    main = threading.get_ident()

    def register(callback, **kwargs):
        assert threading.get_ident() == main
        registered.append(callback)

    def unregister(callback):
        assert threading.get_ident() == main
        registered.remove(callback)

    timers = SimpleNamespace(register=register, unregister=unregister,
                             is_registered=lambda fn: fn in registered)
    monkeypatch.setitem(sys.modules, 'bpy', SimpleNamespace(app=SimpleNamespace(timers=timers)))
    monkeypatch.setitem(sys.modules, '_bpy', SimpleNamespace(_mixar_parallel_gui_no_gil=True))
    path = Path(__file__).parents[2]/'common/utils/main_thread_callbacks.py'
    spec = importlib.util.spec_from_file_location('_test_parallel_main_callbacks', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.start()
    yield module, registered
    module.stop()


def test_multiple_producers_deliver_once_and_only_on_main(pump):
    module, registered = pump
    delivered, failures = [], []
    main = threading.get_ident()

    def producer(worker):
        try:
            for index in range(100):
                def callback(worker=worker, index=index):
                    assert threading.get_ident() == main
                    delivered.append((worker, index))
                module.submit(callback)
        except BaseException as exc:
            failures.append(exc)

    threads = [threading.Thread(target=producer, args=(i,)) for i in range(10)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(5)
        assert not thread.is_alive()
    assert not failures and not delivered and len(registered) == 1
    module.start()
    assert len(registered) == 1
    while len(delivered) < 1000:
        before = len(delivered)
        assert module._poll() == 0.02
        assert 0 < len(delivered)-before <= 32
    assert len(set(delivered)) == 1000
    for worker in range(10):
        assert [index for who, index in delivered if who == worker] == list(range(100))


def test_overflow_and_shutdown_never_silently_execute_rejected_work(pump):
    module, registered = pump
    delivered = []
    for index in range(1024):
        module.submit(lambda: delivered.append(True))
    with pytest.raises(queue.Full):
        module.submit(lambda: delivered.append('rejected'))
    failures = []

    def foreign_stop():
        try:
            module.stop()
        except RuntimeError:
            failures.append('main-only')

    thread = threading.Thread(target=foreign_stop)
    thread.start()
    thread.join(5)
    assert failures == ['main-only'] and len(registered) == 1
    module.stop()
    assert not registered and not delivered and module._poll() is None
    with pytest.raises(RuntimeError, match='not running'):
        module.submit(lambda: delivered.append('late'))
    module.start()
    module.submit(lambda: delivered.append('fresh'))
    module._poll()
    assert delivered == ['fresh']
