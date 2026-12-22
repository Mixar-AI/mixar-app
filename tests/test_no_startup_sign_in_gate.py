# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Source-level pin: no native sign-in runs before the app starts.

A sign-in step in `main()` runs before Python, so it hides guest mode from
every new user, quits the app when the browser sign-in is not finished, and
can hang the installer's `--register-allusers` run. Signing in belongs to the
running app (`space_mixie_chat/ui/operators/auth_ops.py`).
"""

import re
from pathlib import Path

CREATOR = Path(__file__).resolve().parents[1] / "src/source/creator"


def test_main_opens_the_app_without_a_sign_in():
    text = re.sub(r"/\*.*?\*/", "", (CREATOR / "creator.cc").read_text(encoding="utf-8"), flags=re.S)
    code = re.sub(r"//[^\n]*", "", text)
    assert "show_startup_dialog" not in code and "init_auth_system" not in code
    assert '"--register-allusers"' not in code


def test_the_native_sign_in_is_not_built():
    cmake = (CREATOR / "CMakeLists.txt").read_text(encoding="utf-8")
    for name in ("creator_startup", "creator_auth", "mixar_local_auth_server"):
        assert name not in cmake and not list(CREATOR.glob(f"{name}.*")), name
