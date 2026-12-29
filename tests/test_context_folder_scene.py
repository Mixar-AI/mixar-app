# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Scene files (.mixar / .blend) as context: the ``scene`` kind, reading one
in the background worker (``context_folder/core/reference.py``) and importing
only named datablocks from it (``importer.import_folder_file(names=...)``)."""

import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from mixar.modules.common.render_worker import protocol, supervisor
from mixar.modules.context_folder import constants
from mixar.modules.context_folder.core import (attach, files, grants, importer, indexer, manifest, paths, reader,
                                              reference, rpc, server_support)
from mixar.modules.context_folder.core.registry import FolderRegistry, get_registry, set_registry_for_tests

ROOT = Path(__file__).resolve().parents[1]
CHAT = ROOT / "src/scripts/mixar/modules/space_mixie_chat"
HERE = Path(__file__).resolve().parent / "render_worker"


@pytest.fixture(autouse=True)
def _isolated(tmp_path):
    set_registry_for_tests(FolderRegistry(tmp_path / "registry" / "context_folders.json"))
    grants.clear()
    indexer.clear_cache()
    yield
    set_registry_for_tests(None)
    grants.clear()
    indexer.clear_cache()
    server_support.set_server_capabilities(())


@pytest.fixture
def refs(tmp_path):
    root = tmp_path / "Private Refs"
    root.mkdir()
    (root / "kitchen.mixar").write_bytes(b"BLENDER-mixar")
    (root / "old.blend").write_bytes(b"BLENDER-blend")
    (root / "chair.fbx").write_bytes(b"fbx")
    (root / "notes.txt").write_text("hello\n")
    folder_id = get_registry().register(root)
    grants.grant("session-1", [folder_id])
    return root, folder_id


# ── the scene kind ───────────────────────────────────────────────────────

def test_mixar_and_blend_are_scene_files_and_no_longer_models():
    assert constants.KIND_SCENE == "scene" and constants.KIND_SCENE in constants.KINDS
    assert ".blend" not in constants.MODEL_SUFFIXES
    for name in ("kitchen.mixar", "Old.BLEND", "a/b/c.blend"):
        assert paths.file_kind(name) == "scene"
    assert paths.file_kind("chair.fbx") == "model"


def test_the_manifest_lists_and_counts_scene_files(refs):
    root, folder_id = refs
    entry = manifest.describe_folder(folder_id, "Private Refs")
    assert entry["kinds"]["scene"] == 2 and entry["kinds"]["model"] == 1
    assert {f["path"]: f["kind"] for f in entry["files"]}["kitchen.mixar"] == "scene"
    listed = reader.list_files(root, kind="scene")
    assert sorted(f["path"] for f in listed["files"]) == ["kitchen.mixar", "old.blend"]


def _sent_entry(root):
    from test_context_folder import _scene
    scene = _scene()
    assert attach.attach_folder(scene, str(root))["success"]
    return attach.folder_context_for_send(scene, "session-1")["folders"][0]


def test_an_older_server_is_sent_scene_files_as_other_so_it_keeps_the_snapshot(refs):
    """A backend without context_folder_scene_v1 validates kinds against a fixed
    list and drops the WHOLE folder_context on "scene": every attached folder
    would vanish from the agent. Before any handshake the server is assumed old."""
    root, _ = refs
    entry = _sent_entry(root)
    assert "scene" not in entry["kinds"] and entry["kinds"]["other"] == 2 and entry["kinds"]["model"] == 1
    kinds = {f["path"]: f["kind"] for f in entry["files"]}
    assert kinds["kitchen.mixar"] == kinds["old.blend"] == "other" and kinds["chair.fbx"] == "model"
    old_kinds = ("text", "image", "model", "document", "video", "audio", "other")   # the old backend's Literal
    assert all(k in old_kinds for k in entry["kinds"]) and all(f["kind"] in old_kinds for f in entry["files"])


def test_a_server_listing_the_capability_is_sent_the_scene_kind(refs):
    root, _ = refs
    server_support.set_server_capabilities(["engine_link_v1", constants.SCENE_CAPABILITY])
    entry = _sent_entry(root)
    assert entry["kinds"]["scene"] == 2 and "other" not in entry["kinds"]
    assert {f["path"]: f["kind"] for f in entry["files"]}["kitchen.mixar"] == "scene"


def test_each_handshake_reply_sets_whether_the_server_reads_scenes():
    from mixar.modules.space_mixie_chat.core.socket_connection import SocketConnection
    for capabilities, expected in (([constants.SCENE_CAPABILITY], True), (["agent_history_v2"], False)):
        SocketConnection._set_server_capabilities(SimpleNamespace(), {"server_capabilities": capabilities})
        assert server_support.server_reads_scenes() is expected


def test_a_turn_resent_after_a_reconnect_is_filtered_for_the_server_it_reaches(monkeypatch):
    """A turn built for a new server may be re-sent after the socket reconnects to
    an older one (a rollback, a mixed fleet): the resend says "other" too."""
    from mixar.modules.common.agent_rpc import client
    from mixar.modules.space_mixie_chat.core import turn_events
    built = {"version": 1, "folders": [{"folder_id": "f", "name": "Refs", "kinds": {"scene": 1, "text": 1},
                                        "files": [{"path": "kitchen.mixar", "kind": "scene", "size": 1}]}]}
    sent = []
    monkeypatch.setattr(client, "command", lambda method, payload, ack, command_id: sent.append(payload))
    monkeypatch.setitem(turn_events._commands, "cid-1", ("sid-1", None))
    monkeypatch.setitem(turn_events._outbox, "cid-1", {"method": "chat", "ack": None, "attempts": 0,
                                                       "payload": {"session_id": "sid-1", "folder_context": built}})
    turn_events._redeliver("cid-1", "sid-1")    # the server it reached lists no capability
    folder = sent[0]["folder_context"]["folders"][0]
    assert folder["kinds"] == {"other": 1, "text": 1} and folder["files"][0]["kind"] == "other"
    server_support.set_server_capabilities([constants.SCENE_CAPABILITY])
    turn_events._redeliver("cid-1", "sid-1")
    assert sent[1]["folder_context"]["folders"][0]["files"][0]["kind"] == "scene"


def test_an_attached_single_scene_file_is_a_scene_chip(refs):
    root, _ = refs

    class Rows(list):
        def add(self):
            self.append(SimpleNamespace(file_id="", name="", kind="", origin=""))
            return self[-1]

    scene = SimpleNamespace(mixie_context_files=Rows(), mixie_context_files_id="")
    result = files.attach_file(scene, str(root / "kitchen.mixar"))
    assert result["success"] and result["kind"] == "scene"


def test_the_island_draws_a_scene_chip_with_the_cube():
    draw = (ROOT / "src/source/blender/editors/space_agent_bubble/agent_bubble_references.cc").read_text()
    assert 'item.kind == "model" || item.kind == "scene"' in draw


# ── import by name ───────────────────────────────────────────────────────

class _Block(SimpleNamespace):
    users = 0
    use_fake_user = False


class _LibraryEntry(SimpleNamespace):
    def as_pointer(self):
        return id(self)


class _Library:
    """``bpy.data.libraries``: ``load`` gives the file's names, then what was
    assigned, and (like Blender's append) leaves a Library entry behind."""

    def __init__(self, data, file_names):
        self.data, self.source = data, SimpleNamespace(**file_names)
        self.target = SimpleNamespace(**{kind: [] for kind in file_names})
        self.loaded, self.entries = [], []

    def __iter__(self):
        return iter(list(self.entries))

    def remove(self, entry):
        self.entries.remove(entry)

    def load(self, filepath, link):
        assert link is False
        self.loaded.append(filepath)
        return self

    def __enter__(self):
        return self.source, self.target

    def __exit__(self, *exc):
        self.entries.append(_LibraryEntry(filepath=self.loaded[-1], library=None))
        for kind in vars(self.target):
            blocks = []
            for name in getattr(self.target, kind):
                block = _Block(name=name + ".001" if any(b.name == name for b in getattr(self.data, kind)) else name,
                               parent=None)
                getattr(self.data, kind).append(block)
                blocks.append(block)
                if kind == "materials":  # Blender appends what the material uses
                    self.data.images.append(_Block(name=name + " texture"))
            setattr(self.target, kind, blocks)
        return False


class _Named(list):
    def __getitem__(self, key):
        if isinstance(key, str):
            return next(b for b in self if b.name == key)
        return super().__getitem__(key)


def _fake_bpy(monkeypatch, file_names):
    data = SimpleNamespace(**{kind: _Named() for kind in importer._COUNTED_TYPES})
    data.materials.append(_Block(name="Gold"))  # the user's own, same name
    linked = []
    data.collections.new = lambda name: _Block(
        name=name, objects=SimpleNamespace(link=linked.append), children=SimpleNamespace(link=linked.append))
    scene = SimpleNamespace(collection=SimpleNamespace(children=SimpleNamespace(link=linked.append)))
    library = _Library(data, file_names)
    data.libraries = library
    # Blender's user_map is keyed by every ID; the importer only iterates the keys.
    data.user_map = lambda: [block for kind in importer._COUNTED_TYPES
                             for block in getattr(data, kind)] + list(library.entries)
    fake = SimpleNamespace(data=data, context=SimpleNamespace(scene=scene))
    monkeypatch.setitem(sys.modules, "bpy", fake)
    return fake, library, linked


FILE_NAMES = {"objects": ["Chair", "Table"], "collections": ["Kitchen"], "materials": ["Gold", "Wood"],
              "node_groups": ["Wear"], "images": ["wood.png"], "worlds": ["Studio"]}


def test_a_scene_file_without_names_is_refused_with_a_pointer_to_inspect(refs, monkeypatch):
    _, folder_id = refs
    _, library, _ = _fake_bpy(monkeypatch, FILE_NAMES)
    result = importer.import_folder_file("session-1", folder_id, "kitchen.mixar")
    assert result["error"]["code"] == "names_required"
    assert "inspect" in result["error"]["message"]
    assert not library.loaded, "nothing is appended without names"


def test_one_named_material_is_appended_with_what_it_uses_and_no_object(refs, monkeypatch):
    root, folder_id = refs
    fake, library, linked = _fake_bpy(monkeypatch, FILE_NAMES)
    result = importer.import_folder_file("session-1", folder_id, "kitchen.mixar",
                                         names=[{"type": "materials", "name": "Gold"}])
    assert library.loaded == [str(root / "kitchen.mixar")]
    assert result == {"success": True, "imported": {"materials": ["Gold.001"]},
                      "added": {"materials": 1, "images": 1}, "path": "kitchen.mixar"}
    assert not fake.data.objects and not linked, "no object and no new collection"
    assert fake.data.materials[-1].use_fake_user, "an unused material survives a save"


def test_the_append_leaves_no_library_entry_and_never_drops_one_in_use(refs, monkeypatch):
    _, folder_id = refs
    fake, library, _ = _fake_bpy(monkeypatch, FILE_NAMES)
    users_own = _LibraryEntry(filepath="/elsewhere/linked.blend", library=None)
    library.entries.append(users_own)
    importer.import_folder_file("session-1", folder_id, "kitchen.mixar",
                                names=[{"type": "materials", "name": "Gold"}])
    assert library.entries == [users_own], "the append's entry is gone; the user's own link stays"

    still_linked = _Block(name="Linked", library=None)
    fake.data.objects.append(still_linked)
    original_exit = _Library.__exit__

    def exit_with_linked_block(self, *exc):  # an append that leaves a datablock linked from it
        result = original_exit(self, *exc)
        still_linked.library = self.entries[-1]
        return result

    monkeypatch.setattr(_Library, "__exit__", exit_with_linked_block)  # `with` looks it up on the type
    importer.import_folder_file("session-1", folder_id, "kitchen.mixar",
                                names=[{"type": "materials", "name": "Wood"}])
    assert library.entries[-1] is still_linked.library, "a library something links from is kept"


def test_named_objects_and_collections_land_in_one_collection_named_after_the_file(refs, monkeypatch):
    _, folder_id = refs
    fake, _, linked = _fake_bpy(monkeypatch, FILE_NAMES)
    result = importer.import_folder_file("session-1", folder_id, "old.blend", names=[
        {"type": "objects", "name": "Chair"}, {"type": "collections", "name": "Kitchen"},
        {"type": "objects", "name": "Chair"}])
    assert result["imported"] == {"objects": ["Chair"], "collections": ["Kitchen"]}
    assert result["collection"] == "old" and result["imported_object_names"] == ["Chair"]
    assert [getattr(b, "name", None) for b in linked] == ["old", "Chair", "Kitchen"]
    assert result["added"] == {"objects": 1, "collections": 1}


@pytest.mark.parametrize("names, code", [
    ([{"type": "scenes", "name": "Scene"}], "invalid_names"),
    ([{"type": "objects", "name": ""}], "invalid_names"),
    (["Chair"], "invalid_names"),
    ([{"type": "objects", "name": "Lamp"}], "names_not_found"),
    ([{"type": "objects", "name": str(i)} for i in range(51)], "invalid_names"),
])
def test_bad_names_append_nothing(refs, monkeypatch, names, code):
    root, folder_id = refs
    fake, _, linked = _fake_bpy(monkeypatch, FILE_NAMES)
    result = importer.import_folder_file("session-1", folder_id, "kitchen.mixar", names=names)
    assert result["error"]["code"] == code and str(root) not in json.dumps(result)
    assert not fake.data.objects and not linked


def test_names_never_open_a_folder_the_session_was_not_granted(refs, monkeypatch):
    _, folder_id = refs
    _fake_bpy(monkeypatch, FILE_NAMES)
    result = importer.import_folder_file("session-2", folder_id, "kitchen.mixar",
                                         names=[{"type": "materials", "name": "Gold"}])
    assert result["error"]["code"] == "folder_not_attached"


# ── reading a scene file in the worker ───────────────────────────────────

@pytest.fixture
def sup(monkeypatch, tmp_path):
    """The real supervisor over the protocol-speaking fake worker."""
    supervisor.reset_for_tests()
    monkeypatch.setattr(supervisor, "_parent_dir", lambda: str(tmp_path / "workers"))
    monkeypatch.setattr(supervisor, "_binary_path", lambda: sys.executable)
    monkeypatch.setattr(supervisor, "_argv", lambda: [
        sys.executable, str(HERE / "fake_worker.py"), str(Path(protocol.__file__).resolve())])
    monkeypatch.setattr(supervisor, "_ensure_maintenance", lambda: None)
    monkeypatch.setattr(reference, "_jobs", {})
    yield supervisor
    supervisor.reset_for_tests()


def _settle(key, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        state = reference.poll_job(key)
        if state["status"] != "running":
            return state["result"]
        time.sleep(0.02)
    raise AssertionError("reference job did not settle")


def test_a_read_goes_to_the_reference_worker_with_the_file_itself(refs, sup, monkeypatch):
    root, folder_id = refs
    sent = []
    real_submit = supervisor.submit
    monkeypatch.setattr(supervisor, "submit", lambda kind, message, **kw: sent.append(
        (kind, message, kw)) or real_submit(kind, message, **kw))
    key = reference.submit("session-1", folder_id, "kitchen.mixar", "view", {"camera": "Cam", "target": ""})
    assert key.startswith("ref-")
    kind, message, kwargs = sent[0]
    assert kind == "reference" and message["kind"] == "reference"
    assert message["snapshot"] == str(root / "kitchen.mixar"), "the reference itself, not a snapshot"
    assert message["params"] == {"op": "view", "camera": "Cam", "target": ""}
    assert kwargs["timeout_s"] == constants.REFERENCE_JOB_TIMEOUT_S
    assert "reference" in supervisor.workers()
    result = _settle(key)
    assert result["echo"]["op"] == "view"


def test_paths_in_a_worker_reply_are_stripped(refs, sup):
    root, folder_id = refs
    script = f"print('{root}/kitchen.mixar', '{Path.home()}/x', '{supervisor.root_dir()}/tmp/r.blend')"
    payload = _settle(reference.submit("session-1", folder_id, "kitchen.mixar", "query", {"script": script}))
    text = json.dumps(payload)
    assert str(root) not in text and str(Path.home()) not in text and "kitchen.mixar" in text


def test_a_crash_costs_one_retry_then_a_fixed_code(refs, sup):
    _, folder_id = refs
    sup.crash_next("reference", 1)
    assert _settle(reference.submit("session-1", folder_id, "kitchen.mixar", "inspect"))["echo"]
    sup.crash_next("reference", 2)
    failed = _settle(reference.submit("session-1", folder_id, "kitchen.mixar", "inspect"))
    assert failed == {"success": False, "error": {
        "code": "reference_worker_crashed",
        "message": "The scene file crashed the background reader twice; the user's scene is unaffected"}}


def test_a_worker_that_ran_out_of_memory_twice_says_so(refs, sup):
    _, folder_id = refs
    sup.crash_next("reference", 1, out_of_memory=True)
    assert _settle(reference.submit("session-1", folder_id, "kitchen.mixar", "inspect"))["echo"]
    sup.crash_next("reference", 2, out_of_memory=True)
    failed = _settle(reference.submit("session-1", folder_id, "kitchen.mixar", "inspect"))
    assert failed["success"] is False and failed["error"]["code"] == "reference_out_of_memory"
    assert "ran out of free memory" in failed["error"]["message"]
    assert "crashed" not in failed["error"]["message"]


class _Timers:
    def __init__(self):
        self.ticks = []

    def register(self, fn, first_interval=0.0, **_kw):
        self.ticks.append(fn)


@pytest.fixture
def timers(monkeypatch):
    fake = _Timers()
    monkeypatch.setitem(sys.modules, "bpy", SimpleNamespace(app=SimpleNamespace(timers=fake)))
    return fake


def _rpc(method, params):
    replies = []
    rpc.handle_request(method, params, replies.append)
    return replies


def _drive(timers, replies, timeout=10.0):
    deadline = time.monotonic() + timeout
    while not replies and time.monotonic() < deadline:
        for tick in list(timers.ticks):
            if tick() is None:
                timers.ticks.remove(tick)
        time.sleep(0.02)
    return replies


def test_the_scene_rpcs_answer_when_the_worker_job_ends(refs, sup, timers):
    assert constants.SCENE_RPC_METHODS <= constants.RPC_METHODS
    assert constants.RPC_INSPECT_SCENE == "context_folder.inspect_scene"
    _, folder_id = refs
    replies = _rpc(constants.RPC_VIEW_SCENE, {"session_id": "session-1", "folder_id": folder_id,
                                              "path": "kitchen.mixar", "target": "Chair"})
    assert replies == [] and len(timers.ticks) == 1, "polled on the main thread, answered later"
    (reply,) = _drive(timers, replies)
    assert reply["echo"] == {"op": "view", "camera": "", "target": "Chair"}
    assert not timers.ticks and not reference._jobs


def test_a_scene_rpc_from_the_socket_thread_queues_on_the_main_thread(refs, sup, timers, monkeypatch):
    import threading

    from mixar.modules.space_mixie_chat.core import main_thread_executor
    queued = []
    monkeypatch.setattr(main_thread_executor, "run_on_main_thread", lambda fn: queued.append(fn) or True)
    _, folder_id = refs
    replies = []
    worker = threading.Thread(target=lambda: rpc.handle_request(constants.RPC_INSPECT_SCENE, {
        "session_id": "session-1", "folder_id": folder_id, "path": "kitchen.mixar"}, replies.append))
    worker.start()
    worker.join()
    assert len(queued) == 1 and not replies and not reference._jobs, "nothing touched the pool off main"
    queued[0]()
    assert _drive(timers, replies)[0]["echo"]["op"] == "inspect"


@pytest.mark.parametrize("method, params, code", [
    (constants.RPC_INSPECT_SCENE, {"path": "chair.fbx"}, "not_scene"),
    (constants.RPC_INSPECT_SCENE, {"path": "missing.mixar"}, "not_found"),
    (constants.RPC_INSPECT_SCENE, {"path": "../kitchen.mixar"}, "invalid_path"),
    (constants.RPC_INSPECT_SCENE, {"path": "kitchen.mixar", "session_id": "session-2"}, "folder_not_attached"),
    (constants.RPC_VIEW_SCENE, {"path": "kitchen.mixar", "camera": "Cam", "target": "Chair"}, "invalid_view"),
    (constants.RPC_QUERY_SCENE, {"path": "kitchen.mixar", "script": " "}, "invalid_script"),
])
def test_refusals_answer_at_once_and_queue_nothing(refs, sup, timers, method, params, code):
    root, folder_id = refs
    replies = _rpc(method, {"session_id": "session-1", "folder_id": folder_id, **params})
    assert replies[0]["success"] is False and replies[0]["error"]["code"] == code
    assert str(root) not in json.dumps(replies) and not timers.ticks and not reference._jobs


def test_without_a_worker_the_read_is_refused(refs, sup, timers, monkeypatch):
    _, folder_id = refs
    monkeypatch.setattr(supervisor, "available", lambda: False)
    replies = _rpc(constants.RPC_INSPECT_SCENE, {"session_id": "session-1", "folder_id": folder_id,
                                                 "path": "kitchen.mixar"})
    assert replies[0]["error"]["code"] == "reference_unavailable"


def test_a_read_past_its_reply_bound_is_cancelled_and_answered(refs, sup, timers, monkeypatch):
    _, folder_id = refs
    monkeypatch.setattr(reference, "WORKER_REPLY_MAX_S", 0.0)
    monkeypatch.setattr(reference, "poll_job", lambda key: {"status": "running"})
    cancelled = []
    monkeypatch.setattr(reference, "cancel_job", cancelled.append)
    replies = _rpc(constants.RPC_INSPECT_SCENE, {"session_id": "session-1", "folder_id": folder_id,
                                                 "path": "kitchen.mixar"})
    assert _drive(timers, replies)[0]["error"]["code"] == "reference_timeout" and len(cancelled) == 1


def test_the_handshake_advertises_the_scene_capability():
    assert constants.SCENE_CAPABILITY == "context_folder_scene_v1"
    assert "reference" in protocol.JOB_KINDS
    handshake = (CHAT / "core/socket_connection.py").read_text()
    assert "SCENE_CAPABILITY as CONTEXT_FOLDER_SCENE_CAPABILITY" in handshake
    assert "                CONTEXT_FOLDER_SCENE_CAPABILITY,\n" in handshake
