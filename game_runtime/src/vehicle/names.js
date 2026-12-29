// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

// Telling a car's wheels by what they're called.

const OUTER = new Set(['wheel', 'wheels', 'tire', 'tires', 'tyre', 'tyres', 'whl']);
const WHEEL = new Set([...OUTER, 'rim', 'rims', 'hub', 'hubcap']);
/** Things with "wheel" in their names that don't roll. */
const NOT = new Set(['steering', 'steer', 'arch', 'arches', 'well', 'wells', 'spare', 'house', 'housing', 'base', 'fender', 'guard', 'caliper', 'calipers', 'calliper', 'callipers']);
/** What isn't a wheel, but may have one: "wheel_axle_f" is an axle, and "axle_2_wheel_l" a wheel on it. The last word says which. */
const OWNERS = new Set(['axle', 'axles', 'chair', 'barrow']);
/** Goes round with a wheel, and is never one itself. */
const COVER = new Set(['cover', 'covers']);
const CORNERS = { fl: 'fl', lf: 'fl', fr: 'fr', rf: 'fr', rl: 'rl', lr: 'rl', bl: 'rl', lb: 'rl', rr: 'rr', br: 'rr', rb: 'rr' };
const ENDS = { front: 'f', fwd: 'f', forward: 'f', f: 'f', rear: 'r', back: 'r', b: 'r' };
const SIDES = { left: 'l', l: 'l', right: 'r', r: 'r' };

/** The name the file gave a node: three.js rewrites names with dots and spaces in them. */
export const fileName = (object) => (object.userData && typeof object.userData.name === 'string' && object.userData.name) || object.name || '';

/** "part_wheel_fl", "WheelFrontL", "Wheel.FL.001", "Front Left Tyre" -> lower-case words. */
function words(name) {
	return name
		.replace(/([a-z0-9])([A-Z])/g, '$1 $2')
		.replace(/([A-Z]+)([A-Z][a-z])/g, '$1 $2')
		.toLowerCase()
		.replace(/(wheels?|tires?|tyres?)(?=[a-z])/g, '$1 ') // "wheelfl", "wheelfrontleft"
		.replace(/(^|[^a-z])([fblr][fblr])(?=wheel|tire|tyre)/g, '$1$2 ')
		.replace(/(front|rear|back|left|right)(?=wheel|tire|tyre)/g, '$1 ')
		.replace(/(front|rear|back)(?=left|right)/g, '$1 ')
		.replace(/(left|right)(?=front|rear|back)/g, '$1 ')
		.split(/[^a-z]+/)
		.filter(Boolean);
}

const ofWheel = (list) => WHEEL.has(list.filter((word) => WHEEL.has(word) || OWNERS.has(word)).pop()) && !list.some((word) => NOT.has(word));

/** A wheel's cover, "Wheel_Cover_FL". */
export const coverName = (name) => {
	const list = words(name);
	return ofWheel(list) && list.some((word) => COVER.has(word));
};

/** A rim or a hub, with no word of the wheel round it: a steering wheel has those too. */
export const innerName = (name) => !!wheelName(name) && !words(name).some((word) => OUTER.has(word));

/** Null for a node that isn't a wheel, else `{ corner }`: "fl", "fr", "rl", "rr", or null when the name doesn't say which. */
export function wheelName(name) {
	const list = words(name);
	if (!ofWheel(list) || list.some((word) => COVER.has(word))) return null;
	const at = list.findIndex((word) => WHEEL.has(word));
	const rest = list.filter((_, i) => i !== at);
	for (const word of rest) if (CORNERS[word]) return { corner: CORNERS[word] };
	let end = null;
	let side = null;
	for (const word of rest) {
		// A lone "r" is the rear if the side is still to come, as in "wheel_r_l", and the right if the end has been said.
		if (word === 'r') {
			if (end) side ||= 'r';
			else if (rest.some((other) => other !== word && SIDES[other]) || rest.filter((other) => other === 'r').length === 2) end = 'r';
			else side ||= 'r';
		} else if (ENDS[word]) end ||= ENDS[word];
		else if (SIDES[word]) side ||= SIDES[word];
	}
	return { corner: end && side ? end + side : null };
}
