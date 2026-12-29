// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

// Just enough of a page for the overlay to build itself under Node: elements
// that hold classes, text and children. No layout and no styles, so a test
// asks which classes are on, and reads the stylesheet for what they do.

class Element {
	constructor(tag) {
		this.tag = tag;
		this.children = [];
		this.parent = null;
		this.hidden = false;
		this.attributes = {};
		this.offsetWidth = 0;
		this.style = { setProperty() {} };
		this._classes = new Set();
		this._text = '';
		this.classList = {
			add: (name) => this._classes.add(name),
			remove: (name) => this._classes.delete(name),
			contains: (name) => this._classes.has(name),
			toggle: (name, on = !this._classes.has(name)) => (on ? this._classes.add(name) : this._classes.delete(name)),
		};
	}
	get className() {
		return [...this._classes].join(' ');
	}
	set className(names) {
		this._classes = new Set(String(names).split(/\s+/).filter(Boolean));
	}
	get textContent() {
		return this._text + this.children.map((child) => child.textContent).join('');
	}
	set textContent(text) {
		this.replaceChildren();
		this._text = String(text);
	}
	set innerHTML(_html) {
		throw new Error('The overlay is never built from HTML');
	}
	get firstChild() {
		return this.children[0] || null;
	}
	append(...nodes) {
		for (const node of nodes) {
			node.remove();
			node.parent = this;
			this.children.push(node);
		}
	}
	remove() {
		if (this.parent) this.parent.children = this.parent.children.filter((child) => child !== this);
		this.parent = null;
	}
	replaceChildren() {
		this._text = '';
		for (const child of [...this.children]) child.remove();
	}
	setAttribute(name, value) {
		this.attributes[name] = String(value);
	}
	addEventListener() {}
	focus() {}
	/** Every element under this one that `match` holds for. */
	all(match) {
		return this.children.flatMap((child) => [...(match(child) ? [child] : []), ...child.all(match)]);
	}
	querySelectorAll(tag) {
		return this.all((node) => node.tag === tag);
	}
	/** The first element with a class. */
	find(name) {
		return this.all((node) => node.classList.contains(name))[0] || null;
	}
}

/** Put a page in place of the browser's. Call `restore` when done. */
export function makePage() {
	const kept = { window: globalThis.window, document: globalThis.document };
	const page = new EventTarget();
	page.hidden = false;
	page.createElement = (tag) => new Element(tag);
	page.createElementNS = (_space, tag) => new Element(tag);
	globalThis.window = new EventTarget();
	globalThis.document = page;
	return {
		restore() {
			for (const [name, value] of Object.entries(kept)) {
				if (value === undefined) delete globalThis[name];
				else globalThis[name] = value;
			}
		},
	};
}
