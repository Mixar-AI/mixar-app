# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The agent's reference for the engine: ``core/guide/*.md``, one topic each.

Whatever ``.md`` files are in the folder are the topics; the first heading of
each is its title in the list."""

from __future__ import annotations

import difflib
import os
import re

from .params import GameError

DEFAULT_TOPIC = "overview"
_FIRST = ("overview", "workflow", "authoring")
_COMMENT = re.compile(r"\A(?:\s*<!--.*?-->)+\s*", re.S)


def guide_directory() -> str:
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "guide")


def topics(directory: str | None = None) -> list:
    try:
        names = [name[:-3] for name in os.listdir(directory or guide_directory())
                 if name.endswith(".md") and not name.startswith(".")]
    except OSError:
        return []
    return sorted(names, key=lambda name: (_FIRST.index(name) if name in _FIRST else len(_FIRST), name))


def read_topic(topic: str = "", directory: str | None = None) -> dict:
    directory = directory or guide_directory()
    known = topics(directory)
    wanted = str(topic or DEFAULT_TOPIC).strip().lower().removesuffix(".md").replace(" ", "_")
    if wanted not in known:  # also what keeps a path out of the open() below
        close = difflib.get_close_matches(wanted, known, n=1)
        hint = f" Did you mean '{close[0]}'?" if close else ""
        raise GameError(f"There is no guide topic '{wanted}'.{hint} Topics: {', '.join(known) or 'none'}.")
    with open(os.path.join(directory, wanted + ".md"), encoding="utf-8") as handle:
        text = _COMMENT.sub("", handle.read())
    return {"topic": wanted, "text": text, "topics": known}
