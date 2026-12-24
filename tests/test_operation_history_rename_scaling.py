# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
"""Bulk history diffs preserve deterministic matching without quadratic work."""

import random

from mixar.modules.operation_history.core import scene_diff as SD


def original_rename_matching(before, after, created, deleted):
    renamed, created, deleted = [], list(created), list(deleted)
    for old_name in list(deleted):
        for new_name in list(created):
            if before.get(old_name) == after.get(new_name):
                renamed.append({"from": old_name, "to": new_name})
                deleted.remove(old_name)
                created.remove(new_name)
                break
    return renamed, created, deleted


def test_randomized_rename_matching_matches_previous_algorithm():
    rng = random.Random(14820)
    signatures = [
        None, {}, {"mesh": {"vertices": 8, "edges": 12}},
        {"loc": (1, 0, 0), "modifiers": []},
        {"modifiers": [], "loc": (1.0, 0.0, 0.0)},
        {"loc": [1, 0, 0], "modifiers": []},
        {"modifiers": [{"properties": {"width": 0.2, "visible": True}}]},
        {"modifiers": [{"properties": {"visible": 1, "width": 0.2}}]},
    ]
    for _ in range(100):
        before = {f"Old{i:03}": rng.choice(signatures) for i in range(rng.randrange(60))}
        after = {f"New{i:03}": rng.choice(signatures) for i in range(rng.randrange(60))}
        args = (before, after, sorted(after), sorted(before))
        assert SD._detect_renames(*args) == original_rename_matching(*args)


def test_hash_collisions_still_compare_signatures_and_preserve_first_match(monkeypatch):
    monkeypatch.setattr(SD, "_signature_hash", lambda value: 0)
    before = {"A": {"x": 1}, "B": {"x": 2}, "C": {"x": 1}, "D": None}
    after = {"E": {"x": 2}, "F": {"x": 1}, "G": {"x": 3}, "H": {"x": 1}}
    args = (before, after, sorted(after), sorted(before))
    assert SD._detect_renames(*args) == original_rename_matching(*args)


def test_bulk_replacement_does_not_compare_every_deleted_and_created_object():
    class CountedSignature(dict):
        comparisons = 0

        def __eq__(self, other):
            CountedSignature.comparisons += 1
            return super().__eq__(other)

    count = 1500
    before = {f"Old{i:04}": CountedSignature(loc=(i, 0, 0)) for i in range(count)}
    after = {f"New{i:04}": CountedSignature(loc=(i + count, 0, 0)) for i in range(count)}
    renamed, created, deleted = SD._detect_renames(before, after, sorted(after), sorted(before))
    assert renamed == []
    assert created == sorted(after) and deleted == sorted(before)
    assert CountedSignature.comparisons < count * 10


def test_large_duplicate_rename_batch_keeps_every_object_and_order():
    count = 5000
    signature = {"type": "MESH", "loc": (0, 0, 0), "modifiers": []}
    before = {"objects": {f"Old{i:04}": signature for i in range(count)}}
    after = {"objects": {f"New{i:04}": signature for i in range(count)}}
    delta = SD.diff_snapshots(before, after)
    assert delta["created"] == [] and delta["deleted"] == []
    assert delta["modified"] == sorted(after["objects"])
    assert delta["renamed"] == [{"from": f"Old{i:04}", "to": f"New{i:04}"}
                                for i in range(count)]
