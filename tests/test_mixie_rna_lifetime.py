# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native UI must reject expired PropertyGroups before RNA builds an item pointer."""
from pathlib import Path

EDITORS = Path(__file__).resolve().parents[1] / "src/source/blender/editors"
CHAT = EDITORS / "space_mixie_chat"
BUBBLE = EDITORS / "space_agent_bubble"


def test_private_type_positions_are_revalidated_after_unregister():
    guard = (EDITORS / "include/ED_mixie_rna.hh").read_text()
    assert "RNA_struct_find(" not in guard
    assert "RNA_property_collection_lookup_int(&root, types, index" in guard
    assert "at(positions.lookup_default(target, -1)) == target" in guard
    assert guard.index("RNA_property_type(prop) != expected") < guard.index(
        "registered(RNA_property_pointer_type(owner, prop))")
    state = (BUBBLE / "agent_ui_state.cc").read_text()
    for owner in ("CTX_data_scene", "CTX_wm_manager"):
        assert f"mixie_rna::current({owner}(C))" in state
    for field in ("mixie_chat_messages", "step_items", "mixar_marks"):
        assert f'"{field}", PROP_COLLECTION' in state
    assert state.index('"content", PROP_STRING') < state.index("RNA_property_string_length(&item")


def test_chat_and_queue_readers_share_the_guard():
    for suffix in ("messages", "asset_picker", "code_copy", "prompt_history", "selection"):
        reader = (CHAT / f"mixie_chat_{suffix}.cc").read_text()
        assert 'mixie_rna::property(&scene_ptr, "mixie_chat_messages", PROP_COLLECTION)' in reader
    for suffix in ("state", "queue_data", "generations_data", "pane_kit_feedback"):
        reader = (BUBBLE / f"agent_ui_{suffix}.cc").read_text()
        assert reader.index('"mixie_queue", PROP_POINTER') < reader.index(
            "RNA_property_pointer_get(&wm_ptr") < reader.index('"items", PROP_COLLECTION')


def test_replacement_message_schema_is_bound_before_cached_reads():
    draw = (CHAT / "mixie_chat_messages.cc").read_text()
    assert draw.index("mixie_chat_clear_property_caches();") < draw.index(
        "init_message_property_cache(&first)") < draw.index("g_msg_props.feedback_visible")
    assert "rt->prev_msg_props != g_msg_props" in draw
    layout = (CHAT / "mixie_chat_messages_layout.cc").read_text()
    assert "rt->prev_msg_props = g_msg_props;" in layout
    props = (CHAT / "mixie_chat_props.cc").read_text()
    assert "RNA_struct_find_property(" not in props
    for name in ("content", "delivery_hint", "text"):
        assert f'mixie_rna::property(msg_ptr, "{name}", PROP_STRING)' in props
