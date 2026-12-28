// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

/**
 * Map a glTF file's own node names to the objects three made from them.
 *
 * GLTFLoader rewrites names (`Wheel.FL` becomes `WheelFL`, `Big Rock` becomes
 * `Big_Rock`, a repeated name gets a suffix), and the manifest is keyed on
 * the name in the file, which is the Blender object's. `associations` is the
 * loader's own object -> `{ nodes: index }` map (`gltf.parser.associations`).
 *
 * A skeleton's bones are nodes too. When a bone and an object share a name
 * the object wins; between equals the first in the file wins.
 */
export function mapNodeNames(json, associations) {
	const byIndex = new Map();
	for (const [object, reference] of associations) {
		if (object && object.isObject3D && reference && reference.nodes !== undefined && !byIndex.has(reference.nodes)) {
			byIndex.set(reference.nodes, object);
		}
	}
	const joints = new Set();
	for (const skin of (json && json.skins) || []) for (const joint of skin.joints || []) joints.add(joint);

	const names = new Map();
	const add = (wantJoint) => {
		((json && json.nodes) || []).forEach((def, index) => {
			const object = byIndex.get(index);
			if (!object || !def.name || joints.has(index) !== wantJoint || names.has(def.name)) return;
			names.set(def.name, object);
		});
	};
	add(false);
	add(true);
	return names;
}
