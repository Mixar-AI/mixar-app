<!-- SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited -->
<!-- SPDX-License-Identifier: GPL-2.0-or-later -->

# Publishing: the game at a public link

Publishing uploads the build to Mixar's game host and gives it a link anyone can
open and play. Do it only when the user asked to publish or share the game, and
after a playtest passed.

## The user approves, always

`start_game_publish` publishes nothing. It builds the game if the build is out of
date, then shows the user a question in the Mixar window. Only the user's own
click puts the game online: they press Publish on the notification, then Publish
in the dialog. A script, a tool call or an app controlling the mouse is refused.

So:

1. Call `start_game_publish(title=None, update_existing=True)`. It returns a
   `publish_id` and `status: "awaiting_user_approval"`.
2. Tell the user, in one sentence, to press Publish in the Mixar window.
3. Follow it with `game_publish_status(publish_id)`. Check once or twice; if it is
   still waiting, end your turn instead of polling. Never look for a way around
   the question.

A question stays open for 10 minutes. A second request replaces the first.
Do not change the scene while it is open: the user is told that the game changed,
and a change made as they answer means they have to press Publish again.

## Status

| `status` | Meaning |
|----------|---------|
| `awaiting_user_approval` | Nothing is public yet; the user has not answered |
| `uploading` | Approved; files are going up (`progress` 0 to 1) |
| `publishing` | The host is checking the files and switching over |
| `ready` | Live. Give the user the `url` |
| `failed` | Nothing new is online; `error` and `error_code` say why |
| `cancelled` | The user pressed Cancel, or a newer request or another file replaced it |
| `expired` | Nobody answered in 10 minutes |

Only `ready` means published. A `url` before that is the link of the version that
was online already, not of this one. After `cancelled` or `expired`, ask the user
before requesting again.

## New link or the same one

A scene remembers its published game. `update_existing=True` (the default)
replaces what that link plays; players on it keep their version until they
reload. A failed or cancelled update leaves the old version online. A scene that
was never published gets a new link either way.

Use `update_existing=False` only when the user wants a separate game at its own
link. The old one stays online.

The title defaults to the game's own (`configure_game({"title": ...})`), up to 80
characters. It is checked for unsuitable content.

`unpublish_game()` takes this scene's game offline for everyone. Do it only when
asked. It answers `unpublishing` first; call it again for `offline`.

## Limits

- 64 files, 200 MB in total. Under 30 MB loads far better: 2K textures or
  smaller, and no meshes the player never sees.
- 10 new games and 30 updates per hour, and a limit on games online per account.
- One publish at a time.
- What goes online is public. Leave nothing private in names, texts or scripts.

## When it fails

| `error_code` | Say or do |
|--------------|-----------|
| `login_required` | The user must sign in to a Mixar account; guests cannot publish |
| `not_ready` | Mixar is still checking the sign-in; try again in a few seconds |
| `publishing_unavailable` | This Mixar server does not host games yet. Do not retry. Offer `export_game_zip()`: the unzipped folder plays from any static web host |
| `build_failed` | Fix `errors`, build and playtest, then ask again |
| `content_policy` | The title was refused; ask the user for another |
| `moderation_unavailable` | The title could not be checked right now; try later |
| `not_found` | The game this scene remembers is gone or belongs to another account. Ask whether to publish it at a new link (`update_existing=False`) |
| `share_held` | Players reported the game and Mixar is reviewing it. It cannot be updated until then |
| `too_many_shares` | The account has its limit of games online; the user must take one down |
| `too_many_creates`, `too_many_updates`, `rate_limited` | Wait; do not loop |
| `too_large` | Reduce textures and meshes, build again |
| `superseded` | Another upload of this game started later and won |
| `publish_running` | One is still uploading; follow that one |
| `network`, `upload_failed`, `server_error` | Tell the user; one more try is fine |
| `build_missing` | The build folder is gone: `build_game()`, then ask again |
| `no_window` | A background worker has no user to ask |

Tell the user what happened in plain words. Never say the game is published
without a `url` from a `ready` status.
