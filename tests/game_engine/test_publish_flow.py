# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""A publish from the agent's call to the scene's record: the agent API, the
question on screen, the user's answer, the timer and the file handlers. The
upload is a stand-in (``test_publish_upload.py`` has the real one)."""

import contextlib
import json
import sys
import types
import uuid

import pytest

from mixar.modules.common.notifications.store import get_notification_store
from mixar.modules.game_engine.core import (
    agent_api, approvals, plain_reason, publish_api, publish_job, publish_state, publish_toasts, publish_worker,
)
from mixar.modules.game_engine.core.document import patch_document, stored_document

LINK = "https://play.mixar.test/api/play/aBcD1234/"


class Scene(dict):
    __eq__, __hash__ = object.__eq__, object.__hash__  # Blender compares by pointer

    def __init__(self, name, uid):
        super().__init__()
        self.name, self.session_uid, self.objects = name, uid, []


class Bpy:
    def __init__(self):
        self.scene = Scene("Scene", 11)
        self.timers, self.overrides = [], []
        self.presses = 1  # the user's, as wm_ui_control.cc counts them
        self.context = types.SimpleNamespace(
            scene=self.scene, temp_override=self._override, window_manager=types.SimpleNamespace(
                mixie_chat_is_logged_in=True, mixie_chat_session_expired=False,
                mixar_ui_generation=lambda: self.presses, mixar_ui_pending=lambda: 0,
                windows=[types.SimpleNamespace(scene=self.scene)]))
        self.data = types.SimpleNamespace(scenes=[self.scene])
        self.app = types.SimpleNamespace(
            background=False, use_event_simulate=False,
            handlers=types.SimpleNamespace(load_pre=[], undo_post=[], redo_post=[]),
            timers=types.SimpleNamespace(is_registered=lambda fn: fn in self.timers,
                                         register=lambda fn, **_kw: self.timers.append(fn)))

    @contextlib.contextmanager
    def _override(self, **members):
        self.overrides.append(members)
        yield

    def tick(self):
        """Run every timer once, as Blender does: None ends one."""
        for timer in list(self.timers):
            if timer() is None:
                self.timers.remove(timer)


class Build:
    def __init__(self, folder):
        self.info = types.SimpleNamespace(folder=folder, title="Canyon Run", build_id="build_1",
                                          files=[("index.html", 5, "aa"), ("scene.glb", 7, "bb")],
                                          stale=lambda _scene: self.changed)
        self.changed, self.error, self.asked = False, None, []

    def current(self, _scene=None):
        return self.info

    def mark(self, _scene):
        return f"game as of {self.changed}"

    def ensure(self, scene=None):
        self.asked.append(scene)
        return (None, dict(self.error)) if self.error else (self.info, {"ok": True})


class Service:
    """The host, answering at once."""

    def __init__(self):
        self.removed, self.fail = [], None

    def remove(self, share_id):
        if self.fail:
            raise self.fail
        self.removed.append(share_id)


@pytest.fixture
def app(monkeypatch, tmp_path):
    """Mixar with one scene, a signed-in user, and threads that run at ``app.work()``."""
    bpy = Bpy()
    monkeypatch.setitem(sys.modules, "bpy", bpy)
    monkeypatch.setattr(publish_job, "bpy", bpy)
    core = sys.modules["mixar.modules.game_engine.core"]
    bpy.build = Build(str(tmp_path / "secret-folder"))
    monkeypatch.setitem(sys.modules, "mixar.modules.game_engine.core.build", bpy.build)
    monkeypatch.setattr(core, "build", bpy.build, raising=False)
    bpy.now = 1000.0
    store = publish_state.PublishStore(clock=lambda: bpy.now)
    for module in (publish_state, publish_job, approvals):
        monkeypatch.setattr(module, "store", store)
    bpy.store = store
    for name, fresh in (("_generation", 0), ("_records", {}), ("_removal", {}), ("_removed", [])):
        monkeypatch.setattr(publish_job, name, fresh)
    bpy.service, bpy.threads = Service(), []
    monkeypatch.setattr(publish_api, "GameShareService", lambda: bpy.service)

    def start(target, *, name, args=()):
        bpy.threads.append((target, args))
        return True

    monkeypatch.setattr(publish_job, "start_daemon_thread", start)
    monkeypatch.setattr("mixar.modules.auth.core.auth.get_access_token",
                        lambda: pytest.fail("the credential store was read on the main thread"))
    bpy.guest = False
    monkeypatch.setattr("mixar.modules.auth.core.guest.is_guest", lambda: bpy.guest)
    bpy.rendering = False
    monkeypatch.setattr("mixar.modules.common.render_coordinator.core.busy", lambda: bpy.rendering)
    toasts = get_notification_store()
    toasts.clear_all()
    bpy.toast = lambda: next((i for i in toasts.get_visible() if i.id == publish_toasts.TOAST_ID), None)
    yield bpy
    toasts.clear_all()


def ask(app, **kwargs):
    reply = agent_api.start_game_publish(**kwargs)
    assert reply["ok"], reply
    return reply["publish_id"]


def press_publish(app, publish_id):
    """The dialog opens, the user presses its button, and that is what approves."""
    opened = approvals.mark_input()
    app.presses += 1
    return approvals.approve(publish_id, opened)


def approve(app):
    return publish_job.begin(press_publish(app, app.store.waiting().publish_id))


def go_live(app, share_id=None, url=LINK):
    record = {"share_id": share_id or str(uuid.uuid4()), "slug": "aBcD1234", "url": url}
    publish = app.store.running()
    assert app.store.begin_publishing(publish.publish_id)
    app.store.finish(publish.publish_id, "ready", record=record)
    app.tick()
    return record


def status(publish_id=""):
    return agent_api.game_publish_status(publish_id)


# -- asking --------------------------------------------------------------------------


def test_a_request_only_puts_the_question_on_screen(app):
    reply = agent_api.start_game_publish(title="  Canyon \n Run ")
    assert (reply["status"], reply["title"], reply["updates_existing"]) == ("awaiting_user_approval", "Canyon Run", False)
    assert app.threads == [], "nothing is uploaded before the user says so"
    toast = app.toast()
    assert "Canyon Run" in toast.title and toast.is_sticky and not toast.dismissible
    assert [(a.label, a.operator) for a in toast.actions] == [
        ("Publish", "mixar.game_publish_approve"), ("Cancel", "mixar.game_publish_cancel")]
    assert status(reply["publish_id"])["status"] == "awaiting_user_approval"


def test_the_title_defaults_to_the_games_and_is_what_the_host_will_keep(app):
    assert agent_api.start_game_publish()["title"] == "Canyon Run"
    assert len(agent_api.start_game_publish(title="x" * 200)["title"]) == 80


def test_the_backend_tool_can_send_its_params_as_one_dict(app):
    assert agent_api.start_game_publish({"title": "Dune", "update_existing": True})["title"] == "Dune"


@pytest.mark.parametrize("signed_in, expired, guest", [(False, False, False), (True, True, False), (True, False, True)])
def test_a_signed_out_user_or_a_guest_is_told_to_sign_in(app, signed_in, expired, guest):
    wm, app.guest = app.context.window_manager, guest
    wm.mixie_chat_is_logged_in, wm.mixie_chat_session_expired = signed_in, expired
    reply = agent_api.start_game_publish()
    assert (reply["ok"], reply["error_code"]) == (False, "login_required")
    assert app.toast() is None and app.build.asked == []


def test_a_sign_in_that_is_being_checked_is_not_a_missing_one(app, monkeypatch):
    monkeypatch.setitem(sys.modules, "mixar.modules.space_mixie_chat.ui.operators.auth_ops",
                        types.SimpleNamespace(_auth_check_started=True))
    app.context.window_manager.mixie_chat_is_logged_in = False
    assert agent_api.start_game_publish()["error_code"] == "not_ready" and app.toast() is None
    app.context.window_manager.mixie_chat_is_logged_in = True
    assert agent_api.start_game_publish()["ok"]


def test_a_background_process_has_nobody_to_ask(app):
    app.app.background = True
    assert agent_api.start_game_publish()["error_code"] == "no_window"


def test_a_game_that_does_not_build_is_never_asked_about(app):
    app.build.error = {"ok": False, "error": "The game was not built: no player", "errors": ["no player"]}
    reply = agent_api.start_game_publish()
    assert (reply["ok"], reply["error_code"], reply["errors"]) == (False, "build_failed", ["no player"])
    assert app.toast() is None


def test_a_newer_request_replaces_the_question(app):
    first, second = ask(app, title="One"), ask(app, title="Two")
    assert status(first)["status"] == "cancelled" and status(first)["error_code"] == "replaced"
    assert "Two" in app.toast().title and status(second)["status"] == "awaiting_user_approval"


def test_one_publish_at_a_time(app):
    ask(app)
    approve(app)
    reply = agent_api.start_game_publish()
    assert (reply["ok"], reply["error_code"]) == (False, "publish_running")
    assert agent_api.unpublish_game()["error_code"] == "publish_running"


# -- answering -----------------------------------------------------------------------


def test_the_approved_build_is_uploaded_and_its_link_kept_in_the_scene(app):
    publish_id = ask(app)
    assert approve(app)
    ((target, (job, service, store)),) = app.threads
    assert target is publish_worker.run and service is app.service and store is app.store
    assert (job.title, job.share_id, job.files) == ("Canyon Run", "", (("index.html", 5), ("scene.glb", 7)))
    assert status(publish_id)["status"] == "uploading"
    assert [a.operator for a in app.toast().actions] == ["mixar.game_publish_cancel"]
    record = go_live(app)
    assert stored_document(app.scene)["publish"] == record
    done = status(publish_id)
    assert (done["ok"], done["status"], done["progress"], done["url"]) == (True, "ready", 1.0, LINK)
    assert [(a.label, a.url) for a in app.toast().actions] == [("Open", LINK)]


def test_the_next_publish_updates_the_same_game(app):
    ask(app)
    approve(app)
    record = go_live(app)
    reply = agent_api.start_game_publish()
    assert reply["updates_existing"] is True and "replaces" in app.toast().body
    approve(app)
    assert app.threads[-1][1][0].share_id == record["share_id"]
    go_live(app, record["share_id"])
    assert agent_api.start_game_publish(update_existing=False)["updates_existing"] is False
    approve(app)
    assert app.threads[-1][1][0].share_id == ""


def test_a_share_id_that_is_not_one_is_ignored(app):
    """The record travels in the file, so it is whatever somebody wrote there."""
    patch_document(app.scene, {"publish": {"share_id": "../../users/me", "url": "file:///x"}})
    assert agent_api.start_game_publish()["updates_existing"] is False


def test_cancel_drops_the_question(app):
    publish_id = ask(app)
    assert publish_job.cancel_by_user()
    assert status(publish_id)["status"] == "cancelled" and app.toast() is None
    assert app.store.approve(publish_id) is None and app.threads == []


def test_an_unanswered_question_expires_and_leaves_the_screen(app):
    publish_id = ask(app)
    publish_job._expire(publish_id)  # too early
    assert app.toast() is not None
    app.now += 601
    publish_job._expire(publish_id)
    assert app.toast() is None
    late = status(publish_id)
    assert (late["status"], late["error_code"]) == ("expired", "expired")
    assert press_publish(app, publish_id) is None and app.threads == []


def test_an_old_expiry_leaves_a_newer_question_alone(app):
    first = ask(app)
    app.now += 590
    ask(app, title="Newer")
    app.now += 20
    publish_job._expire(first)
    assert "Newer" in app.toast().title


def test_an_approval_works_once(app):
    publish_id = ask(app)
    assert press_publish(app, publish_id) and press_publish(app, publish_id) is None


def test_a_changed_scene_is_built_again_before_it_is_uploaded(app):
    ask(app)
    patch_document(app.scene, {"title": "Canyon Run"})
    problem = "There is no player: run setup_vehicle or setup_character on it"
    app.build.error = {"ok": False, "error": f"The game was not built: {problem}", "errors": [problem]}
    assert approve(app) is False
    app.tick()
    done = status()
    assert (done["status"], done["error_code"]) == ("failed", "build_failed")
    assert problem in done["error"], "the agent needs it exactly"
    assert app.toast().body == plain_reason.NO_PLAYER, "the user is told in plain words"
    assert app.threads == []


def test_a_render_keeps_the_question_until_it_is_over(app):
    ask(app)
    waiting = app.store.waiting()
    app.rendering = True
    publish_job.check_can_build(waiting)  # the build is current: nothing to export
    app.build.changed = True
    with pytest.raises(publish_job.NotReady):
        publish_job.check_can_build(waiting)
    assert app.store.waiting() == waiting


def test_a_render_keeps_the_question_for_a_scene_no_window_shows(app):
    """Nothing evaluates such a scene beside a render, so a build that looks current may not be."""
    ask(app)
    waiting = app.store.waiting()
    app.context.window_manager.windows = [types.SimpleNamespace(scene=Scene("Other", 12))]
    publish_job.check_can_build(waiting)  # no render: the build can be checked, and made again
    app.rendering = True
    with pytest.raises(publish_job.NotReady):
        publish_job.check_can_build(waiting)
    app.context.window_manager.windows.append(types.SimpleNamespace(scene=app.scene))
    publish_job.check_can_build(waiting)
    assert app.store.waiting() == waiting


def test_the_scene_that_asked_is_published_whatever_tab_is_open(app):
    other = Scene("Other", 12)
    ask(app)
    app.data.scenes.append(other)
    app.context.scene = other
    app.scene.name = "Renamed"
    approve(app)
    assert app.build.asked[-1] is app.scene and app.overrides == [{"scene": app.scene}]
    record = go_live(app)
    assert stored_document(app.scene)["publish"] == record and stored_document(other) == {}


def test_a_deleted_scene_fails_the_publish(app):
    ask(app)
    app.data.scenes.clear()
    assert approve(app) is False
    app.tick()
    assert status()["error_code"] == "scene_gone"


def test_a_failure_reaches_the_user_and_the_agent(app):
    ask(app)
    approve(app)
    app.store.finish(app.store.running().publish_id,
                     **publish_worker.failure("{message}", {"message": "You have 20 shared games."}, "too_many_shares"))
    app.tick()
    done = status()
    assert (done["ok"], done["status"], done["error_code"]) == (True, "failed", "too_many_shares")
    assert app.toast().type.value == "error" and app.toast().body == "You have 20 shared games."
    assert "publish" not in stored_document(app.scene)


def test_no_outcome_is_lost_when_the_upload_ends_during_a_tick(app, monkeypatch):
    ask(app)
    approve(app)
    publish_id, real = app.store.running().publish_id, app.store.take_outcome

    def ends_just_after():
        found = real()
        app.store.finish(publish_id, "failed", error="x", error_code="x", toast=("x", {}))
        return found

    monkeypatch.setattr(app.store, "take_outcome", ends_just_after)
    assert publish_job._mirror() is not None, "the timer must come back for it"


# -- files and undo --------------------------------------------------------------------


def test_opening_another_file_drops_the_question_and_a_late_outcome(app):
    ask(app)
    publish_job.on_load_pre()
    assert status()["error_code"] == "file_closed" and app.toast() is None
    ask(app)
    approve(app)
    publish_job.on_load_pre()
    go_live(app)
    assert "publish" not in stored_document(app.scene), "the open file never asked for this link"
    assert status()["status"] == "ready" and app.toast().actions[0].url == LINK


def test_an_undo_does_not_lose_the_link(app):
    before = dict(app.scene)
    ask(app)
    approve(app)
    record = go_live(app)
    app.scene.clear()
    app.scene.update(before)
    publish_job.on_undo_redo()
    assert stored_document(app.scene)["publish"] == record


def test_the_handlers_are_registered_once(app):
    ask(app)
    ask(app)
    assert app.app.handlers.load_pre == [publish_job.on_load_pre]
    assert app.app.handlers.undo_post == app.app.handlers.redo_post == [publish_job.on_undo_redo]


# -- taking it down --------------------------------------------------------------------


def published(app):
    share_id = str(uuid.uuid4())
    patch_document(app.scene, {"title": "Kept", "publish": {"share_id": share_id, "slug": "s", "url": LINK}})
    return share_id


def run_thread(app):
    target, args = app.threads.pop()
    target(*args)
    app.tick()


def test_unpublish_takes_the_game_offline_and_forgets_it(app):
    share_id = published(app)
    before = dict(app.scene)
    assert agent_api.unpublish_game() == {"ok": True, "status": "unpublishing"}
    assert app.service.removed == [], "the request must not hold up the app"
    assert agent_api.unpublish_game()["status"] == "unpublishing" and len(app.threads) == 1
    run_thread(app)
    assert app.service.removed == [share_id]
    assert stored_document(app.scene) == {"title": "Kept"} and "offline" in app.toast().title
    assert agent_api.unpublish_game() == {"ok": True, "status": "offline"}
    app.scene.update(before)  # an undo must not bring the dead link back
    publish_job.on_undo_redo()
    assert "publish" not in stored_document(app.scene)


def test_a_game_already_gone_is_forgotten_too(app):
    published(app)
    app.service.fail = publish_api.PublishApiError("gone", code="not_found", status_code=404)
    agent_api.unpublish_game()
    run_thread(app)
    assert "publish" not in stored_document(app.scene)


def test_a_failed_unpublish_is_told_once_and_can_be_tried_again(app):
    published(app)
    app.service.fail = publish_api.PublishApiError("{message}", code="network", params={"message": "Offline (NET-1)"})
    agent_api.unpublish_game()
    run_thread(app)
    assert agent_api.unpublish_game() == {"ok": False, "error": "Offline (NET-1)", "error_code": "network"}
    assert "publish" in stored_document(app.scene)
    app.service.fail = None
    assert agent_api.unpublish_game()["status"] == "unpublishing"
    run_thread(app)
    assert "publish" not in stored_document(app.scene)


def test_unpublish_without_a_published_game(app):
    assert agent_api.unpublish_game()["error_code"] == "not_published"


# -- the shape of every answer -----------------------------------------------------------


def test_answers_are_json_and_name_no_path(app):
    answers = [agent_api.start_game_publish(), status(), status("pub_nope")]
    approve(app)
    answers += [status(), agent_api.start_game_publish()]
    go_live(app)
    answers += [status(), agent_api.unpublish_game()]
    text = json.dumps(answers)
    assert "secret-folder" not in text and "index.html" not in text
    for answer in answers:
        assert isinstance(answer["ok"], bool) and (answer["ok"] or (answer["error"] and answer["error_code"]))
    assert answers[2]["error_code"] == "unknown_publish"
