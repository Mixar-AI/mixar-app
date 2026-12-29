<!-- SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited -->
<!-- SPDX-License-Identifier: GPL-2.0-or-later -->

# input: keys, gamepad, touch and controls of your own

A game reads *actions*, not keys: `throttle`, `jump`, `interact`. Keyboard, mouse,
gamepad and touch controls all drive the same actions, so a game made with
`setup_vehicle` or `setup_character` is playable on all of them as it is.

## The standard actions

| Action | Value | Keyboard and mouse | Gamepad |
|--------|-------|--------------------|---------|
| `throttle` | 0 to 1 | W, Up | right trigger |
| `brake` | 0 to 1 | S, Down | left trigger |
| `steer` | -1 to 1, **left is +1** | A, Left; D, Right | left stick |
| `move_x` | -1 to 1, right is +1 | D, Right; A, Left | left stick |
| `move_y` | -1 to 1, forward is +1 | W, Up; S, Down | left stick |
| `look_x`, `look_y` | right and up are + | mouse | right stick |
| `handbrake` | 0 or 1 | Space | A |
| `jump` | 0 or 1 | Space | A |
| `run` | 0 or 1 | Shift | left stick pressed, LB |
| `interact` | 0 or 1 | E | X |
| `fire` | 0 or 1 | J, left mouse button | RB |
| `reset` | 0 or 1 | R | Back |
| `camera` | 0 or 1 | C | Y |
| `pause` | 0 or 1 | Escape, P | Start |

- A vehicle uses `throttle`, `brake`, `steer`, `handbrake`; a character `move_x`,
  `move_y`, `jump`, `run`. `reset` puts the player back, `camera` changes the view.
- `interact` and `fire` do nothing until a script reads them.
- A click on the game captures the mouse in `third_person` and `first_person`, and
  the mouse then looks round. In the other views the player drags. A game that is
  about pointing at things wants neither: see "Aiming with the mouse".
- Buttons are named as on an Xbox pad. Pads the browser reports with the standard
  layout work; others are ignored.

## Your own bindings

`input.actions` in `configure_game`: a name and its bindings.

```json
{"input": {"actions": {
  "horn": "KeyH",
  "boost": {"keys": ["ShiftLeft", "KeyB"], "gamepadButton": 1},
  "lean": [{"keys": ["KeyQ"], "scale": -1}, {"keys": ["KeyE"]}, {"gamepadAxis": 2}]
}}}
```

| Field | |
|-------|--|
| `keys` | `KeyboardEvent.code` names: `KeyA`, `Digit1`, `Space`, `Enter`, `ArrowUp`, `ShiftLeft`; `Mouse0` left, `Mouse1` middle, `Mouse2` right button |
| `gamepadButton` | a number or a list: 0 A, 1 B, 2 X, 3 Y, 4 LB, 5 RB, 6 LT, 7 RT, 8 Back, 9 Start, 10 and 11 the sticks pressed, 12 to 15 up, down, left, right |
| `gamepadAxis` | 0 left stick across, 1 left stick down, 2 and 3 the same of the right stick; right and down are +1 |
| `scale` | 1; -1 turns the value round, 0.5 halves it |
| `half` | `true` keeps only the positive side after `scale`: one direction of a stick |

- A binding is an object, a list of them, or just a key's name. The action's value
  is their sum, held to -1 to 1.
- **The name of a standard action replaces all its bindings**, gamepad too. To add
  a key, repeat the ones to keep:

```json
{"input": {"actions": {"jump": {"keys": ["Space", "KeyK"], "gamepadButton": 0}}}}
```

- `null` in a patch deletes your entry, and the standard bindings are back.
- A key may drive several actions. `Space` is both `jump` and `handbrake`; only
  the one the player's kind uses matters.
- Leave Escape to `pause`: the browser itself uses it to give the mouse back.

A new action does nothing by itself. A script reads it:

```js
fixedUpdate() {
	if (this.input.pressed('horn')) this.game.audio?.play('go');
}
```

`axis(name)` is the value, `down(name)` whether it is past half, `pressed(name)`
and `released(name)` the moment it changes: one fixed step in `fixedUpdate`, one
frame in `update`. Topic `scripting`.

## What the player is told

The first seconds of play show the main controls and the pause screen shows them
all, with the keys as you bound them. Actions of your own are not in that list.
Write the list yourself to add them; it replaces the whole list:

```json
{"hud": {"controls": [{"keys": ["W", "A", "S", "D"], "does": "Drive"}, {"keys": ["H"], "does": "Horn"}]}}
```

`"hud": {"hint": false}` hides the list at the start, a text shows that instead.

## Touch

On a phone or tablet, or at the first touch, controls appear on the screen:

- a vehicle: a steering pad, throttle and brake, and a `handbrake` button;
- anything else: a stick (pushed right out it runs) and a `jump` button;
- always pause, and reset, in the corner. Dragging the view looks round.

```json
{"input": {"touch": {"buttons": ["jump", "interact"]}}}
```

`buttons` lists the actions that get a button and replaces the default ones, so a
game that needs `interact` or `horn` has to name it here. `layout` is `"vehicle"`,
`"stick"` or `"none"`; left out, it follows the player. `"touch": false` leaves only
the pause button.

## Aiming with the mouse

For a shooting gallery, whack-a-mole, a point-and-click puzzle: the mouse points
at things, and a click or a tap acts on them.

```json
{"input": {"pointer": "aim"}}
```

| `pointer` | The mouse | A finger on the view |
|-----------|-----------|----------------------|
| `"look"` (default) | turns the view, captured or by dragging | turns the view |
| `"aim"` | a crosshair over the view, never captured; dragging does nothing | points there and presses `fire` for one step |

- The left button is `fire`, as in every game. The right stick moves the
  crosshair, so a gamepad can play too (RB fires); `look_x` and `look_y` then turn
  nothing.
- The view keeps still, so choose one that shows the targets: `"camera": {"mode":
  "fixed", "node": "Camera"}`. It works in the other modes too.
- **Nothing is hit by itself.** A script reads `fire` and asks
  `game.camera.pick()` what is there: topic `scripting`, example 4.
- `input.pointer` is `{ x, y, inside }`: x right, y up, each -1 to 1 from edge to
  edge, `(0, 0)` the middle. `inside` is false until the player has pointed at the
  view. It is there in every game; while the mouse is captured it is the middle.
- `input.setPointer(x, y)` points from code and wins over the player until
  `input.setPointer(null)`.
- The hint at the start and the pause screen say `Mouse` Aim, `Click` Shoot, and on
  a touch screen "Tap to shoot". Where that is the wrong word, write `hud.controls`.
- With no player there are no pads on a touch screen, only the pause button.

## Driving actions from code

`game.input.setVirtual(name, value)` presses an action; it wins over every device
until you give `null`. A playtest's `set` does exactly this.

```js
this.input.setVirtual('throttle', 1);
this.input.setVirtual('steer', -0.3); // right
this.input.setVirtual('throttle', null); // the player's again
```

- Buttons take 1 and 0 (or true and false). A press is a change from 0 to 1: set
  0 or `null` before the next one.
- It drives whatever listens to the player's controls. For another car, give it
  `"controls": "none"` and call `entity.get('vehicle').setInput({ throttle: 1, steer: 0 })`;
  a `character` has `setInput` too.
- During a race countdown everything but looking, `camera` and `pause` reads 0,
  virtual values too, and the handbrake is on. What `setInput` drives waits as
  well, and does at "Go" what it was last told.
- `input.hold(true)` holds the player the same way, for a cut scene; `false` lets
  go. It does not hold what `setInput` drives.
- `input.bind('horn', 'KeyH')` in a script does what `input.actions` does.
- `input.consume('interact')` uses up a press, so nothing else reacts to it until
  the player lets go.
