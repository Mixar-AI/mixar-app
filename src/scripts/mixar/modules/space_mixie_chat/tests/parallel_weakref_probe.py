# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later

"""Native weakref registry stress; requires the test-only C++ extension.

This tests Python-reference ownership and callback reentrancy. It contains no
bpy/Blender objects and cannot establish native scene data safety.
"""

from concurrent.futures import ThreadPoolExecutor
import gc
import json
import os
import sys
import threading
import weakref

sys.path.insert(0, sys.argv[1])
import mixar_weakref_test as registry


class Item:
    invalidated = False


def collect():
    for _ in range(3):
        gc.collect()


def visits():
    selected, untouched = Item(), Item()
    registry.add(31, selected)
    registry.add(31, untouched)
    registry.visit(31, lambda item: setattr(item, 'invalidated', item is selected))
    assert selected.invalidated and not untouched.invalidated
    assert registry.count() == 1
    registry.release(31)
    assert untouched.invalidated and registry.count() == 0

    # A callback can retire its owner and register a replacement. The old
    # snapshot cannot visit or remove registrations from the new generation.
    originals = [Item() for _ in range(30)]
    for item in originals:
        registry.add(32, item)
    replacement = Item()
    visited = []

    def replace(item):
        if not visited:
            registry.release(32)
            registry.add(32, replacement)
        visited.append(item)

    registry.visit(32, replace)
    assert set(visited) == set(originals)
    assert not replacement.invalidated and registry.count() == 1
    visited.clear()
    registry.visit(32, visited.append)
    assert visited == [replacement]
    registry.release(32)

    # Additions to the same live entry also require a fresh snapshot.
    registry.add(33, selected)
    visited.clear()

    def add_inside(item):
        visited.append(item)
        registry.add(33, untouched)

    registry.visit(33, add_inside)
    assert visited == [selected]
    visited.clear()
    registry.visit(33, visited.append)
    assert set(visited) == {selected, untouched}

    class Expected(Exception):
        pass

    error = Expected('visitor error must survive cleanup')

    def fail(item):
        registry.release(33)
        raise error

    try:
        registry.visit(33, fail)
    except Expected as caught:
        assert caught is error
    else:
        raise AssertionError('visitor exception lost')
    assert registry.count() == 0
    registry.visit(33, lambda _: (_ for _ in ()).throw(AssertionError('empty visit')))

    # Hold the current referent while another thread drops all objects and
    # retires the owner. Remaining weakrefs may die before their turn to visit.
    items = [Item() for _ in range(1000)]
    weak_items = [weakref.ref(item) for item in items]
    for item in items:
        registry.add(34, item)
    del item
    entered, retired = threading.Event(), threading.Event()
    visited.clear()

    def hold(item):
        entered.set()
        assert retired.wait(15)
        assert item.invalidated
        visited.append(id(item))

    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(registry.visit, 34, hold)
        assert entered.wait(15)
        registry.release(34)
        items.clear()
        retired.set()
        future.result()
    collect()
    assert visited and all(ref() is None for ref in weak_items)
    assert registry.count() == 0


def main():
    registry.open()
    visits()
    one, two = Item(), Item()
    registry.add(1, one)
    registry.add(1, two)
    registry.release(1)
    assert one.invalidated and two.invalidated and registry.count() == 0

    # Ordinary referent death retires empty entries without keeping objects alive.
    for index in range(100):
        item = Item()
        registry.add(index + 1, item)
    del item
    collect()
    assert registry.count() == 0

    # Failed Python weakref construction must remove the empty native entry.
    try:
        registry.add(1000, object())
    except TypeError:
        pass
    else:
        raise AssertionError("non-weakrefable object accepted")
    assert registry.count() == 0

    # Reenter the registry while invalidating. The replacement deliberately reuses
    # the same native owner key; old callbacks must never remove its entry.
    replacements = []

    class Reentrant(Item):
        def __setattr__(self, name, value):
            if name == "invalidated":
                replacement = Item()
                registry.add(51, replacement)
                replacements.append(replacement)
                registry.release(52)
            super().__setattr__(name, value)

    reentrant, dependent = Reentrant(), Item()
    registry.add(51, reentrant)
    registry.add(52, dependent)
    registry.release(51)
    assert dependent.invalidated and reentrant.invalidated
    del reentrant, dependent
    collect()
    assert registry.count() == 1 and not replacements[0].invalidated
    registry.release(51)
    assert replacements[0].invalidated and registry.count() == 0

    # Callbacks and adds contend on one owner, then independent owners are
    # invalidated concurrently. Assertions are propagated out of worker futures.
    threads = set()
    barrier = threading.Barrier(10)

    def churn(worker):
        barrier.wait(timeout=15)
        for index in range(2000):
            item = Item()
            registry.add(700, item)
            if index % 17 == 0:
                item = None
        item = None
        mine = [Item() for _ in range(100)]
        for item in mine:
            registry.add(worker + 10000, item)
        registry.release(worker + 10000)
        assert all(item.invalidated for item in mine)
        return threading.get_native_id()

    with ThreadPoolExecutor(max_workers=10) as executor:
        threads.update(executor.map(churn, range(10)))
    collect()
    assert len(threads) == 10 and registry.count() == 0

    # Referent destruction can race a detached invalidation batch. Weakrefs must
    # pin surviving referents and never double-release the batch's references.
    items = [Item() for _ in range(20000)]
    weak_items = [weakref.ref(item) for item in items]
    for item in items:
        registry.add(800, item)
    del item
    race = threading.Barrier(2)

    def retire():
        race.wait(timeout=15)
        registry.release(800)

    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(retire)
        race.wait(timeout=15)
        items.clear()
        future.result()
    collect()
    assert all(ref() is None for ref in weak_items) and registry.count() == 0

    # Shutdown may detach an entry while add() builds its Python callback.
    # Accepted registrations must be invalidated; rejected ones must report
    # closure/retirement, without leaking partial entries or callbacks.
    closing = threading.Barrier(11)

    def add_during_close(worker):
        accepted = []
        closing.wait(timeout=15)
        for _ in range(100):
            item = Item()
            try:
                registry.add(12000 + worker, item)
            except (RuntimeError, ReferenceError):
                continue
            accepted.append(item)
        return accepted

    with ThreadPoolExecutor(max_workers=10) as executor:
        futures = [executor.submit(add_during_close, worker) for worker in range(10)]
        closing.wait(timeout=15)
        registry.close()
        assert all(item.invalidated for future in futures for item in future.result())
    collect()
    assert registry.count() == 0
    registry.open()

    survivor = Item()
    registry.add(900, survivor)
    registry.close()
    assert survivor.invalidated and registry.count() == 0
    try:
        registry.add(901, Item())
    except RuntimeError:
        pass
    else:
        raise AssertionError("closed registry accepted a wrapper")
    registry.open()
    fresh = Item()
    registry.add(900, fresh)
    registry.release(900)
    assert fresh.invalidated
    registry.close()
    gil = getattr(sys, "_is_gil_enabled", lambda: True)()
    if "--require-no-gil" in sys.argv:
        assert not gil, "Extension import or execution enabled the GIL"
    print(json.dumps({"scope": "native_weakref_registry_only_not_bpy",
                      "pid": os.getpid(), "gil_enabled": gil,
                      "threads": sorted(threads), "status": "passed"}))


if __name__ == "__main__":
    main()
