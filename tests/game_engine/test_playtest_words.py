# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""A playtest that fails says why, and never where this computer keeps things
or what its user is called."""

import json

import pytest

from mixar.modules.game_engine.core import playtest_words
from mixar.modules.game_engine.core.playtest import Playtest
from mixar.modules.game_engine.core.playtest_words import A_FILE, without_places


@pytest.fixture
def computer(monkeypatch):
    """Whose computer it is: the home folder, the temporary folder, the account."""
    def use(home, temp, account):
        monkeypatch.setattr(playtest_words.os.path, "expanduser", lambda path: path.replace("~", home, 1))
        monkeypatch.setattr(playtest_words.os.path, "realpath", lambda path: path)
        monkeypatch.setattr(playtest_words.tempfile, "gettempdir", lambda: temp)
        monkeypatch.setattr(playtest_words.getpass, "getuser", lambda: account)

    return use


MAC = ("/Users/janeqpublic", "/var/folders/zz/abc123/T", "janeqpublic")
WINDOWS = (r"C:\Users\Jane Q Public", r"C:\Users\JANEQP~1\AppData\Local\Temp", "Jane Q Public")
LINUX = ("/home/jane.doe", "/tmp", "jane.doe")

SAID = [
    (MAC, "Failed to create /var/folders/zz/abc123/T/mixar-playtest-x1/profile/SingletonLock: File exists (17)",
     f"Failed to create {A_FILE}: File exists (17)"),
    (MAC, "Failed to create /private/var/folders/zz/abc123/T/mixar-playtest-x1/SingletonLock: File exists",
     f"Failed to create {A_FILE}: File exists"),
    (MAC, "cannot read '/Users/janeqpublic/Library/Application Support/Google/Chrome/Local State', giving up",
     f"cannot read '{A_FILE} State', giving up"),  # a file's own name ends at a space
    (MAC, "profile=/Users/janeqpublic", f"profile={A_FILE}"),
    (MAC, "see file:///Users/janeqpublic/a%20b/c.log now", f"see {A_FILE} now"),
    (MAC, "~/Library/Logs/x.log and /opt/thing/bin", A_FILE),
    (MAC, "/Volumes/Jane's Disk/games/x.glb is gone", f"{A_FILE} is gone"),
    (MAC, "the account janeqpublic has no keychain", "the account (the user) has no keychain"),
    (WINDOWS, r"Cannot create C:\Users\Jane Q Public\AppData\Local\Google\Chrome\User Data\lockfile: Access is denied.",
     f"Cannot create {A_FILE}: Access is denied."),
    (WINDOWS, r'"C:\\Users\\Jane Q Public\\AppData\\x.log" is locked', f'"{A_FILE}" is locked'),
    (WINDOWS, "C:/Users/Jane Q Public", A_FILE),
    (WINDOWS, r"C:\Users\JANEQP~1\AppData\Local\Temp\mixar-playtest-a\browser.log", A_FILE),
    (WINDOWS, r"\\fileserver\jane\x.glb not found", f"{A_FILE} not found"),
    (WINDOWS, "Profile of jane q public in use", "Profile of (the user) in use"),
    (LINUX, "mkdir /home/jane.doe/.config/chromium: permission denied", f"mkdir {A_FILE}: permission denied"),
    (LINUX, "/tmp/mixar-playtest-1/profile", A_FILE),
    (LINUX, "/data/jane.doe/x.lock", A_FILE),
]


@pytest.mark.parametrize("whose, said, told", SAID)
def test_the_place_goes_and_the_sentence_stays(computer, whose, said, told):
    computer(*whose)
    assert without_places(said) == told
    assert "jane" not in told.lower()


@pytest.mark.parametrize("text", [
    "Uncaught TypeError: Cannot read properties of undefined (reading 'x') (index.html:12)",
    "Failed to fetch dynamically imported module: http://127.0.0.1:52011/aBc123/scripts/car.js",
    "The game's page did not report in within 45 s. It loaded index.html, game.json but not the engine.",
    "top speed 80 km/h, 22 m/s and/or less; WebGPU/WebGL2; 3 / 4",
    "Google Chrome did not start (PermissionError).",
])
def test_the_pages_own_words_are_kept(computer, text):
    computer(*MAC)
    assert without_places(text) == text


def test_a_path_inside_the_game_keeps_its_file(computer):
    computer(*MAC)
    assert without_places("could not load /scripts/car.js (404)") == "could not load car.js (404)"


def test_an_account_named_by_an_ordinary_word_does_not_spoil_the_text(computer):
    computer("/home/user", "/tmp", "user")
    text = "There is no window of the user to play in; the game stopped"
    assert without_places(text) == text
    assert without_places("no /home/user/x") == f"no {A_FILE}"


def test_an_address_that_names_a_folder_goes_too(computer):
    computer(*MAC)
    assert without_places("GET http://127.0.0.1:5/x?p=%2FUsers%2Fjaneqpublic%2Fy") == f"GET {A_FILE}"


def test_every_word_of_a_report_is_cleaned(computer):
    computer(*MAC)
    test = Playtest("/tmp/build", [], "", "auto", ["No picture: /Users/janeqpublic/a.png"], {})
    where = "/Users/janeqpublic/Library/Application Support/x"
    test.finish({"summary": [f"Error: {where}"], "errors": [{"message": f"no {where}", "count": 2}, f"no {where}"]},
                f"Google Chrome closed at once: {where} is locked.")
    report = test.report()
    assert "jane" not in json.dumps(report) and "Library" not in json.dumps(report)
    assert report["error"] == f"Google Chrome closed at once: {A_FILE} is locked."
    assert report["result"]["errors"] == [{"message": f"no {A_FILE}", "count": 2}, f"no {A_FILE}"]
    assert test.folder == "/tmp/build", "what the app itself uses is untouched"
