# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Nobody but the user can approve a publish: not an agent script, not a
background process, not an MCP client holding the mouse. The guard, the
operators (their real code, on a stand-in for Blender's base class), and the
sandbox an agent script runs in."""

import builtins
import importlib.util
import sys
import types
from pathlib import Path

import pytest

from mixar.modules.common.notifications.store import get_notification_store
from mixar.modules.game_engine.core import approvals, publish_job, publish_state, publish_toasts
from mixar.modules.space_mixie_chat.core import sandbox_denylist
from mixar.modules.space_mixie_chat.core.sandbox_import import make_restricted_import

MODULE = Path(approvals.__file__).parents[1]


@pytest.fixture
def bpy(monkeypatch):
    """The app, with ``presses`` and ``pending`` as ``wm_ui_control.cc`` counts them."""
    fake = types.SimpleNamespace(app=types.SimpleNamespace(background=False, use_event_simulate=False),
                                 types=types.SimpleNamespace(Operator=object), presses=1, pending=0)
    fake.context = types.SimpleNamespace(window_manager=types.SimpleNamespace(
        mixar_ui_generation=lambda: fake.presses, mixar_ui_pending=lambda: fake.pending))
    monkeypatch.setitem(sys.modules, "bpy", fake)
    monkeypatch.setattr("mixar.modules.common.ui_control.core.ownership.active", lambda: False)
    return fake


@pytest.fixture
def approve(bpy):
    """The dialog opened, the user pressed its button, and ``approve`` ran."""
    def approve(publish_id, run=lambda function, *args: function(*args)):
        opened = approvals.mark_input()
        bpy.presses += 1
        return run(approvals.approve, publish_id, opened)

    return approve


@pytest.fixture
def store(monkeypatch):
    store = publish_state.PublishStore()
    for module in (approvals, publish_state, publish_job):
        monkeypatch.setattr(module, "store", store)
    yield store
    get_notification_store().clear_all()


@pytest.fixture
def waiting(store):
    return store.request("Canyon Run", 1, 0, game="as asked")


def as_agent_script(function, *args):
    """Call it with an agent script on the stack, as the executor runs one."""
    namespace = {"function": function, "args": args}
    exec(compile("result = function(*args)", "<agent_script>", "exec"), namespace)  # noqa: S102
    return namespace["result"]


# -- the guard ---------------------------------------------------------------------


def test_the_user_can_approve(approve, store, waiting):
    assert approve(waiting.publish_id).status == "uploading"


def test_an_agent_script_cannot(approve, store, waiting):
    with pytest.raises(approvals.NotTheUser, match="not a script"):
        approve(waiting.publish_id, run=as_agent_script)
    assert store.waiting() == waiting, "the question stays for the user"


def test_a_background_process_cannot(bpy, approve, store, waiting):
    bpy.app.background = True
    with pytest.raises(approvals.NotTheUser, match="Mixar window"):
        approve(waiting.publish_id)
    assert store.waiting() == waiting


@pytest.mark.parametrize("state", [lambda: True, lambda: 1 / 0])
def test_an_app_driving_the_mouse_cannot(approve, store, waiting, monkeypatch, state):
    monkeypatch.setattr("mixar.modules.common.ui_control.core.ownership.active", state)
    with pytest.raises(approvals.NotTheUser, match="Another app"):
        approve(waiting.publish_id)
    assert store.waiting() == waiting


# -- the operators --------------------------------------------------------------------


@pytest.fixture
def ops(bpy, store, monkeypatch):
    name = "mixar.modules.game_engine.ui.operators.game_publish_ops"
    for package, path in (("mixar.modules.game_engine.ui", MODULE / "ui"),
                          ("mixar.modules.game_engine.ui.operators", MODULE / "ui" / "operators")):
        holder = types.ModuleType(package)
        holder.__path__ = [str(path)]
        monkeypatch.setitem(sys.modules, package, holder)
    spec = importlib.util.spec_from_file_location(name, MODULE / "ui" / "operators" / "game_publish_ops.py")
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, name, module)
    spec.loader.exec_module(module)
    module.began, module.dialogs = [], []
    monkeypatch.setattr(publish_job, "begin", lambda publish: module.began.append(publish.publish_id) or True)
    monkeypatch.setattr(publish_job, "check_can_build", lambda _publish: None)
    module.game = "as asked"
    monkeypatch.setattr(publish_job, "game_now", lambda _publish: module.game)

    def confirm(operator, event, **options):
        module.dialogs.append(options)
        bpy.presses += 1  # the user's next press: the dialog's button, unless a test says otherwise
        return {"RUNNING_MODAL"}

    module.context = types.SimpleNamespace(window_manager=types.SimpleNamespace(invoke_confirm=confirm))

    def press(cls=module.MIXAR_OT_game_publish_approve):
        operator = cls()
        operator.reports = []
        operator.report = lambda kind, text: operator.reports.append((*kind, text))
        return operator

    module.press = press
    return module


def test_the_toast_opens_a_dialog_and_the_dialog_approves(ops, waiting):
    operator = ops.press()
    assert operator.invoke(ops.context, None) == {"RUNNING_MODAL"}
    assert ops.began == [], "the toast alone publishes nothing"
    (dialog,) = ops.dialogs
    assert "Canyon Run" in dialog["title"] and "Anyone with the link" in dialog["message"]
    assert (dialog["confirm_text"], dialog["translate"]) == ("Publish", False)
    assert operator.execute(ops.context) == {"FINISHED"} and ops.began == [waiting.publish_id]
    assert operator.execute(ops.context) == {"CANCELLED"} and len(ops.began) == 1


def test_an_update_says_what_it_replaces(ops, store):
    store.request("Canyon Run", 1, 0, "5f0c2a7e-1111-4222-8333-444455556666")
    ops.press().invoke(ops.context, None)
    assert "replaces the version" in ops.dialogs[0]["message"]


def test_calling_it_without_the_dialog_approves_nothing(ops, store, waiting):
    """``bpy.ops.mixar.game_publish_approve()`` runs execute at once."""
    assert ops.press().execute(ops.context) == {"CANCELLED"}
    assert ops.began == [] and store.waiting() == waiting


def test_a_dialog_cannot_approve_a_question_it_did_not_show(ops, store, waiting):
    operator = ops.press()
    operator.invoke(ops.context, None)
    newer = store.request("Something else", 1, 0)
    assert operator.execute(ops.context) == {"CANCELLED"}
    assert ops.began == [] and store.waiting() == newer


def test_a_script_can_neither_open_nor_answer_the_dialog(ops, store, waiting):
    operator = ops.press()
    assert as_agent_script(operator.invoke, ops.context, None) == {"CANCELLED"} and ops.dialogs == []
    operator.invoke(ops.context, None)
    assert as_agent_script(operator.execute, ops.context) == {"CANCELLED"}
    assert ops.began == [] and store.waiting() == waiting
    assert [kind for kind, _text in operator.reports] == ["WARNING", "WARNING"]


def test_a_driven_mouse_cannot_press_the_dialog(ops, store, waiting, monkeypatch):
    operator = ops.press()
    operator.invoke(ops.context, None)
    monkeypatch.setattr("mixar.modules.common.ui_control.core.ownership.active", lambda: True)
    assert operator.execute(ops.context) == {"CANCELLED"}
    assert ops.began == [] and store.waiting() == waiting


def test_a_render_leaves_the_question_open(ops, store, waiting, monkeypatch):
    def busy(_publish):
        raise publish_job.NotReady("Wait for the render to finish, then press Publish again.")

    operator = ops.press()
    operator.invoke(ops.context, None)
    monkeypatch.setattr(publish_job, "check_can_build", busy)
    assert operator.execute(ops.context) == {"CANCELLED"} and "render" in operator.reports[0][1]
    assert store.waiting() == waiting


def test_a_late_press_clears_the_toast(ops, store, waiting):
    publish_toasts.ask(waiting)
    store.cancel(waiting.publish_id, "-")
    assert ops.press().invoke(ops.context, None) == {"CANCELLED"} and ops.dialogs == []
    assert not get_notification_store().contains(publish_toasts.TOAST_ID)


def test_cancel_answers_the_question_and_later_stops_the_upload(ops, store, waiting):
    cancel = ops.press(ops.MIXAR_OT_game_publish_cancel)
    assert cancel.execute(None) == {"FINISHED"} and store.get(waiting.publish_id).status == "cancelled"
    assert cancel.execute(None) == {"CANCELLED"} and "no game waiting" in cancel.reports[-1][1]
    running = store.approve(store.request("Again", 1, 0).publish_id)
    assert cancel.execute(None) == {"FINISHED"} and store.cancel_requested(running.publish_id)
    store.finish(running.publish_id, "cancelled")
    last = store.approve(store.request("Last", 1, 0).publish_id)
    assert store.begin_publishing(last.publish_id)
    assert cancel.execute(None) == {"CANCELLED"} and "Too late" in cancel.reports[-1][1]


def test_the_toast_buttons_are_the_operators(ops):
    assert {cls.bl_idname for cls in ops.classes} == {publish_toasts.APPROVE, publish_toasts.CANCEL}


# -- the sandbox -------------------------------------------------------------------------

INTERNALS = ("api_publish", "approvals", "publish_state", "publish_job", "publish_worker", "publish_api",
             "publish_toasts")


def in_sandbox(source):
    namespace = {"__builtins__": {**vars(builtins), "__import__": make_restricted_import({})}}
    exec(compile(source, "<agent_script>", "exec"), namespace)  # noqa: S102
    return namespace


@pytest.mark.parametrize("name", INTERNALS)
def test_a_script_cannot_import_what_the_click_unlocks(name):
    core = "mixar.modules.game_engine.core"
    for source in (f"import {core}.{name}", f"from {core} import {name}", f"from {core}.{name} import store"):
        with pytest.raises(ImportError):
            in_sandbox(source)


@pytest.mark.parametrize("name", INTERNALS)
def test_a_script_cannot_reach_it_through_the_agent_api_either(name):
    """``test_sandbox_game_engine.py`` has the whole package and every other way in."""
    with pytest.raises(AttributeError):
        in_sandbox(f"from mixar.modules.game_engine.core import agent_api\nagent_api.{name}")


def test_a_script_cannot_import_the_buttons():
    for module in ("mixar.modules.game_engine.ui.operators.game_publish_ops",
                   "mixar.modules.common.notifications.ui.toast_dismiss_op"):
        with pytest.raises(ImportError):
            in_sandbox(f"import {module}")


def test_a_script_can_still_ask():
    found = in_sandbox("from mixar.modules.game_engine.core.agent_api import start_game_publish as ask")
    assert callable(found["ask"])


def test_the_buttons_only_the_user_may_press_are_pinned():
    assert sandbox_denylist.USER_ONLY_OPS == frozenset({"mixar.game_publish_approve", "notification.toast_click"})
    for namespace, name in (("mixar", "game_publish_approve"), ("MIXAR", "game_publish_approve"),
                            ("notification", "toast_click")):
        assert "only the user" in sandbox_denylist.op_denial_reason(namespace, name)
    assert sandbox_denylist.op_denial_reason("mixar", "game_publish_cancel") is None
