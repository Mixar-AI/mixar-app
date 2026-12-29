# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Import previous Blender settings.

One click brings a user's add-ons, keymaps and theme from their *vanilla
Blender* versions into Mixar. Mixar is a Blender fork with a rebranded
on-disk identity (user data under ``Mixar/<ver>/``), so a normal Blender
install lives side-by-side under ``Blender/<ver>/`` and can be read as an
import source.

Scope (see CLAUDE.md module table):
- Reads only the *user config* tree of every installed Blender version,
  so plugins bundled with Blender itself are excluded — those already
  ship inside Mixar as part of the fork.
- Handles both legacy add-ons (``scripts/addons``) and the 4.2+
  extensions system (``extensions/<repo>/<pkg>``).
- Files are always copied in; the user can pick which imported plugins to
  *enable* via a checklist (default all on).
- Keymaps and theme come from one version's saved preferences, read by a
  background Mixar.
"""
