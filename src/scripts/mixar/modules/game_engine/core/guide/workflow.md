<!-- SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited -->
<!-- SPDX-License-Identifier: GPL-2.0-or-later -->

# workflow: recipes by kind of game

Each recipe starts from a scene at real size and ends with the playtest that
proves it. Names and positions are examples: use the objects of your scene.

Choose by what the player does:

| The user says | Recipe | `rules.mode` |
|---------------|--------|--------------|
| "drive around", "explore" | Free roam | `free` |
| "race", "laps", "best time" | Race | `race`, `time_trial` |
| "collect all", "find" | Collect-a-thon | `collect` |
| "get to", "escape", "before time runs out" | Reach the goal | `reach_goal` |
| "jump", "platforms" | Platformer | `reach_goal` with a character |
| "survive", "last as long as you can" | Survive | `survive` with a `time_limit` |
| "shoot the targets", "click on", "most points in 30 seconds" | Shooting gallery: no player | `free` with a `time_limit` |

When the user only asks for "a game with this scene", pick the recipe that fits
the player's model and say which you picked.

## Free roam

For a car and a landscape. Things to hit make it fun.

```python
setup_vehicle("Car", front="-Y", preset="arcade")
set_entities([{"object": "Crate", "components": {"body": {"type": "dynamic", "mass": 30}}}])
setup_world()
configure_game({"title": "Sunday Drive", "rules": {"mode": "free"}})
```

Set dynamic props up **before** `setup_world`, or they become fixed scenery.
Playtest: `[{"set": {"throttle": 1}, "seconds": 4}, {"set": {"steer": 1}, "seconds": 3}]`.
Expect `moved ... forward`, upright, and the crate under `moved` if you aimed at it.

## Race with laps

Checkpoints in driving order. Number 0 is the start and finish line; the player
starts just behind it. Three or more, so nobody can cut the lap short.

```python
setup_vehicle("Car", front="-Y", preset="sport")
setup_world()
add_marker("spawn", "Grid", [0, 0, 0.3])
add_marker("checkpoint", "Line", [0, -8, 2.5], size=[14, 2, 5])
add_marker("checkpoint", "Corner_1", [40, -80, 2.5], size=[14, 2, 5], rotation=90)
add_marker("checkpoint", "Corner_2", [80, -40, 2.5], size=[14, 2, 5])
add_marker("checkpoint", "Corner_3", [40, 30, 2.5], size=[14, 2, 5], rotation=90)
configure_game({"title": "Ring", "rules": {"mode": "race", "laps": 2, "countdown": 3}})
```

Make each gate as wide as the road and turn it across the driving direction. A
race from A to B needs no laps: checkpoints on the way and one `goal` at the end.
`time_trial` is the same with a best lap that the browser remembers.
Playtest the first straight and expect the `checkpoint` event of the line, then
steer to the next one.

## Collect-a-thon

`collect` is won when every collectible is taken, or at `target_score`.

```python
setup_vehicle("Car", front="-Y", preset="arcade")
setup_world()
add_marker("collectible", "Coin_1", [0, -15, 0.8])
add_marker("collectible", "Coin_2", [0, -30, 0.8])
add_marker("collectible", "Coin_3", [0, -45, 0.8])
configure_game({"title": "Coin Rush", "rules": {"mode": "collect", "time_limit": 90},
                "hud": {"score": {"label": "Coins"}, "timer": True}})
```

To use a model instead of the gold ball, put `collectible` on it with
`set_entities`; duplicated objects keep their components. Keep coins at the
height of the car's body or the character's chest, and off the walls.
Playtest a line through the first ones and expect `collected: 3` and `state: won`.

## Reach the goal

```python
setup_vehicle("Car", front="-Y", preset="rally")
setup_world()
add_marker("spawn", "Start", [0, 0, 0.3])
add_marker("hazard", "River", [30, -40, 0], size=[20, 10, 1], damage="respawn")
add_marker("checkpoint", "Halfway", [0, -30, 2.5])
add_marker("goal", "Exit", [0, -60, 2.5])
configure_game({"title": "Escape", "rules": {"mode": "reach_goal", "time_limit": 45, "lives": 3}})
```

A checkpoint is also where the player comes back to after a hazard or a fall.
`fall_y` (-30) is the height that counts as falling off: raise it when the level
is high above nothing, so the player does not fall for seconds.

## Character platformer

```python
setup_character("Hero", jump_height=1.5)
set_entities([
    {"object": "Lift", "components": {"body": {}, "mover": {"to": [0, 3, 0], "speed": 1.5, "pause": 1}}},
    {"object": "Hero", "components": {"health": {"max": 3}}},
])
setup_world()
add_marker("hazard", "Spikes", [0, -8, 0.3], size=[3, 1, 0.6])
add_marker("goal", "Flag", [0, -20, 1.5], size=[3, 1, 3])
configure_game({"title": "Rooftops", "rules": {"mode": "reach_goal", "fall_y": -8}})
```

Measure the jumps: a gap must be shorter than `speed` times the time in the air
(about 1 s for 1.2 m, so 4 m walking), and a step up lower than `jump_height`.
Leave a margin of a quarter. Set movers up before `setup_world`.
Playtest walking, one jump, and the whole route if it is short.

## Shooting gallery, point-and-click: a game with no player

Nobody drives or walks: the camera stands still and the mouse points. Say so with
`"player": false`, or `validate_game` asks for a player. The same setup without the
clock is a point-and-click or a puzzle board.

The scene holds a `Camera` that sees all of the stall, and the targets, each its own
object. They move with a `mover`, or with an action made in Blender:
`{"animation": {"clip": "Duck_3_Slide"}}`.

```python
configure_game({
    "title": "Duck Stall", "description": "Hit as many ducks as you can in 30 seconds.",
    "player": False,
    "camera": {"mode": "fixed", "node": "Camera"},
    "input": {"pointer": "aim"},
    "rules": {"mode": "free", "time_limit": 30, "on_time_up": "win"},
    "hud": {"score": {"label": "Ducks"}, "timer": True, "vars": {"best_score": "Best"}},
})
write_script("gallery", """
import { System, registerSystem } from 'mixar';

class Gallery extends System {
	static id = 'gallery';
	down = [];   // who was hit, and when they come back
	fixedUpdate() {
		const { game } = this;
		const now = game.time.elapsed;
		for (const { target, at } of this.down) if (at <= now) target.setActive(true);
		this.down = this.down.filter(({ at }) => at > now);
		if (!game.input.pressed('fire')) return;
		const hit = game.camera?.pick({ tag: 'target' });
		if (!hit) return;
		game.vars.add('score', 1);
		game.audio?.play('hit');
		hit.entity.setActive(false);
		this.down.push({ target: hit.entity, at: now + 1.5 });
	}
}

export default () => registerSystem(Gallery);
""")
set_entities([
    {"object": "Duck_1", "tags": ["target"], "components": {"mover": {"to": [6, 0, 0], "speed": 2}}},
    {"object": "Duck_2", "tags": ["target"], "components": {"mover": {"to": [-6, 0, 0], "speed": 3}}},
])
setup_world()
```

- Every target needs the tag, and `set_entities` before `setup_world`, or it becomes
  fixed scenery.
- The script is a global one: one `System` for the whole game, on no object.
- `pick({ tag: 'target' })` looks through everything else. Leave the tag out, and
  check `hit.entity.hasTag('target')`, when a wall should stop the shot.
- `"on_time_up": "win"` ends on "Time's up", the score and the best one (topic `rules`).

Playtest a hit, a miss, then the rest of the time:

```json
[ { "aim": "Duck_1", "set": { "fire": 1 }, "seconds": 0.2 }, { "set": { "fire": 0 }, "seconds": 0.2 },
  { "aim": [0, 0.95], "set": { "fire": 1 }, "seconds": 0.2 }, { "set": { "fire": 0 }, "seconds": 30 } ]
```

Expect `score` 1 after the hit and still 1 after the miss, then `state: won` at 30 s.
Pointing, touch and `aim` steps are in the topics `input`, `scripting` and `playtest`.

## Making it feel finished

- **Camera**: the default fits the player. Change it when a frame shows the
  player too small (`distance`) or hidden behind scenery.
- **Light**: a scene with no light gets a sun. Low sun (`elevation` 15 to 30) and
  a little `fog` make a landscape look good cheaply.
- **HUD**: widgets appear by themselves. Add only what the player has to know.
- **Title screen**: a `title` and one sentence of `description` that says the aim.
- **Messages** at the moment something new happens, not a wall of text at the start.
- **Size**: a browser downloads all of it. Warnings name heavy colliders; textures
  of 1K to 2K are enough.

## Done means played

Say a game is finished only when all of this is true:

1. `validate_game()` has no errors, and you read the warnings.
2. The last playtest ran on the **current** build (`stale: false`) and has no
   `errors`.
3. The player moves the way it faces, stays upright and stays on the ground.
4. Steering or turning was tested, not only going straight. With no player, 3 and 4
   are: a shot at a target scores, and a shot beside it does not.
5. What the rules ask for happened in a playtest: a coin was collected, a
   checkpoint passed, the goal reached, the time ran out.
6. You looked at one captured frame: the player, or every target, is in view and
   nothing is black, missing or floating.
7. If something could not be tested, you say so to the user.

Then tell the user the aim, the controls and how to start it, and open it with
`preview_game()`. Offer to publish; do not publish unasked.
