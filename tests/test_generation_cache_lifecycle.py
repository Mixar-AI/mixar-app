# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Lifecycle and authoritative-empty regression coverage for generation caches."""

import json
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from mixar.modules.testing.mock_bpy import install_bpy_mock

install_bpy_mock()

import bpy

bpy.types.Panel.bl_rna = SimpleNamespace(
    properties={"bl_space_type": SimpleNamespace(enum_items=[])}
)

from mixar.bootstrap import chat_generate_options_cache as CHAT_CACHE
from mixar.bootstrap import generation_catalog_cache as CATALOG_CACHE
from mixar.bootstrap.generation_catalog import storage as CATALOG_STORAGE
from mixar.modules.auth.core import auth as AUTH
from mixar.modules.common.api.response import APIResponse
from mixar.modules.common.api.services import generation_catalog_service as SERVICE


@pytest.fixture(autouse=True)
def _reset_cache_state(monkeypatch):
    """Keep module singletons deterministic across cache tests."""
    with CATALOG_CACHE._lock:
        CATALOG_CACHE._catalog = None
        CATALOG_CACHE._etag = None
        CATALOG_CACHE._cache_error = None
        CATALOG_CACHE._is_loading = False
        CATALOG_CACHE._refresh_pending = False
        CATALOG_CACHE._shutdown_requested = False
        CATALOG_CACHE._lifecycle_epoch += 1
    with CHAT_CACHE._lock:
        CHAT_CACHE._options_data = None
        CHAT_CACHE._etag = None
        CHAT_CACHE._cache_error = None
        CHAT_CACHE._is_loading = False
        CHAT_CACHE._refresh_pending = False
        CHAT_CACHE._shutdown_requested = False
        CHAT_CACHE._lifecycle_epoch += 1

    monkeypatch.setattr(AUTH, "get_access_token", lambda: "test-token")
    monkeypatch.setattr(CATALOG_CACHE, "_schedule_catalog_swapped", lambda: None)
    monkeypatch.setattr(CHAT_CACHE, "_schedule_redraw", lambda: None)


def _catalog_response(capabilities):
    return APIResponse(
        success=True,
        status_code=200,
        data={
            "data": {
                "catalog_version": "empty-v1",
                "capabilities": capabilities,
            }
        },
        headers={"ETag": '"empty-v1"'},
    )


def _chat_response(options):
    return APIResponse(
        success=True,
        status_code=200,
        data={
            "data": {
                "catalog_version": "empty-v1",
                "options": options,
            }
        },
        headers={"ETag": '"empty-v1"'},
    )


def test_generation_catalog_accepts_and_persists_authoritative_empty(monkeypatch):
    saved = []
    service = SimpleNamespace(get_catalog=lambda **_kwargs: _catalog_response([]))
    monkeypatch.setattr(SERVICE, "get_generation_catalog_service", lambda: service)
    monkeypatch.setattr(
        CATALOG_STORAGE,
        "save",
        lambda etag, data: saved.append((etag, data)),
    )

    CATALOG_CACHE._fetch_data_sync()

    assert CATALOG_CACHE.is_loaded() is True
    assert CATALOG_CACHE.get_capabilities() == []
    assert CATALOG_CACHE.get_cache_error() is None
    assert saved == [('"empty-v1"', {
        "catalog_version": "empty-v1",
        "capabilities": [],
    })]


def test_chat_options_accept_empty_and_do_not_resurrect_static_services(monkeypatch):
    saved = []
    service = SimpleNamespace(get_chat_options=lambda **_kwargs: _chat_response([]))
    monkeypatch.setattr(SERVICE, "get_generation_catalog_service", lambda: service)
    monkeypatch.setattr(
        CHAT_CACHE,
        "_save_to_disk",
        lambda etag, data: saved.append((etag, data)),
    )

    CHAT_CACHE._fetch_data_sync()

    assert CHAT_CACHE.is_loaded() is True
    assert CHAT_CACHE.get_options() == []
    assert CHAT_CACHE.get_service_keys() == []
    assert CHAT_CACHE.resolve_service_key("image_gen") == ""
    assert CHAT_CACHE.get_generate_type_enum_items()[0][0] == "NONE"
    assert CHAT_CACHE.get_cache_error() is None
    assert saved == [('"empty-v1"', {
        "catalog_version": "empty-v1",
        "options": [],
    })]


def test_logout_invalidates_inflight_generation_catalog_response(monkeypatch):
    entered = threading.Event()
    release = threading.Event()
    saved = []

    class BlockingService:
        @staticmethod
        def get_catalog(**_kwargs):
            entered.set()
            assert release.wait(2.0)
            return _catalog_response([{"key": "image_gen"}])

    monkeypatch.setattr(
        SERVICE, "get_generation_catalog_service", lambda: BlockingService()
    )
    monkeypatch.setattr(CATALOG_STORAGE, "delete", lambda: None)
    monkeypatch.setattr(
        CATALOG_STORAGE,
        "save",
        lambda etag, data: saved.append((etag, data)),
    )

    worker = threading.Thread(target=CATALOG_CACHE._fetch_data_sync)
    worker.start()
    assert entered.wait(1.0)
    CATALOG_CACHE.clear_generation_catalog_cache()
    release.set()
    worker.join(2.0)

    assert not worker.is_alive()
    assert CATALOG_CACHE.is_loaded() is False
    assert CATALOG_CACHE.is_cache_loading() is False
    assert saved == []


def test_logout_preserves_linked_moodboard_until_next_catalog(monkeypatch):
    # Other tests reinstall the bpy stub during collection. Patch the same
    # module the catalog callback imports when it walks the open scenes.
    import bpy as current_bpy

    from mixar.bootstrap.generation_catalog import consumers
    from mixar.modules.moodboard.core.node_graph import connect_to_next_input

    class Collection(list):
        """The two RNA collection methods used by schema and link updates."""

        def add(self):
            row = SimpleNamespace()
            self.append(row)
            return row

        def remove(self, index):
            del self[index]

    node = SimpleNamespace(
        node_id="card", action_type="IMAGE_GEN", service_key_id="image_gen",
        model_slug="chosen", schema_json="", input_sockets=Collection(),
        parameters=Collection(),
    )
    scene = SimpleNamespace(
        mixie_moodboard_action_nodes=[node], mixie_moodboard_links=Collection(),
        mixie_moodboard_images=[
            SimpleNamespace(node_id=name, image=SimpleNamespace(source="FILE"))
            for name in ("left", "right")
        ],
    )
    monkeypatch.setattr(current_bpy.data, "scenes", [scene], raising=False)
    monkeypatch.setattr(CATALOG_STORAGE, "delete", lambda: None)
    monkeypatch.setattr(CATALOG_STORAGE, "save", lambda etag, data: None)
    # Deliver the real catalog callbacks synchronously without a GUI loop.
    monkeypatch.setattr(CATALOG_CACHE.main_thread_inbox, "post", lambda cb: cb())
    monkeypatch.setattr(
        CATALOG_CACHE, "_schedule_catalog_swapped", CATALOG_CACHE._on_catalog_swapped
    )
    monkeypatch.setattr(CATALOG_CACHE, "trigger_ui_redraw", lambda: None)
    refreshed = set()
    monkeypatch.setattr(consumers, "_rebuild_parameter_engine", lambda: refreshed.add("engine"))
    monkeypatch.setattr(consumers, "_refresh_sidebar_tab_labels", lambda: refreshed.add("tabs"))

    def load_catalog(limit):
        service = {
            "key": "image_gen", "surface": "moodboard",
            "input_spec": {"inputs": [
                {"kind": "image", "name": "refs", "multiple": True, "max_count": limit}
            ]},
            "models": [
                {"slug": "default"},
                {"slug": "chosen", "parameters": {"seed": {"type": "integer", "default": 1}}},
            ],
        }
        response = _catalog_response([{"key": "image_gen", "services": [service]}])
        api = SimpleNamespace(get_catalog=lambda **_kwargs: response)
        monkeypatch.setattr(SERVICE, "get_generation_catalog_service", lambda: api)
        CATALOG_CACHE._fetch_data_sync()
        assert CATALOG_CACHE.is_loaded()

    load_catalog(2)
    node.parameters[0].value_integer = 42
    for item in scene.mixie_moodboard_images:
        connect_to_next_input(scene, item.node_id, node.node_id)
    links = [link.link_id for link in scene.mixie_moodboard_links]
    assert len(links) == 2
    schema = node.schema_json

    refreshed.clear()
    CATALOG_CACHE.clear_generation_catalog_cache()
    assert not CATALOG_CACHE.is_loaded()
    assert refreshed == {"engine", "tabs"}
    assert CATALOG_CACHE.get_model(node.service_key_id, node.model_slug) is None
    assert [link.link_id for link in scene.mixie_moodboard_links] == links
    assert node.model_slug == "chosen" and node.schema_json == schema
    assert len(node.input_sockets) == 2
    assert node.parameters[0].value_integer == 42

    # A real payload still refreshes the saved card and enforces changed limits.
    load_catalog(3)
    assert len(node.input_sockets) == 3
    assert [link.link_id for link in scene.mixie_moodboard_links] == links
    assert node.model_slug == "chosen" and node.parameters[0].value_integer == 42
    load_catalog(1)
    assert [link.link_id for link in scene.mixie_moodboard_links] == links[:1]


def test_missing_catalog_skips_scene_scan_but_empty_payload_refreshes(monkeypatch):
    import bpy as current_bpy

    from mixar.bootstrap.generation_catalog import consumers

    # Count scene walks instead of timing a machine-dependent large board.
    # An early exit inside the per-card loop would still visit every scene.
    scenes = MagicMock()
    monkeypatch.setattr(current_bpy.data, "scenes", scenes, raising=False)
    consumers._refresh_moodboard_nodes()
    scenes.__iter__.assert_not_called()

    # A server that disabled every capability is authoritative.
    monkeypatch.setattr(CATALOG_CACHE, "_catalog", {"capabilities": []})
    consumers._refresh_moodboard_nodes()
    scenes.__iter__.assert_called_once()


def test_logout_invalidates_inflight_chat_options_response(monkeypatch):
    entered = threading.Event()
    release = threading.Event()
    saved = []

    class BlockingService:
        @staticmethod
        def get_chat_options(**_kwargs):
            entered.set()
            assert release.wait(2.0)
            return _chat_response([{"service_key": "image_gen"}])

    monkeypatch.setattr(
        SERVICE, "get_generation_catalog_service", lambda: BlockingService()
    )
    monkeypatch.setattr(CHAT_CACHE, "_delete_disk_cache", lambda: None)
    monkeypatch.setattr(
        CHAT_CACHE,
        "_save_to_disk",
        lambda etag, data: saved.append((etag, data)),
    )

    worker = threading.Thread(target=CHAT_CACHE._fetch_data_sync)
    worker.start()
    assert entered.wait(1.0)
    CHAT_CACHE.clear_chat_generate_options_cache()
    release.set()
    worker.join(2.0)

    assert not worker.is_alive()
    assert CHAT_CACHE.is_loaded() is False
    assert CHAT_CACHE.is_cache_loading() is False
    assert saved == []


@pytest.mark.parametrize("cache, method, refresh, response", [
    (CATALOG_CACHE, "get_catalog", "refresh_generation_catalog_cache",
     lambda: _catalog_response([{"key": "image_gen"}])),
    (CHAT_CACHE, "get_chat_options", "refresh_chat_generate_options_cache",
     lambda: _chat_response([{"service_key": "image_gen"}])),
])
def test_a_refresh_asked_mid_fetch_runs_once_more_after_it(
        monkeypatch, cache, method, refresh, response, refresh_workers):
    """A UI-language switch asks for a refetch while a revalidation is in flight
    (sent with the old X-Mixar-Locale, answered 304): the ask must not be dropped,
    or the old language's server text stays until the next periodic check."""
    entered = threading.Event()
    release = threading.Event()
    second = threading.Event()
    calls = []

    def fetch(**_kwargs):
        calls.append(_kwargs)
        if len(calls) == 1:
            entered.set()
            assert release.wait(2.0)
            return APIResponse(success=True, status_code=304, data=None, headers={})
        second.set()
        return response()

    monkeypatch.setattr(SERVICE, "get_generation_catalog_service",
                        lambda: SimpleNamespace(**{method: fetch}))
    monkeypatch.setattr(CATALOG_STORAGE, "save", lambda *_a: None)
    monkeypatch.setattr(CHAT_CACHE, "_save_to_disk", lambda *_a: None)

    worker = threading.Thread(target=cache._fetch_data_sync)
    worker.start()
    assert entered.wait(1.0)
    getattr(cache, refresh)()  # e.g. the locale changed: dropped before the fix
    release.set()
    worker.join(2.0)
    assert second.wait(2.0)
    for _ in range(200):
        if not cache.is_cache_loading():
            break
        threading.Event().wait(0.01)
    assert len(calls) == 2
    assert cache.is_loaded() is True
    assert cache._refresh_pending is False


def test_catalog_storage_path_is_resolved_before_worker_persistence(
    monkeypatch, tmp_path: Path,
):
    monkeypatch.setattr(CATALOG_STORAGE, "_resolved_disk_path", None)
    monkeypatch.setattr(CATALOG_STORAGE, "_data_dir", lambda: str(tmp_path))

    expected = tmp_path / "generation_catalog.json"
    assert CATALOG_STORAGE.initialize_disk_path() == str(expected)

    def _must_not_resolve_on_worker():
        raise AssertionError("worker attempted to resolve Blender user resource")

    monkeypatch.setattr(CATALOG_STORAGE, "_data_dir", _must_not_resolve_on_worker)
    thread = threading.Thread(
        target=CATALOG_STORAGE.save,
        args=('"etag"', {"catalog_version": "v1", "capabilities": []}),
    )
    thread.start()
    thread.join(2.0)

    assert not thread.is_alive()
    assert json.loads(expected.read_text(encoding="utf-8"))["data"][
        "capabilities"
    ] == []
