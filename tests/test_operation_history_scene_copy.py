# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Scene > Copy duplicates the history id with every other scene property.

Both scenes then wrote to one log, so the agent read edits made in the other scene.
"""

from types import SimpleNamespace

import pytest

from mixar.modules.operation_history import constants as C
from mixar.modules.operation_history.core import capture_service, scene_key, store, tools
from mixar.modules.space_mixie_chat.constants import SessionState


@pytest.fixture(autouse=True)
def history(tmp_path, monkeypatch):
    def reset():
        store.reset_cache()
        scene_key.forget_all()
        capture_service._prev.clear()

    monkeypatch.setenv(C.ENV_BASE_DIR, str(tmp_path))
    monkeypatch.setattr(capture_service, "get_session_manager",
                        lambda: SimpleNamespace(get_state=lambda scene: SessionState.IDLE))
    monkeypatch.setattr(capture_service, "_attribution", lambda: ("TRANSFORM_OT_translate", "1"))
    reset()
    yield
    reset()


def _object(name, x):
    return SimpleNamespace(name=name, type="EMPTY", location=(x, 0, 0), rotation_euler=(0, 0, 0),
                           scale=(1, 1, 1), material_slots=[], modifiers=[], data=None)


def _scene(name, uid, names, history_id=""):
    return SimpleNamespace(name=name, session_uid=uid, mixar_op_history_id=history_id,
                           objects=[_object(n, x) for x, n in enumerate(names)])


def _deltas(scene):
    return [(row["scene_delta"]["created"], row["scene_delta"]["modified"], row["scene_delta"]["deleted"])
            for row in tools.run_tool(scene, "list_operations")["operations"]]


@pytest.fixture
def copied():
    original = _scene("Scene", 1, ["Table", "Chair"])
    capture_service._prime_scene_baseline(original)
    copy = _scene("Scene.001", 2, ["Table.001", "Chair.001"], original.mixar_op_history_id)
    return original, copy


def test_the_copy_and_the_original_keep_separate_logs(copied):
    original, copy = copied
    kept = original.mixar_op_history_id
    capture_service._capture_scene(copy)              # the copy itself: its first baseline
    copy.objects[0].location = (5, 0, 0)
    capture_service._capture_scene(copy)
    original.objects[1].location = (7, 0, 0)
    capture_service._capture_scene(original)

    assert original.mixar_op_history_id == kept
    assert copy.mixar_op_history_id not in ("", kept)
    assert _deltas(copy) == [([], ["Table.001"], [])]
    assert _deltas(original) == [([], ["Chair"], [])]


def test_an_untouched_copy_does_not_read_the_originals_log(copied):
    original, copy = copied
    original.objects[0].location = (3, 0, 0)
    capture_service._capture_scene(original)
    assert len(_deltas(original)) == 1
    assert _deltas(copy) == []


def test_undo_to_the_moment_of_the_copy_keeps_the_copys_own_log(copied):
    original, copy = copied
    own = scene_key.get_scene_history_id(copy)
    assert own != original.mixar_op_history_id
    copy.mixar_op_history_id = original.mixar_op_history_id      # memfile undo restored the property
    assert scene_key.get_scene_history_id(copy) == own
    assert copy.mixar_op_history_id == own


def test_a_file_saved_with_a_shared_id_is_separated_on_load(monkeypatch):
    first = _scene("Scene", 11, ["Table"], "shared")
    second = _scene("Scene.001", 12, ["Table.001"], "shared")
    monkeypatch.setattr(capture_service, "_iter_scenes", lambda: [first, second])
    capture_service._on_load()
    assert first.mixar_op_history_id == "shared"
    assert second.mixar_op_history_id not in ("", "shared")


def test_reopening_a_file_keeps_its_log():
    before = _scene("Scene", 21, ["Table"], "saved-id")
    assert scene_key.get_scene_history_id(before) == "saved-id"
    scene_key.forget_all()                                       # load_post
    assert scene_key.get_scene_history_id(_scene("Scene", 22, ["Table"], "saved-id")) == "saved-id"
