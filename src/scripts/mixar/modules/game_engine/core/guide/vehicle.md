<!-- SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited -->
<!-- SPDX-License-Identifier: GPL-2.0-or-later -->

# vehicle: a car that drives

Use `setup_vehicle` (topic `authoring`). It measures the model and writes the
component. This topic is for getting the model right, tuning, and faults.

```python
setup_vehicle("Car", front="-Y", preset="sport")
set_entities([{"object": "Car", "components": {"vehicle": {"tune": {"torque": 600}}}}])
```

The engine works out springs, tyres, engine, gears and brakes for each wheel. A
wheel is a ray straight down, not a solid thing. The car makes its own rigid
body: never give it, or anything under it, a solid `body`.

## What the model needs

- **Real size**: a car is about 4 m long. At a hundredth of that it does not drive.
- **Every wheel an object of its own** under the car's root, or it drives with
  wheels that do not turn. A wheel spins about its measured middle, wherever its
  origin is.
- Everything that belongs to the car is under the root.

Names tell which wheel is which. A name needs a wheel word and a corner:

| | |
|-|-|
| Wheel word | `wheel`, `tire`, `tyre`, `whl`. A rim or hub apart from its tyre is hung on it by `setup_vehicle` |
| Corner | `fl` `fr` `rl` `rr`, `lf` `rf` `lr`, `bl` `br`, or `front`/`rear`/`back` with `left`/`right`/`l`/`r` |
| Good | `wheel_fl`, `Wheel.FL.001`, `WheelFrontL`, `Front Left Tyre`, `Tire_BL` |
| Not a wheel | names with `steering`, `arch`, `well`, `spare`, `fender`, `guard`, `housing`, `caliper`, `cover`, `axle` |

An axle's name may come first: `axle_2_wheel_l` is a wheel, `wheel_axle_f` is not.
A `wheel_cover_fl` goes round with the wheel it sits on.
Wheels with no corner in the name (`wheel_1`) are sorted by where they are, and
then only `front` tells which end leads.

**More or fewer than four wheels**: `setup_vehicle` writes `wheels` as `null`, and
the engine finds and turns every one. Each needs a wheel word in its name (`wheel_1`
to `wheel_6` will do).

- A truck's six: two rear axles carry it as one. If one of the six has no wheel word,
  or you name four in `wheels` yourself, only four turn; `warnings` says which do not.
- A bike or a three-wheeler drives like a car and stays up: it does not lean. With no
  wheel word in the names it comes out `virtual`, and its wheels do not turn.

**A one-piece model** has no wheels to find. `setup_vehicle` cuts them out when they
are loose pieces of the mesh (`split`). When it cannot (`virtual`) it writes the
whole car's `size`, and `wheel_data`: four places to stand, in the car's own space,
that nobody sees.

```json
"wheel_data": [
  { "x": 0.77, "y": 0.33, "z": 1.26, "radius": 0.33, "front": true },
  { "x": -0.77, "y": 0.33, "z": 1.26, "radius": 0.33, "front": true },
  { "x": 0.77, "y": 0.33, "z": -1.26, "radius": 0.33, "front": false },
  { "x": -0.77, "y": 0.33, "z": -1.26, "radius": 0.33, "front": false }
]
```

`y` is the wheel's centre, so `y` minus `radius` is where the ground is.

## Props and defaults

| Prop | Default | |
|------|---------|--|
| `controls` | `"player"` | `"none"`: a script drives |
| `preset` | `"sport"` | below |
| `tune` | `{}` | numbers that replace the preset's |
| `forward` | `"+z"` | the nose in engine space. Blender's `-Y` is `+z`, `+Y` is `-z`, X is the same |
| `wheels` | `null` | `{ "fl": name, ... }`; `null` finds them by name |
| `wheel_data` | `null` | above; when set, no wheel is looked for |
| `size` | `null` | `{ width, height, length }` of the whole car in metres, `height` from the road to the roof; `null` measures the model |
| `shell` | `null` | the solid part: `"car"` or `"box"`, below. `null` is `"box"` for the preset `truck` and `"car"` for the others |
| `auto_flip` | `true` | rights itself after 2 s on its roof or side |

`size` is what the car hits things with, what sensors notice, and how high its
weight sits. Leave it `null` when the wheels are objects; `setup_vehicle` gives it
only with `wheel_data`. A height without the wheels makes the car too low: it drives
through beams and misses coins at roof height.

`shell` is the shape of the solid part:

| `shell` | Solid | For |
|---------|-------|-----|
| `"car"` | full length up to two thirds of the height; above that a cabin, 44% of the length and 80% of the width | cars, pickups, anything low at the front or back |
| `"box"` | full length and width up to the roof, edges rounded | box trucks, vans, buses |

It changes what the vehicle hits, not how it drives. A van on another preset than
`truck` needs `"box"`, and a pickup or a tractor on `truck` needs `"car"`:

```python
set_entities([{"object": "Van", "components": {"vehicle": {"shell": "box"}}}])
```

## Presets, measured

A 4.2 m car (`truck` 7.5 m, `kart` 1.9 m) on flat `tarmac`:

| `preset` | 0-100 km/h | Top speed | 80 to 0 | For |
|----------|-----------|-----------|---------|-----|
| `sport` | 3.8 s | 230 km/h | 23 m | roads and racing; the default |
| `rally` | 3.5 s | 208 km/h | 23 m | soft, slides easily |
| `truck` | 14.1 s | 104 km/h | 37 m | 6 t: slow to go, stop and turn |
| `kart` | 3.9 s | 126 km/h | 20 m | light and instant, tight tracks |
| `arcade` | 3.1 s | 167 km/h | 17 m | anyone: grips and hardly slides |

Torque and brakes are fitted to the wheels' size, so a preset drives alike on a
small car and a big one.

## `tune`

Change one or two. These are for `sport`:

| Key | `sport` | Effect |
|-----|---------|--------|
| `torque` | 430 | Nm, pull. Halved: 0-100 in 7.6 s. It hardly moves the top speed |
| `finalDrive` | 3.9 | gearing, sets the top speed: 3 gives 278 km/h, 5.5 gives 164 |
| `mass` | 1300 | kg. Doubled: 0-100 in 7.0 s, 80 to 0 in 41 m |
| `gripScale` | 1.05 | corners: 0.7 is 0.76 g at 60 km/h, 1.05 is 1.1 g, 1.5 is 1.55 g |
| `brakeTorque` | 4800 | Nm. Halved: 80 to 0 in 39 m. More hardly helps: the tyres are at their limit |
| `stability` | 0.25 | 0 to 1, stops it spinning. A flat-out slalom drifts 24° at 0, 13° at 0.25, 5° at 0.8 |
| `airLevel` | 0.3 | 0 to 1, levels it in the air. 0.3 lands flat off a 25° ramp at full throttle; more changes nothing |
| `lock` | 0.6 | radians, matters at walking pace only: turns in a 6.4 m radius at 0.4, 2.9 m at 0.9 |
| `steerRate` | 3.6 | how fast the wheel follows a key |
| `downforce` | 0.4 | grip that grows with speed: 3 adds 15% at 120 km/h |
| `frontDrive` | 0.35 | share of the drive to the front: 0 rear, 1 front |
| `handbrakeTorque` | 3400 | Nm: at 1000 the back no longer comes round |
| `comHeight` | 0.48 | m, the centre of mass. Leave it out: it is kept low enough not to tip |
| `assists` | true | ABS, traction control, steering help |

Also `hertz` (spring stiffness) and `damping`, each `[front, rear]`, `antiRoll`,
`travel`, `gears`, `redline`. A key that does not exist, or a number where a pair
belongs, is left out with a warning.

## Surfaces

`surface` on the **ground's** `body` is what the tyres feel:

| `surface` | 0-80 km/h | 80 to 0 |
|-----------|-----------|---------|
| `tarmac` | 2.9 s | 23 m |
| `gravel` | 3.2 s | 27 m |
| `dirt` | 3.4 s | 30 m |
| `grass` | 4.4 s | 35 m |
| `sand` | 5.5 s | 36 m |
| `snow` | 7.4 s | 54 m |
| `ice` | 19.6 s | 144 m |

Any other name drives as `tarmac`. A body has one surface: make the road and the
grass two objects.

## From a script

`const car = entity.get('vehicle')`:

- `car.setInput({ throttle, brake, steer, handbrake })`: 0 to 1, `steer` -1 to 1
  with **left positive**. It holds until the next call and wins over the player;
  `setInput(null)` lets go. `brake` when stopped is reverse. While a race counts
  down nobody drives, scripted or not: what is set then starts at "go".
- `car.reset()` puts it back where it last stood safely, as R does.
  `car.reset([x, y, z], yaw)` puts it there; yaw in radians, 0 is +Z, left positive.
- Read `speed` (m/s), `forwardSpeed` (negative backwards), `rpm`, `gear` (-1 is
  reverse), `throttle`, `steer`, `grounded`, `slip` (past 1 a tyre slides).
- Events: `vehicle_land { speed }`, `vehicle_flip`, and `collision` (topic `physics`).
- A boost: `physics.applyImpulse(entity, [0, 0, mass * metresPerSecond])`.

A playtest shows `speed`, `speed_kmh`, `rpm`, `gear`, `grounded`, `upside_down`,
`throttle` and `steer`, and the engine's warnings as lines that start with `Physics:`.

## When something is wrong

| Fault | Look at | Cure |
|-------|---------|------|
| **does not move**, `throttle` 0 | `controls` is `none`, a race's countdown is running, or a script holds `setInput` | `setup_vehicle(..., player=True)`; `setInput(null)` |
| **does not move**, `throttle` 1, `grounded` false | something solid is inside or under it and holds it up; or it is tiny | take the `body` off that object; scale the model to real size |
| **drives backwards or sideways** | `front` | the way the nose points in the model's own space, not in the scene |
| **wheels spin backwards** | they always roll the way the car moves: if it also drives tail first, `front` is wrong | at speed it is only what spokes look like on film |
| wheels do not turn, or only four of them do | `method` was `virtual`, or `warnings` names them | make each an object with a wheel word in its name, run `setup_vehicle` again without `wheels` |
| a wheel stays behind, or a part does | it is not under the car's root | parent it, run `setup_vehicle` again |
| **flips** | `comHeight` in `tune` | take it out: 0.9 rolls a `sport` over in a slalom, the fitted one stays flat |
| spins, hard to hold | `stability` | 0.6, or `preset` `arcade` |
| will not slide | `preset` | `rally`, `stability` 0, or a looser `surface` |
| **sinks at the start** | the ground has no `body` | `setup_world()` |
| **jumps at the start** | a solid thing overlaps it, or its spawn marker is in the air | move it; put the marker 0.3 m above the ground |
| the top of a van or a bus goes into a beam or a wall | `shell` | `"box"` |
| a pickup or a tractor is stopped by something over its bed or bonnet | `shell` | `"car"` |
| drives through planks and crates | wheels do not stand on `dynamic` bodies, only its body hits them | make ramps and bridges `static` |
| slides off a ferry | tyres do not follow ground that moves sideways; lifts are fine | carry it by script, or do without |

A car set down in the ground is lifted onto it before the first step.
