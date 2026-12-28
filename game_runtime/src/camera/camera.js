// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import * as THREE from 'three/webgpu';

import { System } from '../core/system.js';
import { impactOf } from '../gameplay/impact.js';
import { resolveTarget } from '../gameplay/util.js';
import { LOOK_RATE } from '../input/input.js';
import { Shake, ease, fitFov, smoothstep } from './math.js';
import { pickAt, projectOnto, rayAt } from './picking.js';
import { ChaseRig, FirstPersonRig, FixedRig, OrbitRig, TopDownRig } from './rigs.js';
import { Subject, sceneSubject } from './subject.js';

export const MODES = ['chase', 'third_person', 'first_person', 'orbit', 'top_down', 'fixed'];
/** Modes that take over the mouse: a click on the game captures it. */
const LOCKING = new Set(['third_person', 'first_person']);
/** Kept clear in front of a wall, so the near plane never cuts into it. */
const CLEARANCE = 0.3;
const CLOSEST = 0.6;

/** The mode for a manifest that names none (or the shell's "follow"), from what the player is. */
export function defaultMode(player) {
	if (!player) return 'orbit';
	return player.has('vehicle') ? 'chase' : 'third_person';
}

/** What the `camera` button goes through. A view chosen for the whole game (from above, fixed, an orbit) has nothing to cycle. */
export function cycleOf(mode, player, asked) {
	if (Array.isArray(asked)) return asked.filter((name) => MODES.includes(name));
	if (mode === 'chase' || (mode === 'first_person' && player && player.has('vehicle'))) return ['chase', 'first_person', 'top_down'];
	if (mode === 'third_person' || mode === 'first_person') return ['third_person', 'first_person'];
	return [mode];
}

/** The game's view: one camera and the rig that moves it. */
export class CameraSystem extends System {
	static id = 'camera';
	static order = 900;
	static headless = false;
	static runsWhenPaused = true;

	constructor(game) {
		super(game);
		const settings = game.manifest.camera || {};
		this.settings = settings;
		this.active = new THREE.PerspectiveCamera(settings.fov || 55, 1, settings.near || 0.1, settings.far || 4000);
		this.active.position.set(0, 3, -8);
		this.active.lookAt(0, 1, 0);
		this.mode = null;
		this._target = undefined;
		this._rig = null;
		this._subject = null;
		this._shake = new Shake();
		this._pull = 1;
		this._blend = null;
		this._drawn = false;
		this._show = null;
		this._hidden = null;
		/** What the game's last `pick` found, for a playtest to see. */
		this._picked = null;
		this._stops = [];
	}

	ready() {
		const { game, settings } = this;
		if (settings.target) this.target = settings.target;
		const known = MODES.includes(settings.mode);
		this._subject = null; // Measured from here on, with every component's model in place
		if (settings.mode && !known && settings.mode !== 'follow') game.reportError(new Error(`camera: no mode "${settings.mode}" (${MODES.join(', ')})`), 'manifest');
		this.setMode(known ? settings.mode : defaultMode(game.player));
		this._cycle = cycleOf(this.mode, game.player, settings.modes);
		this._resize();
		this._stops.push(
			game.on('respawn', ({ entity }) => {
				if (entity !== this.target) return;
				this._subject.placed();
				this._settle();
				if (this._show) this._show.snap(this._subject);
				this._glide(0);
			}),
			game.on('collision', (event) => {
				// Each side of a contact tells of it: the target's own is the one that counts.
				if (event.entity !== this.target) return;
				const hit = impactOf(event, this.target);
				if (hit > 0.15) this.shake(hit * 0.8);
			}),
			game.on('state', ({ state, from }) => this._stateChanged(state, from)),
		);
		// Behind the title screen the camera goes slowly round the player.
		if (game.manifest.screens?.title && this.mode !== 'fixed') this._present();
		this.lateUpdate(0);
	}

	/** The entity the camera follows. Set an entity, an id or "player"; null is the player again. */
	get target() {
		if (this._target && !this._target.destroyed) return this._target;
		return this.game.player;
	}
	set target(value) {
		this._target = typeof value === 'string' ? resolveTarget(this.game, value) : value || null;
		if (typeof value === 'string' && !this._target) this.game.reportError(new Error(`camera: nothing in the game is called "${value}"`), 'camera');
	}

	/**
	 * "Forward" for controls that follow the view: the way the game's own view faces, as a heading in radians (0 along +Z, left
	 * positive), or the way that is up the screen when it looks straight down. It is where the view comes to rest, right from the
	 * first step after a start, a respawn or a change of mode. The glide there, the slow turn behind the title and the win screen
	 * and a shake move the drawn camera (`active`) only: steering by that one would bend the player's path.
	 */
	get yaw() {
		return this._rig ? this._rig.bearing : 0;
	}

	/** Change the view. `options` go over the manifest's camera settings: { target, distance, height, fov, node, cut, ... }. */
	setMode(mode, options = {}) {
		if (!MODES.includes(mode)) {
			this.game.reportError(new Error(`camera: no mode "${mode}" (${MODES.join(', ')})`), 'camera');
			return;
		}
		if (options.target !== undefined) this.target = options.target;
		// A distance or height chosen for one mode means nothing in another.
		const { distance, height, ...common } = this.settings;
		const own = mode === this.settings.mode || !MODES.includes(this.settings.mode) ? { distance, height } : {};
		const rig = this._makeRig(mode, clean({ ...common, ...own, ...options }));
		if (!rig) return;
		const inside = mode === 'first_person' || this.mode === 'first_person';
		this.mode = mode;
		this._change(rig, options.cut || inside || mode === 'fixed' ? 0 : 0.7);
		const { input } = this.game;
		if (input) input.pointerMode = LOCKING.has(mode) ? 'lock' : 'drag';
	}

	/** The line from the eye through a place in the view (-1..1, y up; without arguments, where the player points): `{ origin, direction }`. */
	ray(x, y) {
		const at = this._place(x, y);
		return rayAt(this.active, at.x, at.y);
	}

	/**
	 * The nearest active entity drawn where the player points, or at `x`, `y`: `{ entity, point, distance }` or null. It needs no
	 * physics body. `tag` keeps only entities with it, `exclude` leaves out an entity or a list, `maxDistance` is in metres.
	 */
	pick({ x, y, maxDistance, tag, exclude } = {}) {
		const at = this._place(x, y);
		const hit = pickAt(this.game, this.active, { ...at, maxDistance, tag, exclude });
		this._picked = { entity: hit ? hit.entity.id : null, distance: hit ? hit.distance : null, ...at, t: this.game.time.elapsed };
		return hit;
	}

	/** Where an entity or a point of the world is in the view: `{ x, y, visible }`. */
	project(what) {
		return projectOnto(this.active, what);
	}

	/** Knock the view: 0.2 is a bump, 1 a crash. */
	shake(amount = 0.5) {
		this._shake.add(Number(amount) || 0);
	}

	/** The next view of the player's list. */
	next() {
		if (this._show || this._cycle.length < 2) return;
		this.setMode(this._cycle[(this._cycle.indexOf(this.mode) + 1) % this._cycle.length]);
	}

	fixedUpdate() {
		if (this.game.input?.pressed('camera')) this.next();
	}

	lateUpdate(dt) {
		this._resize();
		if (this.game.state === 'paused') return;
		const rig = this._show || this._rig;
		// The title and the end screen write on the left: the player stands to the right of it, if there is room.
		if (this._show) this._show.aside = 0.4 * smoothstep(this.active.aspect, 1, 1.5);
		if (!rig) return;
		if (this._read(dt)) rig.snap(this._subject);
		const subject = this._subject;
		rig.update(subject, dt, this._look(dt));
		this._apply(rig.view, dt);
		this._hideTarget(rig instanceof FirstPersonRig && !subject.isVehicle);
	}

	snapshot() {
		const { position } = this.active;
		const snap = { mode: this.mode, target: this.target ? this.target.id : null, position: position.toArray().map((value) => Math.round(value * 100) / 100) };
		if (this._picked) snap.pick = { ...this._picked };
		return snap;
	}

	dispose() {
		for (const stop of this._stops) stop();
		this._hideTarget(false);
	}

	// --- Internals
	/** A place in the view; what is left out is where the player points. */
	_place(x, y) {
		const at = this.game.input?.pointer || { x: 0, y: 0 };
		return { x: Number.isFinite(x) ? x : at.x, y: Number.isFinite(y) ? y : at.y };
	}

	_makeRig(mode, options) {
		switch (mode) {
			case 'chase':
				return new ChaseRig(options);
			case 'third_person':
				return new OrbitRig({ ...inRadians(options), align: true });
			case 'first_person':
				return new FirstPersonRig(options);
			case 'top_down':
				return new TopDownRig(options);
			case 'fixed': {
				const { nodes, cameras } = this.game.platform;
				const node = options.node ? nodes?.get(options.node) || this.game.find(options.node)?.object3d : cameras?.[0];
				if (node) return new FixedRig(options, node);
				this.game.reportError(new Error(options.node ? `camera: the scene has no "${options.node}"` : 'camera: mode "fixed" needs `node`, the name of a camera in the scene'), 'camera');
				return this._rig ? null : new OrbitRig(inRadians(options));
			}
			default:
				// It turns until the player drags the view. Where the mouse aims, nobody could stop it.
				return new OrbitRig({ auto: this.game.input?.aiming ? 0 : 0.12, ...inRadians(options) });
		}
	}

	/** Hand the view to a rig, gliding there from the view as it is now. */
	_change(rig, seconds) {
		this._show = null;
		this._rig = rig;
		this._settle();
		this._glide(seconds);
	}

	/** Put the game's own rig in its place round the target as that stands now, so `yaw` is right before the next frame is drawn. */
	_settle() {
		this._read(0);
		this._rig.snap(this._subject);
		this._rig.update(this._subject, 0, NO_LOOK);
	}

	/** Go from the view as it was last drawn to the rig's in `seconds`; with 0, at once. */
	_glide(seconds) {
		this._pull = 1;
		this._blend = seconds > 0 && this._drawn ? { position: this._still.clone(), quaternion: this._stillTurn.clone(), fov: this._stillFov, left: seconds, seconds } : null;
	}

	/** The slow turn round the player behind the title and the win screen. */
	_present() {
		this._show = new OrbitRig({ auto: 0.12, pitch: 0.16, fov: this.settings.fov || 55, from: 2.45 });
		this._show.snap(this._subject);
	}

	_stateChanged(state, from) {
		if (state === 'playing' && from === 'ready') {
			// The target was put at its start a moment ago. The title's view may be of somewhere else entirely: nobody wants to fly there.
			const far = this._subject.placed();
			this._change(this._rig, this._show && !far ? 0.9 : 0);
		} else if (state === 'won' && this.mode !== 'fixed' && this.mode !== 'top_down') {
			this._show = new OrbitRig({ auto: 0.2, pitch: 0.25, fov: this.settings.fov || 55, heading: this.yaw });
			this._show.snap(this._subject);
			this._glide(1.2);
		}
	}

	/** Look at the target as it stands now. Returns true when the view has to start afresh: it is another one, or has jumped. */
	_read(dt) {
		const { target } = this;
		const other = !this._subject || this._subject.entity !== target;
		if (other) this._subject = target ? new Subject(target) : sceneSubject(this.game.scene);
		const jumped = this._subject.read(dt);
		if (jumped || (other && !this._blend)) this._glide(0);
		return other || jumped;
	}

	_look(dt) {
		const { input } = this.game;
		if (!input || this.game.state === 'ready') return NO_LOOK;
		// In a game that aims, the mouse and the right stick point, and the view keeps still.
		const turn = input.aiming ? 0 : LOOK_RATE * dt;
		return { x: input.axis('look_x') * turn, y: input.axis('look_y') * turn, zoom: input.takeZoom?.() || 0, captured: !!input.devices?.locked };
	}

	/** Put the rig's view on the camera: out of the walls, glided in, shaken. */
	_apply(view, dt) {
		const { active } = this;
		const position = place.copy(view.position);
		if (view.pivot) this._clear(view.pivot, position, dt);
		active.position.copy(position);
		if (view.quaternion) active.quaternion.copy(view.quaternion);
		else active.lookAt(view.target);
		let { fov } = view;

		const blend = this._blend;
		if (blend) {
			blend.left -= dt;
			const share = smoothstep(1 - blend.left / blend.seconds, 0, 1);
			active.position.lerpVectors(blend.position, position, share);
			active.quaternion.slerpQuaternions(blend.quaternion, spin.copy(active.quaternion), share);
			fov = blend.fov + (fov - blend.fov) * share;
			if (blend.left <= 0) this._blend = null;
		}
		this._drawn = true;
		this._still.copy(active.position);
		this._stillTurn.copy(active.quaternion);
		this._stillFov = fov;

		const [pitch, yaw, roll] = this._shake.update(dt);
		if (pitch || yaw || roll) {
			const calm = this._calm ? 0.25 : 1;
			active.quaternion.multiply(spin.setFromEuler(angles.set(pitch * calm, yaw * calm, roll * calm)));
		}
		const wanted = fitFov(fov, active.aspect);
		if (Math.abs(wanted - active.fov) > 0.01) {
			active.fov = wanted;
			active.updateProjectionMatrix();
		}
		active.updateMatrixWorld();
	}

	/** Pull `position` in towards `pivot` to where nothing solid stands between: at once going in, gently coming out. */
	_clear(pivot, position, dt) {
		const { physics } = this.game;
		const away = spare.subVectors(position, pivot);
		const distance = away.length();
		if (!physics || !physics.raycast || distance < CLOSEST) return;
		away.divideScalar(distance);
		const hit = physics.raycast(pivot, away, distance + CLEARANCE, { exclude: this.target, sensors: false });
		// Something that can be knocked over, or drives by, is not a wall.
		const solid = hit && !(hit.entity && (hit.entity.get('body')?.props.type === 'dynamic' || hit.entity.has('vehicle') || hit.entity.has('character')));
		const free = solid ? Math.max(CLOSEST, hit.distance - CLEARANCE) / distance : 1;
		this._pull = free < this._pull ? free : this._pull + (Math.min(1, free) - this._pull) * ease(4, dt);
		if (this._pull < 0.999) position.copy(pivot).addScaledVector(away, distance * this._pull);
	}

	/** Seen from inside, the player's own model would fill the screen. */
	_hideTarget(hide) {
		if (this._hidden && (!hide || this._hidden !== this.target)) {
			this._hidden.object3d.visible = this._hidden.active;
			this._hidden = null;
		}
		if (hide && this.target) {
			this._hidden = this.target;
			this._hidden.object3d.visible = false;
		}
	}

	_resize() {
		const { container, canvas } = this.game.platform;
		const box = container || canvas;
		const aspect = box && box.clientWidth > 0 && box.clientHeight > 0 ? box.clientWidth / box.clientHeight : this.active.aspect;
		if (Math.abs(aspect - this.active.aspect) < 1e-4) return;
		this.active.aspect = aspect;
		this.active.updateProjectionMatrix();
	}

	/** The camera without the shake, to glide from. */
	_still = new THREE.Vector3();
	_stillTurn = new THREE.Quaternion();
	_stillFov = 55;
	_calm = typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches;
}

const NO_LOOK = { x: 0, y: 0, zoom: 0, captured: false };
const spare = new THREE.Vector3();
const place = new THREE.Vector3();
const spin = new THREE.Quaternion();
const angles = new THREE.Euler();

/** A game gives its angles in degrees, as everywhere in a manifest; an orbit reckons in radians. */
function inRadians(options) {
	const turned = { ...options };
	for (const name of ['heading', 'pitch']) if (name in turned) turned[name] = THREE.MathUtils.degToRad(Number(turned[name]) || 0);
	return turned;
}

/** Drop what is not set, so that it does not hide a default. */
function clean(options) {
	return Object.fromEntries(Object.entries(options).filter(([, value]) => value !== null && value !== undefined));
}
