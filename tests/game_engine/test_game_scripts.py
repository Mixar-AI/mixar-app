# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""What a game script may contain, read without running it."""

import pytest

from mixar.modules.game_engine.core import game_scripts as scripts

DOOR = """// SPDX-License-Identifier: MIT
import { Behaviour, THREE } from 'mixar';
/* it used to import x from 'three'; */
export default class Door extends Behaviour {
	start() { const url = "https://example.com/a.js"; this.game.registry.registerAction('open_door', () => {}); }
}
"""
RULES = "import {\n\tregisterComponent,\n} from \"mixar\";\nregisterComponent(class { static type = 'laser'; });\nexport default (game) => { game.on('start', () => {}); };\n"


def test_good_scripts():
    assert scripts.check_source(DOOR) == ([], []) and scripts.check_source(RULES) == ([], [])
    assert scripts.is_behaviour(DOOR) and not scripts.is_behaviour(RULES)
    assert scripts.registered_names({"door": DOOR, "rules": RULES}) == ({"laser"}, {"open_door"})


@pytest.mark.parametrize("line, words", [
    ("import * as THREE from 'three';", "'three'"), ("import './other.js';", "'./other.js'"),
    ("const a = 1; import x from \"https://cdn.example/x.js\"", "cdn.example"),
    ("export { a } from 'lodash';", "'lodash'"), ("const m = await import('./x.js');", "import()"),
    ("eval ('1')", "eval"), ("const f = new Function('return 1');", "new Function"),
    ("const t = require('three');", "require()"),
])
def test_what_the_play_page_would_refuse(line, words):
    errors, _warnings = scripts.check_source(line + "\nexport default (game) => {};\n")
    assert len(errors) == 1 and words in errors[0]


def test_other_refusals():
    assert "empty" in scripts.check_source("  ")[0][0] and "empty" in scripts.check_source(None)[0][0]
    assert "200 KB" in scripts.check_source("x" * 300_000)[0][0]
    assert "default export" in scripts.check_source("const a = 1;")[0][0]
    assert scripts.check_source("export { go as default };")[0] == []
    assert "network" in scripts.check_source("export default () => { fetch('/x'); };")[1][0]
    # A method that happens to be called eval is not eval.
    assert scripts.check_source("export default (g) => { g.eval(1); };") == ([], [])


@pytest.mark.parametrize("src, name", [("script_door.js", "door"), ("./script_door.js", "door"), ("door", "door"),
                                       ("Door", None), ("../script_door.js", None), ("script_door.js\n", None),
                                       ("", None), (None, None), ("a" * 41, None)])
def test_names(src, name):
    assert scripts.name_of(src) == name


def test_global_scripts_are_the_ones_no_entity_uses():
    entities = {"Gate": {"components": {"script": {"files": [{"src": "script_door.js"}]}}, "tags": []}}
    lost = "export default class Lost extends Behaviour {}"
    assert scripts.global_scripts({"door": DOOR, "rules": RULES, "lost": lost}, entities) == ["rules"]
    assert scripts.entity_scripts({"script": {"files": ["door"]}}) == [{"src": "door"}]
