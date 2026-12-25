# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Viewport feedback capture, ownership and stale geometry."""
from collections import OrderedDict
from types import SimpleNamespace as NS

from mixar.modules.scribble_mark.core import feedback, feedback_context as facts


def draft():
    d = feedback.Draft.__new__(feedback.Draft)
    d.live = True
    d.new_pin = False
    d.info = {"frame": 4, "v": 1}
    d.frame, d.annotated = "mixar_mark_frame_a", "mixar_mark_frame_annotated_b"
    d.view, d.camera = "feedback:" + d.frame, {"image_w": 800, "image_h": 600}
    d.stale, d.previous, d.adjust = False, "", []
    d.active, d.text = 1, ["overall", ""]
    d.marks = [dict(id=1, view=d.view, pin=1, resolved=dict(objects=[dict(name="Shade")]))]
    d.notes = [dict(id=1, kind="move", object={"name": "Shade"}, base_face=dict(face=1),
                    destination=[1, 2, 3])]
    return d


def test_same_instruction_across_views_is_one_caption_with_two_agent_targets():
    d = draft()
    d.notes = [dict(id=i, kind="point") for i in (1, 2)]
    d.marks.append(dict(d.marks[0], id=2, pin=2, view='feedback:other'))
    d.text = ["", "", "add damage"]
    scene = NS(mixie_chat_input="add damage", frame_current=4, objects={})
    assert d.chat_text(scene) == "add damage"
    assert d.message(scene).splitlines() == [
        "View 1 · #1 (Shade) [point] add damage",
        "View 2 · #2 (Shade) [point] add damage",
    ]
    assert [n["text"] for n in facts.packet(scene, d)["feedback"]["notes"]] == ["add damage"] * 2
    scene.mixie_chat_input = "keep the edge sharp"
    assert d.chat_text(scene) == "1. keep the edge sharp\n2. add damage"
    d.text[0] = "Light wear"
    assert d.chat_text(scene) == "Light wear\n1. keep the edge sharp\n2. add damage"


def test_chat_caption_keeps_user_words_and_supplies_missing_tool_names():
    d = draft()
    d.text = ["", ""]
    scene = NS(mixie_chat_input="Move [point] to Cube #1")
    assert d.chat_text(scene) == scene.mixie_chat_input
    scene.mixie_chat_input = ""
    for kind, label in (("move", "Move here"), ("keep", "Keep unchanged"),
                        ("outline", "New outline"), ("point", "Marked area")):
        d.notes[0]["kind"] = kind
        assert d.chat_text(scene) == label
    d.text = ["", "", ""]
    d.notes.append(dict(id=2, kind="keep"))
    assert d.chat_text(scene) == "1. Marked area\n2. Keep unchanged"


def test_unchanged_detached_preview_retains_context_until_edited():
    d = draft()
    d.text = ["", ""]
    scene = NS(mixie_chat_input="higher")
    d.images = NS(records={"a": None}, attach=lambda *args: True)
    assert d.preview(scene)
    assert not d.live and d.preview_text == scene.mixie_chat_input == "higher"
    assert d.message(scene) == "#1 (Shade) [move] higher"
    scene.mixie_chat_input = "a little lower"
    assert d.chat_text(scene) == d.message(scene) == "a little lower"


def test_replaced_target_loses_geometry_without_losing_the_note():
    d = draft()
    scene = NS(mixie_chat_input="wider", frame_current=4, objects={})
    assert "wider" in d.message(scene)
    packet = facts.packet(scene, d)
    note = packet["feedback"]["notes"][0]
    assert note["text"] == "wider" and note["stale"]
    assert not {"base_face", "destination"} & note.keys()
    assert "resolved" not in packet["marks"][0]
    assert "resolved" in d.marks[0]


def test_edited_preview_does_not_send_original_words():
    d = draft()
    d.live, d.preview_text = False, "wider"
    d.text[1] = "wider"
    scene = NS(mixie_chat_input="narrower", frame_current=4, objects={})
    assert d.message(scene) == "narrower"
    assert "text" not in facts.packet(scene, d)["feedback"]["notes"][0]


def test_scene_rna_edits_keep_the_second_pin_resolvable(monkeypatch):
    d, scene = draft(), NS(session_uid=7)
    monkeypatch.setitem(feedback._drafts, 7, d)
    update = NS(id=NS(id_type="SCENE"), is_updated_geometry=True, is_updated_transform=True)
    graph = NS(updates=[update])
    feedback._scene_changed(scene, graph)
    assert not d.stale
    update.id.id_type = "MESH"
    feedback._scene_changed(scene, graph)
    assert d.stale


def test_view_precedes_references_without_displacing_one(monkeypatch):
    d = draft()
    style = NS(scribble_view="", image_path="style")
    annotation = NS(scribble_view=d.view, image_path=d.annotated)
    scene = NS(mixie_chat_pending_attachments=[style, annotation])
    assert [x.image_path for x in feedback.outgoing(scene, d)] == [d.annotated, d.frame, "style"]
    monkeypatch.setattr(feedback, "MAX_ATTACHMENTS_PER_MESSAGE", 2)
    assert feedback.outgoing(scene, d) == [annotation, style]
    assert scene.mixie_chat_pending_attachments == [style, annotation]


def test_unsupported_routes_keep_the_draft(monkeypatch):
    scene = NS(session_uid=7, mixie_chat_mode="AGENT", mixie_session_id="new")
    d = draft()
    d.session = "old"
    monkeypatch.setitem(feedback._drafts, 7, d)
    assert feedback.prepare(scene, None, False, "")
    d.session = "new"
    assert feedback.prepare(scene, None, True, "")
    assert feedback.current(scene) is d


def test_recent_edits_are_scoped_bounded_and_successful(monkeypatch):
    monkeypatch.setattr(facts, "_recent", OrderedDict())
    scene = NS(session_uid=4, mixie_session_id="chat")
    facts.remember(scene, dict(success=True, created_objects=["A", "A"], modified_objects=["B"]))
    facts.remember(scene, dict(success=False, modified_objects=["Other"]))
    assert facts._recent == {(4, "chat"): ["A", "B"]}
    facts.remember(scene, dict(success=True, modified_objects=list("ABCDEFGHI")))
    assert facts._recent[(4, "chat")] == list("ABCDEF")


def test_adjacent_comments_stay_separately_clickable():
    from mixar.modules.scribble_mark.core.feedback_pins import at, pins
    marks = [dict(pin=i, region=dict(anchor=(.995, .999))) for i in range(1, 9)]
    layout = list(pins(marks, 900, 600, 1, top=60))
    for index, x, y, r in layout:
        assert r <= x <= 900-r and r <= y <= 540-r
        assert at(layout, (x, y)) == index
    assert all(mark["region"]["anchor"] == (.995, .999) for mark in marks)


def test_enter_keeps_comment_and_whole_view_separate(monkeypatch):
    from mixar.modules.space_mixie_chat.core import scribble
    monkeypatch.setattr(scribble, 'redraw_chat', lambda: None)
    monkeypatch.setattr(scribble, 'release_composer', lambda: None)
    monkeypatch.setattr(feedback, 'busy', lambda: False)
    d, scene = draft(), NS(mixie_chat_input="narrower")
    d.save_comment(scene)
    d.save_comment(scene)
    assert d.live and d.active == 0 and d.saved
    assert d.text == ['overall', 'narrower']
    assert scene.mixie_chat_input == 'overall'
    d.select(scene, 1)
    assert not d.saved and scene.mixie_chat_input == 'narrower'


def _edit_pin(monkeypatch):
    from mixar.modules.space_mixie_chat.core import scribble
    from unittest.mock import Mock
    monkeypatch.setattr(scribble, "release_composer", Mock())
    monkeypatch.setattr(scribble, "redraw_chat", Mock())
    monkeypatch.setattr(feedback, "busy", lambda: False)
    monkeypatch.setattr(feedback.overlay, "pop_settled", Mock())
    d = draft()
    d.new_pin = True
    d.original = d.text[0]
    d.images = Mock()
    d.notes[0]["kind"] = d.marks[0]["gesture"] = "point"
    return d, NS(mixie_chat_input="")


def test_empty_tap_does_not_become_an_annotation_on_enter(monkeypatch):
    d, scene = _edit_pin(monkeypatch)
    scene.mixie_chat_input = "  "
    assert d.empty_tap(scene)
    d.save_comment(scene)
    assert d.live and not d.active and not d.new_pin
    assert not d.notes and not d.marks and d.text == ["overall"]
    assert scene.mixie_chat_input == "overall"
    d.images.update.assert_called_once_with([])
    feedback.overlay.pop_settled.assert_called_once_with()


def test_cancel_new_comment_never_moves_its_words_to_the_whole_view(monkeypatch):
    d, scene = _edit_pin(monkeypatch)
    scene.mixie_chat_input = "discard these words"
    d.cancel_comment(scene)
    assert d.live and not d.active and not d.new_pin
    assert not d.notes and not d.marks and d.text == ["overall"]
    assert d.message(scene) == "overall"


def test_escape_restores_saved_comment_without_dropping_its_pin(monkeypatch):
    d, scene = _edit_pin(monkeypatch)
    scene.mixie_chat_input = "keep this"
    d.save_comment(scene)
    d.select(scene, 1)
    scene.mixie_chat_input = "temporary edit"
    d.select(scene, 1)
    d.cancel_comment(scene)
    assert d.live and d.saved and not d.active and len(d.marks) == 1
    assert d.text == ["overall", "keep this"]
    assert scene.mixie_chat_input == "overall"
    feedback.overlay.pop_settled.assert_not_called()


def test_blank_click_does_not_erase_meaningful_ink(monkeypatch):
    for gesture, kind in [("circle", "point"), ("stroke", "outline"), ("point", "keep")]:
        d, scene = _edit_pin(monkeypatch)
        d.marks[0]["gesture"], d.notes[0]["kind"] = gesture, kind
        assert not d.drop_empty_tap(scene)
        d.save_comment(scene)
        assert len(d.marks) == len(d.notes) == 1
        assert not d.active and d.live


def test_escape_key_repeat_cannot_discard_another_layer(feedback_modal):
    m = feedback_modal
    assert m.handle(NS(type="ESC", value="PRESS", is_repeat=True)) == {"RUNNING_MODAL"}
    m.op._dispatch.assert_not_called()
    m.op._finish.assert_not_called()
