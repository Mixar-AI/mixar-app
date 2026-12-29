// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

import * as THREE from 'three/webgpu';

import { Component } from '../core/component.js';
import { SOUNDS, lengthOf, playRecipe } from './synth.js';

const here = new THREE.Vector3();

/**
 * A sound that belongs to an entity: music, a waterfall, an alarm. `name` is a
 * built-in sound, `src` a file of the game. A script plays it with
 * `entity.get('sound').play()`. In a headless game it does nothing.
 *
 * It is heard only while its entity is active. Switched off with it, a loop
 * or an `autoplay` starts again from its beginning when the entity is back; a
 * single sound that a script played is over.
 */
export class Sound extends Component {
	static type = 'sound';
	static defaults = { name: '', src: '', loop: false, volume: 1, autoplay: false, spatial: false };

	init() {
		this.playing = false;
		this._run = 0;
		/** To be played as soon as the entity is active. */
		this._due = false;
		const { audio } = this.game;
		const { name, src } = this.props;
		if (!name && !src) throw new Error('sound: needs a `name` (a built-in sound) or a `src` (a file of the game)');
		if (name && !src && !SOUNDS[name]) throw new Error(`sound: no built-in sound "${name}" (${Object.keys(SOUNDS).join(', ')})`);
		if (audio && src) audio.load(src);
		this._unlisten = this.entity.on('active_changed', ({ active }) => this._switched(active));
	}

	start() {
		if (!this.props.autoplay) return;
		if (this.entity.active) this.play();
		else this._due = true;
	}

	play() {
		const { audio } = this.game;
		if (!audio || this.playing) return;
		if (!this.entity.active) {
			if (this.props.loop) this._due = true;
			return;
		}
		const run = ++this._run;
		this.playing = true;
		audio.whenReady((output) => {
			if (run === this._run) this._begin(audio, output, run);
		});
	}

	stop() {
		this._due = false;
		this._silence();
	}

	update() {
		if (this._panner) this._place(this._panner);
	}

	dispose() {
		if (this._unlisten) this._unlisten();
		this.stop();
	}

	snapshot() {
		return { playing: this.playing };
	}

	_switched(active) {
		if (active) {
			if (!this._due) return;
			this._due = false;
			this.play();
		} else {
			if (this.playing) this._due = this.props.loop || this.props.autoplay;
			this._silence();
		}
	}

	/** End what is heard now. The notes of a built-in sound are laid out ahead, so it's cut off where it comes out. */
	_silence() {
		this._run += 1;
		this.playing = false;
		clearTimeout(this._again);
		if (this._source) {
			this._source.onended = null;
			this._source.stop();
		}
		if (this._out) this._out.disconnect();
		this._source = this._panner = this._out = null;
	}

	async _begin(audio, output, run) {
		const { name, src, loop, volume, spatial } = this.props;
		let into = (this._out = output.context.createGain());
		into.connect(output.world);
		if (spatial) {
			const panner = (this._panner = output.context.createPanner());
			panner.panningModel = 'equalpower';
			panner.distanceModel = 'inverse';
			panner.refDistance = 4;
			panner.rolloffFactor = 1.2;
			this._place(panner);
			panner.connect(into);
			into = panner;
		}
		if (!src) {
			this._recipe(output, SOUNDS[name], { volume, into, loop, run });
			return;
		}
		const buffer = await audio.buffer(src);
		if (!buffer || run !== this._run) return;
		this._source = audio.playBuffer(buffer, { volume, loop, into });
		this._source.onended = () => {
			if (run === this._run) this.stop();
		};
	}

	/** A built-in sound loops by being played again, with a breath in between. */
	_recipe(output, recipe, options) {
		if (options.run !== this._run) return;
		if (this.game.state !== 'paused') playRecipe(output, recipe, options);
		this._again = setTimeout(() => {
			if (options.loop) this._recipe(output, recipe, options);
			else if (options.run === this._run) this.stop();
		}, (lengthOf(recipe) + (options.loop ? 0.4 : 0)) * 1000);
	}

	_place(panner) {
		this.entity.object3d.getWorldPosition(here);
		if (panner.positionX) {
			panner.positionX.value = here.x;
			panner.positionY.value = here.y;
			panner.positionZ.value = here.z;
		} else panner.setPosition(here.x, here.y, here.z);
	}
}
