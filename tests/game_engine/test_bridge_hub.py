# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The playtest bridge's hub with real threads: every wait ends, and no command is lost."""

import threading
import time

import pytest

from mixar.modules.game_engine.core.bridge import (
    COMMANDS, MAX_ERRORS, MAX_SESSIONS, BridgeError, BridgeHub, PageGone, UnknownSession, clean_errors)


def say(hub, session="tab-1", page="p1", **extra):
    hub.hello({"session": session, "page": page, "engine": "0.1.0", "state": "ready", **extra})


class Later:
    """Run a call on a thread and keep what it returned or raised."""

    def __init__(self, call, *args, **kwargs):
        self.value = self.error = None

        def run():
            try:
                self.value = call(*args, **kwargs)
            except Exception as exc:  # noqa: BLE001
                self.error = exc
        self.thread = threading.Thread(target=run, daemon=True)
        self.thread.start()

    def join(self, timeout=3):
        self.thread.join(timeout)
        assert not self.thread.is_alive(), "the call never came back"
        return self


def test_the_commands_are_the_contract_and_none_evaluates_code():
    assert COMMANDS == {"status", "start", "input", "run", "wait", "screenshot", "reload"}
    hub = BridgeHub()
    say(hub)
    with pytest.raises(BridgeError):
        hub.send("tab-1", "eval", {"code": "1"}, timeout=0.1)


def test_a_command_reaches_a_waiting_page_and_its_reply_the_caller():
    hub = BridgeHub()
    say(hub)
    poll = Later(hub.poll, "tab-1", "p1")
    time.sleep(0.05)
    call = Later(hub.send, "tab-1", "run", {"steps": []}, 3)
    command = poll.join().value
    assert (command["cmd"], command["args"]) == ("run", {"steps": []})
    assert hub.reply({"session": "tab-1", "id": command["id"], "ok": True, "result": {"x": 1},
                      "state": "playing", "errors": [{"message": "m"}]})
    assert call.join().value == {"x": 1}
    info = hub.info("tab-1")
    assert (info["state"], info["errors"][0]["message"]) == ("playing", "m")


def test_a_command_sent_before_the_page_polls_waits_for_it():
    hub = BridgeHub()
    say(hub)
    call = Later(hub.send, None, "status", None, 3)  # None: the newest page
    time.sleep(0.05)
    command = hub.poll("tab-1", "p1", timeout=1)
    assert not hub.reply({"session": "tab-1", "id": command["id"] + 7, "ok": True})
    hub.reply({"session": "tab-1", "id": command["id"], "ok": False, "error": "The game has not loaded yet"})
    error = call.join().error
    assert (error.code, str(error)) == ("command", "The game has not loaded yet")


def test_an_idle_poll_ends_empty_and_an_unknown_page_must_say_hello():
    hub = BridgeHub()
    with pytest.raises(UnknownSession):
        hub.poll("tab-1", "p1", timeout=0.05)
    say(hub)
    began = time.monotonic()
    assert hub.poll("tab-1", "p1", timeout=0.1) is None
    assert time.monotonic() - began >= 0.09


def test_a_reloaded_page_takes_over_and_the_old_one_is_told_to_stop():
    hub = BridgeHub()
    say(hub)
    old = Later(hub.poll, "tab-1", "p1", 5)
    time.sleep(0.05)
    say(hub, page="p2")
    assert old.join().value is None  # woken, with nothing: it cannot swallow a command
    with pytest.raises(PageGone):
        hub.poll("tab-1", "p1", timeout=0.05)
    assert hub.info("tab-1")["pages"] == 2
    say(hub, page="p2", state="playing")  # the same page again only refreshes
    assert hub.info("tab-1")["pages"] == 2


def test_a_command_in_flight_when_the_page_reloads_fails():
    hub = BridgeHub()
    say(hub)
    call = Later(hub.send, "tab-1", "run", {}, 5)
    time.sleep(0.05)
    assert hub.poll("tab-1", "p1", timeout=1)["cmd"] == "run"
    say(hub, page="p2")
    assert call.join().error.code == "reloaded"


def test_a_lost_delivery_is_handed_over_again():
    hub = BridgeHub()
    say(hub)
    call = Later(hub.send, "tab-1", "run", {}, 5)
    time.sleep(0.05)
    first = hub.poll("tab-1", "p1", timeout=1)
    again = hub.poll("tab-1", "p1", timeout=1)  # the page never got it, or its reply was lost
    assert again == first
    hub.reply({"session": "tab-1", "id": first["id"], "ok": True, "result": 1})
    assert call.join().value == 1


def test_a_timeout_withdraws_the_command():
    hub = BridgeHub()
    say(hub)
    with pytest.raises(BridgeError) as caught:
        hub.send("tab-1", "status", timeout=0.05)
    assert caught.value.code == "timeout"
    assert hub.poll("tab-1", "p1", timeout=0.05) is None


def test_cancel_and_close_end_every_wait():
    hub = BridgeHub()
    say(hub)
    cancel = threading.Event()
    call = Later(hub.send, "tab-1", "run", {}, 30, cancel)
    wait = Later(hub.wait_for, "tab-9", lambda _info: True, 30, cancel)
    cancel.set()
    assert (call.join().error.code, wait.join().error.code) == ("cancelled", "cancelled")
    poll = Later(hub.poll, "tab-1", "p1", 30)
    send = Later(hub.send, "tab-1", "run", {}, 30)
    # One of the two meets the other's command first; close ends both.
    hub.close()
    assert send.join().error.code == "closed"
    poll.join()
    with pytest.raises(PageGone):
        say(hub)


def test_a_page_busy_with_a_long_command_still_counts_as_connected():
    hub = BridgeHub(grace_seconds=0.05)
    say(hub)
    call = Later(hub.send, None, "run", {}, 5)
    time.sleep(0.02)
    command = hub.poll("tab-1", "p1", timeout=1)
    time.sleep(0.15)
    assert hub.newest("tab-") == "tab-1"
    hub.reply({"session": "tab-1", "id": command["id"], "ok": True})
    call.join()
    time.sleep(0.1)
    assert hub.newest("tab-") is None
    with pytest.raises(BridgeError) as caught:
        hub.send(None, "status", timeout=0.1)
    assert caught.value.code == "no_session"


def test_the_newest_page_wins_and_a_prefix_keeps_ours_apart():
    hub = BridgeHub()
    say(hub, "tab-1")
    say(hub, "tab-2")
    say(hub, "headless-1")
    assert hub.newest() == "headless-1"
    assert hub.newest("tab-") == "tab-2"
    say(hub, "tab-1", page="reloaded")
    assert hub.newest("tab-") == "tab-1"
    hub.forget("tab-1")
    assert hub.newest("tab-") == "tab-2"


def test_sessions_and_errors_are_bounded():
    hub = BridgeHub()
    for number in range(MAX_SESSIONS + 5):
        say(hub, f"s{number}")
    assert hub.info("s0") is None
    assert hub.info(f"s{MAX_SESSIONS + 4}") is not None
    for bad in ("", "a/b", "x" * 65, None, 3):
        with pytest.raises(ValueError):
            hub.hello({"session": bad})
    errors = clean_errors([{"message": "x" * 9999, "stack": "y" * 9999}, "nonsense", *[{"message": "e"}] * 99])
    assert len(errors) == MAX_ERRORS
    assert (len(errors[0]["message"]), len(errors[0]["stack"])) == (400, 600)
    assert clean_errors("no") == []
