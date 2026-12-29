// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

/**
 * Make an element. Text always goes in as text: titles, labels and messages
 * come from a manifest and are never read as HTML.
 */
export function el(tag, className = '', text = null) {
	const node = document.createElement(tag);
	if (className) node.className = className;
	if (text !== null && text !== undefined) node.textContent = String(text);
	return node;
}

/** A one-path icon on a 24 x 24 grid, drawn in the current text colour. */
export function icon(path, className = 'mx-icon') {
	const space = 'http://www.w3.org/2000/svg';
	const svg = document.createElementNS(space, 'svg');
	svg.setAttribute('viewBox', '0 0 24 24');
	svg.setAttribute('class', className);
	svg.setAttribute('aria-hidden', 'true');
	const shape = document.createElementNS(space, 'path');
	shape.setAttribute('d', path);
	shape.setAttribute('fill-rule', 'evenodd');
	svg.append(shape);
	return svg;
}

/** A stylesheet that lives and dies with its overlay. `css` is always the engine's own text. */
export function styleSheet(css) {
	const node = document.createElement('style');
	node.textContent = css;
	return node;
}

/** Put a game's theme on an overlay as custom properties: a bad value is ignored, never parsed as CSS rules. */
export function applyTheme(node, theme = {}) {
	if (theme.accent) node.style.setProperty('--mx-accent', String(theme.accent));
	if (theme.font) node.style.setProperty('--mx-font', String(theme.font));
	node.style.setProperty('--mx-on-accent', inkOn(theme.accent));
}

/** Black or white, whichever reads better on `#rrggbb` (anything else counts as mid-grey). */
export function inkOn(colour) {
	let hex = /^#([0-9a-f]{3}|[0-9a-f]{6})$/i.exec(String(colour || '').trim())?.[1];
	if (!hex) return '#000';
	if (hex.length === 3) hex = [...hex].map((c) => c + c).join('');
	const [r, g, b] = [0, 2, 4].map((at) => {
		const c = parseInt(hex.slice(at, at + 2), 16) / 255;
		return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
	});
	// Where contrast with black and with white is equal.
	return 0.2126 * r + 0.7152 * g + 0.0722 * b > 0.179 ? '#000' : '#fff';
}
