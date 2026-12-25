# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Viewport feedback stays in memory until submitted, scoped to one scene and chat."""
from types import SimpleNamespace

from mixar.modules.common.i18n import iface_, rpt_
from mixar.modules.space_mixie_chat.constants import MAX_ATTACHMENTS_PER_MESSAGE
from . import feedback_bar, feedback_images, feedback_context as facts, feedback_views, freeze, overlay

_drafts = {}
_last = {}
PREFIX = 'feedback:'
MAX_PINS = 8


def current(scene):
    return _drafts.get(getattr(scene, 'session_uid', None))


def reset():
    _drafts.clear()
    _watch_changes()
    _last.clear()
    facts._recent.clear()


def _scene_changed(scene, depsgraph):
    draft = current(scene)
    if not draft or draft.stale:
        return
    # Composer RNA tags the scene, which can mark whole ID types as updated.
    # Inspect the actual change set so typing never invalidates the next tap.
    for update in depsgraph.updates:
        if update.id.id_type in {'MESH', 'OBJECT'} and (
                update.is_updated_geometry or update.is_updated_transform):
            draft.stale = True
            break


def _watch_changes():
    import bpy
    handlers = bpy.app.handlers.depsgraph_update_post
    if _drafts and _scene_changed not in handlers:
        handlers.append(_scene_changed)
    elif not _drafts and _scene_changed in handlers:
        handlers.remove(_scene_changed)


def busy():
    from mixar.modules.space_mixie_chat.core import voice, scribble
    return voice.is_listening() or scribble.is_busy()


def redraw(context, draft):
    overlay.tag_redraw()


class Draft:
    def __init__(self, context, area, region, rv):
        scene = context.scene
        self.uid = scene.session_uid
        self.session = scene.mixie_session_id
        self.area, self.region = area.as_pointer(), region.as_pointer()
        self.images = feedback_views.Views(rv)
        self.matrix = list(self.images.last_camera)
        self.camera = facts.camera(area, region, rv)
        self.frame = self.annotated = ''
        self.view = self.images.owner
        self.hover_target = None
        self.hover_time = 0
        self.hidden = set()
        self.marks, self.notes = [], []
        self.text = [scene.mixie_chat_input]
        self.active = 0
        self.new_pin = False
        self.confirm_discard = False
        self.bar = feedback_bar.Bar()
        self.mode = 'point'
        self.live = True
        self.saved = False
        self.stale = self.before = self.writing = self.waiting = False
        self.writing_strokes = []
        self.original = scene.mixie_chat_input
        self.previous = ''
        self.prior = []
        self.adjust = []
        self.retarget = False
        last = _last.get(self.uid)
        if (last and last[0] == self.session and last[1] == self.matrix and
                last[2] == (region.width, region.height) and freeze.get_image(last[3])):
            self.previous = last[3]
            self.prior = last[4]
        self.pending = self.preview_text = ""

    def start(self, scene):
        _drafts[self.uid] = self
        _watch_changes()

    def empty_tap(self, scene):
        """A click suggests a location. An intentional ink stroke can stand alone."""
        return (self.new_pin and self.notes[-1]['kind'] == 'point'
                and self.marks[-1]['gesture'] == 'point' and not scene.mixie_chat_input.strip())

    def _remove_last(self):
        self.marks.pop()
        self.notes.pop()
        words = self.text.pop()
        self.images.update(self.marks)
        self.images.sync(self)
        overlay.pop_settled()
        return words

    def cancel_comment(self, scene):
        """Roll back just this edit, without moving its words into the whole view."""
        self.select(scene, 0, cancel=True)
        self.saved = bool(self.marks or self.text[0] != self.original)

    def drop_empty_tap(self, scene):
        if self.empty_tap(scene):
            self.cancel_comment(scene)
            return True
        return False

    def select(self, scene, index, *, cancel=False):
        from mixar.modules.space_mixie_chat.core import scribble
        if index == self.active and self.active:
            return
        scribble.release_composer()
        if self.new_pin and (cancel or self.empty_tap(scene)):
            self._remove_last()
        elif not cancel:
            self.text[self.active] = scene.mixie_chat_input
        self.new_pin = False
        self.confirm_discard = False
        self.retarget = False
        self.saved = False
        self.active = index
        scene.mixie_chat_input = self.text[index]
        scribble.redraw_chat()

    def save_comment(self, scene):
        """Store this note locally. Only explicit Send can dispatch a feedback turn."""
        if busy():
            return
        self.select(scene, 0)
        self.saved = bool(self.marks or self.text[0].strip())

    def add(self, context, region, rv, points):
        from mixar.modules.space_mixie_chat.core import voice
        scene = context.scene
        replace = self.retarget or self.empty_tap(scene)
        index = self.active if replace else len(self.marks) + 1
        if index > MAX_PINS:
            return False
        capture = self.images.ensure(context, self)
        if not capture:
            return None
        mark, note = facts.pin(context, region, rv, points, index, capture.view,
                               self.mode, overlay.ui_scale(), self.stale)
        if replace:
            self.retarget = False
            self.marks[index-1] = mark
            self.notes[index-1] = note
            overlay.reset_ink()
            for m in self.marks:
                overlay.push_settled([[(u*region.width, v*region.height) for u,v in stroke]
                                      for stroke in m['strokes']])
        else:
            self.new_pin = False
            self.marks.append(mark)
            self.notes.append(note)
            self.text.append('')
            if not busy() or (voice.is_listening() and not scene.mixie_chat_input):
                self.select(scene, index)
                self.new_pin = True
            overlay.push_settled([points])
        self.images.update(self.marks)
        self.images.sync(self)
        self.hidden.discard(index)
        redraw(context, self)
        return True

    def undo(self, context):
        if not self.marks or busy():
            return
        scene = context.scene
        if self.drop_empty_tap(scene):
            return
        self.select(scene, 0 if self.text[-1] or self.active == len(self.marks) else self.active)
        words = self._remove_last()
        if words:
            scene.mixie_chat_input = (scene.mixie_chat_input + ' ' + words).strip()
        redraw(context, self)

    def chat_text(self, scene):
        """Keep the editable preview, transcript and checkpoint in the user's words."""
        if not self.live:
            return scene.mixie_chat_input.strip()
        self.text[self.active] = scene.mixie_chat_input
        overall = self.text[0].strip()
        lines = [overall] if overall else []
        comments = [words.strip() for words in self.text[1:]]
        if comments:
            # Repeating the same instruction across angles needs only one caption.
            # The packet and the agent prompt still carry every individual pin.
            if comments[0] and len(set(comments)) == 1 and len({n['kind'] for n in self.notes}) == 1:
                lines.append(comments[0])
            else:
                labels = {'point': iface_("Marked area"), 'move': iface_("Move here"),
                          'outline': iface_("New outline"), 'keep': iface_("Keep unchanged")}
                for i, (note, words) in enumerate(zip(self.notes, comments), 1):
                    caption = words or labels[note['kind']]
                    if len(comments) > 1:
                        caption = iface_("{number}. {comment}").format(number=i, comment=caption)
                    lines.append(caption)
        self.preview_text = "\n".join(lines)
        return self.preview_text

    def message(self, scene):
        """Agent-only prompt. Respect edits to a detached preview, including clearing it."""
        if self.live:
            self.text[self.active] = scene.mixie_chat_input
        elif scene.mixie_chat_input != self.preview_text:
            return scene.mixie_chat_input.strip()
        lines = [self.text[0].strip()] if self.text[0].strip() else []
        if self.adjust and lines and not self.stale:
            lines.insert(0, "Follow up on the previous edit to " +
                         ", ".join(item["name"] for item in self.adjust) + ".")
        angles = list(dict.fromkeys(m.get('view') for m in self.marks))
        for i, note in enumerate(self.notes, 1):
            label = facts.target(self.marks[i-1]) if not self.stale else ""
            words = self.text[i].strip()
            mode = note['kind']
            if mode != 'point' or words:
                scope = f" ({label})" if label else ""
                angle = (f"View {angles.index(self.marks[i-1]['view']) + 1} · "
                         if len(angles) > 1 else "")
                lines.append(f"{angle}#{i}{scope} [{mode}] {words}".strip())
        return "\n".join(lines)

    def attach(self, scene):
        return self.images.attach(scene, self, MAX_ATTACHMENTS_PER_MESSAGE)

    def preview(self, scene):
        if self.live:
            if not self.images.records:
                import bpy
                if not self.images.ensure(bpy.context, self):
                    return False
            if not self.attach(scene):
                return False
            scene.mixie_chat_input = self.chat_text(scene)
            self.live = False
        return True


def discard(scene, wm):
    draft = _drafts.pop(scene.session_uid, None)
    if not draft:
        return
    _watch_changes()
    if draft.live or scene.mixie_chat_input == draft.preview_text:
        scene.mixie_chat_input = draft.original
    if draft.live:
        wm.mixar_feedback_armed = False
    pending = scene.mixie_chat_pending_attachments
    for i in reversed(range(len(pending))):
        if pending[i].scribble_view == draft.images.owner:
            pending.remove(i)
    draft.live = False
    draft.waiting = False
    draft.pending = ''
    draft.images.release()


def forget(scene, wm):
    discard(scene, wm)
    previous = _last.pop(scene.session_uid, None)
    if previous and previous[5]:
        freeze.release(previous[3])
    facts._recent.pop((scene.session_uid, scene.mixie_session_id), None)


def restore(scene, draft):
    draft.live = False
    draft.session = scene.mixie_session_id
    previous = _last.get(scene.session_uid)
    if previous and previous[3] == draft.frame:
        _last.pop(scene.session_uid)
    _drafts.setdefault(scene.session_uid, draft)
    _watch_changes()


def sent(scene):
    draft = _drafts.pop(getattr(scene, "session_uid", None), None)
    if not draft:
        return
    draft.live = False
    _watch_changes()
    previous = _last.get(draft.uid)
    if previous and previous[5]:
        freeze.release(previous[3])
    draft.images.sent()
    targets = {n['object']['uid']: n['object'] for n in draft.notes
               if n.get('object') and n['kind'] != 'keep'}
    _last[draft.uid] = (scene.mixie_session_id, draft.matrix,
                       (draft.camera['image_w'], draft.camera['image_h']), draft.frame,
                       list(targets.values()) or draft.adjust, bool(draft.annotated))


def prepare(scene, wm, plain, override):
    draft = current(scene)
    if not draft:
        return ''
    if (plain or override or scene.mixie_chat_mode != 'AGENT' or
            draft.session != scene.mixie_session_id):
        return rpt_("Finish or discard viewport feedback in the original chat first.")
    if draft.writing_strokes or draft.writing:
        return rpt_("Finish writing the note first.")
    if draft.waiting:
        return rpt_("Feedback is waiting for the current task.")
    if not draft.attach(scene):
        return rpt_("Could not prepare feedback. Free an attachment slot or retry.")
    return ''


def outgoing(scene, draft):
    pending = list(scene.mixie_chat_pending_attachments)
    images = getattr(draft, 'images', None)
    owner = images.owner if images else draft.view
    pending.sort(key=lambda a: a.scribble_view != owner)
    if (draft.annotated and (not images or len(images.records) == 1)
            and len(pending) < MAX_ATTACHMENTS_PER_MESSAGE):
        pending.insert(1, SimpleNamespace(image_source='BLEND_DATA', image_path=draft.frame,
                                          display_name=draft.frame, imported_object_names=''))
    return pending


def wait_for_run(scene, draft):
    """While opening, keep the entire draft. Never pass just its words to held_sends."""
    import bpy
    from mixar.modules.space_mixie_chat.core import held_sends
    from mixar.modules.space_mixie_chat.core.session import get_session_manager
    import time
    deadline = time.monotonic() + 20
    draft.waiting = True
    redraw(bpy.context, draft)
    expected = (scene.mixie_chat_input, tuple(a.image_path for a in scene.mixie_chat_pending_attachments))

    def poll():
        owner = next((s for s in bpy.data.scenes if s.session_uid == draft.uid), None)
        if not draft.waiting or owner is None or current(owner) is not draft:
            return None
        if (time.monotonic() < deadline and owner.mixie_session_id == draft.session and
                expected == (owner.mixie_chat_input, tuple(a.image_path for a in owner.mixie_chat_pending_attachments))):
            if held_sends.should_hold(owner):
                return 0.25
            draft.waiting = False
            if get_session_manager().run_open(owner) and bpy.context.scene == owner:
                bpy.ops.mixie_chat.send_message()
        draft.waiting = False
        redraw(bpy.context, draft)
        return None

    bpy.app.timers.register(poll, first_interval=0.25)
