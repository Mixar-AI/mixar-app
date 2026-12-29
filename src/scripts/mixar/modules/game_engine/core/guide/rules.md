<!-- SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited -->
<!-- SPDX-License-Identifier: GPL-2.0-or-later -->

# rules: what wins, what loses, where the player comes back

`configure_game({"rules": {...}})`. Every `json` block here is such a patch.

```json
{"rules": {"mode": "reach_goal", "time_limit": 60, "lives": 3}}
```

| Key | Default | |
|-----|---------|--|
| `mode` | "free" | one of the six below |
| `laps` | 3 | `race`: 1 to 999. `time_trial`: also 0, no last lap: it goes on until `time_limit`, and without one until the player leaves |
| `time_limit` | 0 | seconds; 0 is no limit |
| `on_time_up` | null | what the end of `time_limit` is: "win" or "lose"; left out, the mode decides |
| `target_score` | 0 | wins when `var` reaches it, in every mode; 0 is off |
| `var` | "score" | the variable `target_score` counts |
| `lives` | 0 | 0 is unlimited |
| `fall_y` | -30 | height in metres (Blender Z); below it the player has fallen |
| `countdown` | 3 | "3, 2, 1, Go" in `race` and `time_trial` only; 0 starts at once |
| `on_win`, `on_lose` | [] | actions to run at the end, whatever caused it |

## The modes at a glance

| Mode | The scene needs | Won | Lost when `time_limit` runs out |
|------|-----------------|-----|------|
| `free` | nothing | by an action, a `goal` or `target_score` | yes |
| `race` | checkpoints, or a `goal` | last lap done, or the goal reached | yes |
| `time_trial` | the same | the same; the best lap is kept | yes; with `laps` 0 that wins, if a lap was done |
| `collect` | `collectible`s | all taken, or `target_score` reached | yes |
| `reach_goal` | a `goal` | the goal reached | yes |
| `survive` | a `time_limit` | **the time runs out** | that wins |

In every mode a `goal`, a `win` or `lose` action, `target_score`, `time_limit`,
`lives` and `fall_y` work as described; a mode only adds to them. `validate_game`
reports a mode whose scene lacks what it needs.

A game with `"player": false` (topic `workflow`, "Shooting gallery") uses `free` or
`survive`, or `collect` with a `target_score`. Only a player passes checkpoints,
collects and loses `lives`; a `goal` needs a `filter` naming what may reach it.

## free

Nothing to win unless you add it. For exploring, or for a game whose aim lives
in triggers and scripts.

```json
{"rules": {"mode": "free", "target_score": 50}}
```

## Score attack: as many points as you can in 30 seconds

A `time_limit` normally **loses** the game ("Out of time"). When time running out is
simply the end, say so:

```json
{"rules": {"mode": "free", "time_limit": 30, "on_time_up": "win"}, "hud": {"score": {"label": "Ducks"}, "vars": {"best_score": "Best"}}}
```

- The clock counts down from 30. At zero the game ends as won, with the heading
  "Time's up", the score (also when it is 0) and the best score.
- Points come from `add_score` actions or `game.vars.add('score', 1)` in a script.
- Add a `target_score` to end early at that score.
- With `"on_time_up": "win"` nobody can lose, unless a `lose` action, a `health` or
  `lives` does it.

**Best score.** The browser keeps the highest score a game ended with, won or lost,
between visits, and the end screen shows it as "Best", or "New best" when this game
set it. It is the value of `var`, so with `"var": "gold"` the most gold. Only a score
above 0 counts, and only when the game ends: a game with no end keeps none. It is
the variable `best_score`: 0 at first, the score to beat while playing, and the new
one after the end. An update of a published game starts with no best again. `race`
and `time_trial` keep no best score; `time_trial` keeps the best lap.

## race and time_trial

**Laps.** Checkpoints with `index` 0, 1, 2... in driving order. The lowest is the
start and finish line; put the player's `spawn` just behind it. Crossing the line
the first time only starts the lap; a lap is every other checkpoint in order,
then the line again.

```json
{"rules": {"mode": "race", "laps": 2}}
```

- Three checkpoints or more, or a lap can be cut short.
- A checkpoint out of order does not count, and the player reads "Missed a
  checkpoint". Two with the same index are alternatives: either one counts.
- With a single checkpoint a lap takes at least 3 seconds, so rocking over the
  line is not a lap.

**From A to B.** Put one `goal` in the scene: `laps` no longer counts, and the
goal opens when every checkpoint has been passed. Without checkpoints, or with
one, it is open from the start. So keep `goal` out of a race with laps.

`time_trial` is the same course, and the browser remembers the best lap (from A
to B: the best run) between visits.

The clock starts at "Go". Until then nobody moves: neither the player nor the cars
and characters that scripts drive with `setInput`.

## collect

```json
{"rules": {"mode": "collect", "time_limit": 90}, "hud": {"score": {"label": "Coins"}}}
```

Won when no collectible is left. One that is switched off (`"active": false`) is
not counted, and one with `respawn` counts as taken the first time. With a
`target_score`, only the score wins: use it for "any 10 of these 15", or for
coins that come back.

## reach_goal

```json
{"rules": {"mode": "reach_goal", "time_limit": 45, "fall_y": -8}}
```

A marker on the screen points at the goal and shows how far it is. Checkpoints
are optional here, may be passed in any order and only save the place.

## survive

```json
{"rules": {"mode": "survive", "time_limit": 60, "lives": 1}}
```

The clock counts down and reaching zero wins. Give the player something to lose
to: hazards with `lives`, a `health`, a pit, or a script that calls `game.lose`.

## Lives, falls and coming back

| What happened | Costs | Then |
|---------------|-------|------|
| the player fell below `fall_y` | a life | comes back |
| a hazard with `"respawn"`, or no `health` on the player | a life | comes back |
| `health` at zero, with `lives` set | a life | `health` refilled, comes back |
| `health` at zero, without lives | | `on_zero`: loses the game, unless you gave it another list |
| the player pressed R, or a `respawn` action | nothing | comes back; `health` refilled if it was at zero |

With `lives` 0 the player always comes back. With `lives` 3 the third loss ends
the game: "No lives left".

The player comes back to the place where it passed the last checkpoint, facing
the way it was going; before any checkpoint, to its `spawn`; without one, to where
it stood at the start. It comes back at rest. Score, time and collected things
stay as they are.

Set `fall_y` a few metres below the lowest place the player may be, or it falls
for seconds. If the player starts below `fall_y`, 30 m under the start is used.

## What the player sees

Widgets show by themselves; `hud` (topic `manifest`) turns any of them on or off.

| Widget | Shown in |
|--------|----------|
| timer | `race`, `time_trial`, `survive`, or with a `time_limit` (then it counts down) |
| lap | `race`, `time_trial`, unless `laps` is 1 or there is a `goal` |
| marker to the next checkpoint or the goal | `race`, `time_trial`, `reach_goal` |
| "Left" | `collect` without a `target_score` |
| score | from the first point; `n/target` with a `target_score`; in `collect` without one, only if `hud.score` asks |
| lives, health | when `lives` is set; when the player has `health` |

The end screen's heading is the reason ("You found them all", "Out of time", "Time's
up"), or the `message` of the `win` or `lose` action. Below it: the time, the best
lap, the record of a time trial, the score and the best score, where they apply.
Change its words with
`"screens": {"win": {"title": "Champion", "message": "The cup is yours."}}`.

## Variables

Scripts read them with `game.vars.get(name)`, `hud.vars` shows them, and a
playtest reports them.

| Variable | Holds |
|----------|-------|
| `score` | what collectibles and `add_score` added |
| `time` | seconds played, in tenths; from "Go" in a race |
| `lap` | the lap being driven, from 1; 0 outside a race |
| `checkpoint` | the index of the last one passed |
| `best_lap` | seconds; 0 before the first lap |
| `best_score` | the best end score this browser has seen; 0 before the first. Not in `race` and `time_trial` |
| `lives` | lives left |
| `health` | the player's, when it has a `health` |

A playtest's `result.final.systems.rules` adds `waypoint` (what to head for next),
`last_checkpoint`, `countdown`, and in a race `next_checkpoint` and `lap_times`.

`var` makes any variable the aim. For "defeat all five", each enemy's `health` has
`"on_zero": [{"do": "add_var", "name": "defeated"}, {"do": "destroy", "target": "self"}]`:

```json
{"rules": {"mode": "free", "var": "defeated", "target_score": 5}, "hud": {"score": {"label": "Defeated"}}}
```
