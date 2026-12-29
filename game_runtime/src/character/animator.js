// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import * as THREE from 'three/webgpu';

export const STATES = ['idle', 'walk', 'run', 'jump', 'fall'];
/** What to play when a state has no clip of its own. */
const INSTEAD = { idle: [], walk: ['run'], run: ['walk'], jump: ['fall'], fall: ['jump'] };
const FADE = 0.2; // s
const DRIFT = 0.25; // Of the character's height: a loop that ends this far from where it began was made to walk away

/**
 * Plays a model's own clips for what the character is doing, fading from one to the next. Clips are found by the names
 * given, else by a name with the state's word in it. Only clips that move something in this model count.
 */
export class Animator {
	/** `names` is the `animations` prop. `warn(message)` hears about names that aren't there. */
	constructor(object, clips, names, height, warn) {
		this.state = null;
		this.action = null;
		this.actions = {};
		const inside = new Set();
		object.traverse((o) => o !== object && inside.add(o.name).add(o.uuid));
		const mine = clips.map((clip) => fitClip(clip, object, inside)).filter(Boolean);
		if (!mine.length) return;
		const chosen = {};
		for (const state of STATES) {
			const wanted = names && names[state];
			const same = (clip) => clip.name.toLowerCase() === String(wanted).toLowerCase();
			chosen[state] = (wanted && mine.find(same)) || byWord(mine, state);
			if (wanted && !mine.some(same)) warn(`there is no clip "${wanted}" that moves this model (it has ${mine.map((clip) => clip.name).join(', ')})`);
		}
		if (!STATES.some((state) => chosen[state])) {
			warn(`none of its clips is named for idle, walk, run, jump or fall, so it doesn't move: set "animations" (it has ${mine.map((clip) => clip.name).join(', ')})`);
			return;
		}
		this.mixer = new THREE.AnimationMixer(object);
		for (const state of STATES) {
			const clip = chosen[state];
			if (!clip) continue;
			const action = this.mixer.clipAction(state === 'jump' || state === 'fall' ? clip : inPlace(clip, object, height));
			if (state === 'jump') {
				action.setLoop(THREE.LoopOnce);
				action.clampWhenFinished = true;
			}
			this.actions[state] = action;
		}
	}

	/** Each frame: what it's doing, and how fast its feet should go (1 is as made). */
	update(dt, state, pace = 1) {
		if (!this.mixer) return;
		if (state !== this.state) {
			this.state = state;
			const to = this.actions[state] || INSTEAD[state].map((other) => this.actions[other]).find(Boolean) || null;
			// Nothing for being in the air: carry on with what it was doing. Nothing for standing still: back to its rest pose.
			if (to !== this.action && (to || state === 'idle')) {
				if (this.action) this.action.fadeOut(FADE);
				if (to) to.reset().fadeIn(this.action ? FADE : 0).play();
				this.action = to;
			}
		}
		if (this.action) this.action.setEffectiveTimeScale(pace);
		this.mixer.update(dt);
	}

	/** The clip that's playing, or null. */
	get playing() {
		return this.action ? this.action.getClip().name : null;
	}

	dispose() {
		if (!this.mixer) return;
		this.mixer.stopAllAction();
		this.mixer.uncacheRoot(this.mixer.getRoot());
		this.mixer = this.action = null;
		this.actions = {};
	}
}

/** The clip with only the tracks that move something under the object: not the object itself, which physics moves. Null if there are none. */
function fitClip(clip, object, inside) {
	const tracks = clip.tracks.filter((track) => {
		const { nodeName } = THREE.PropertyBinding.parseTrackName(track.name);
		return nodeName !== object.name && inside.has(nodeName);
	});
	return tracks.length ? new THREE.AnimationClip(clip.name, clip.duration, tracks) : null;
}

/** "Armature|Walk" over "walk_backwards_injured", and "Run" over "Trunk". */
function byWord(clips, state) {
	const having = clips.filter((clip) => clip.name.toLowerCase().includes(state));
	const whole = having.filter((clip) => clip.name.replace(/([a-z])([A-Z])/g, '$1 $2').toLowerCase().split(/[^a-z]+/).includes(state));
	return (whole.length ? whole : having).sort((a, b) => a.name.length - b.name.length)[0] || null;
}

/** A walk that was made to cover ground slides the model out of its capsule and snaps back: take the distance out of it. */
function inPlace(clip, object, height) {
	const tracks = clip.tracks.map((track) => {
		const { nodeName, propertyName } = THREE.PropertyBinding.parseTrackName(track.name);
		const { times, values } = track;
		const last = values.length - 3;
		if (propertyName !== 'position' || times.length < 2 || values.length !== times.length * 3) return track;
		const gone = [0, 1, 2].map((i) => values[last + i] - values[i]);
		const node = object.getObjectByName(nodeName);
		const scale = node && node.parent ? node.parent.getWorldScale(new THREE.Vector3()).x : 1;
		if (Math.hypot(...gone) * scale < DRIFT * height) return track;
		const still = track.clone();
		const span = times[times.length - 1] - times[0];
		for (let i = 0; i < times.length; i++) for (let j = 0; j < 3; j++) still.values[i * 3 + j] -= (gone[j] * (times[i] - times[0])) / span;
		return still;
	});
	return new THREE.AnimationClip(clip.name, clip.duration, tracks);
}
