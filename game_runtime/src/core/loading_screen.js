// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

const LAYER = 'position:absolute;inset:0;z-index:100;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:18px;'
	+ 'padding:24px;box-sizing:border-box;text-align:center;font-family:var(--mixar-font,system-ui,sans-serif);'
	+ 'color:#e2e2e2;background:var(--mixar-background,#0f0f0f)';

/**
 * The loading screen. The page ships one in its HTML so there is something
 * to see while the engine itself downloads; this takes it over (elements
 * `mixar-loading`, `mixar-loading-bar`, `mixar-loading-text`), or makes one.
 */
export class LoadingScreen {
	constructor(container, title) {
		this.root = document.getElementById('mixar-loading') || makeLayer(container, title);
		this.bar = this.root.querySelector('#mixar-loading-bar');
		this.text = this.root.querySelector('#mixar-loading-text');
		this._shown = 0;
	}

	applyTheme(theme) {
		const { style } = document.documentElement;
		style.setProperty('--mixar-background', theme.background);
		style.setProperty('--mixar-accent', theme.accent);
		style.setProperty('--mixar-font', theme.font);
	}

	show() {
		this._shown = 0;
		this.root.hidden = false;
		this.root.style.display = 'flex';
	}
	hide() {
		this.root.hidden = true;
		this.root.style.display = 'none';
	}

	/** `fraction` 0..1. The bar never goes backwards. */
	progress(fraction, text) {
		this._shown = Math.min(1, Math.max(this._shown, fraction || 0));
		if (this.bar) this.bar.style.width = `${Math.round(this._shown * 100)}%`;
		if (this.text && text) this.text.textContent = text;
	}
}

function makeLayer(container, title) {
	const root = document.createElement('div');
	root.id = 'mixar-loading';
	root.style.cssText = LAYER;
	const heading = document.createElement('div');
	heading.style.cssText = 'font-size:22px;font-weight:600';
	heading.textContent = title || '';
	const track = document.createElement('div');
	track.style.cssText = 'width:min(280px,60vw);height:4px;border-radius:2px;overflow:hidden;background:rgba(255,255,255,.14)';
	const bar = document.createElement('div');
	bar.id = 'mixar-loading-bar';
	bar.style.cssText = 'width:0;height:100%;border-radius:2px;background:var(--mixar-accent,#7f9b78);transition:width .2s';
	track.append(bar);
	const text = document.createElement('div');
	text.id = 'mixar-loading-text';
	text.style.cssText = 'font-size:13px;opacity:.65';
	root.append(heading, track, text);
	container.append(root);
	return root;
}

/** Replace whatever is on screen with a message the player can read, and a way to try again. */
export function showErrorPanel(container, { title, message, detail }) {
	const old = document.getElementById('mixar-error');
	if (old) old.remove();
	const root = document.createElement('div');
	root.id = 'mixar-error';
	root.setAttribute('role', 'alert');
	root.style.cssText = `${LAYER};z-index:200`;
	const heading = document.createElement('div');
	heading.style.cssText = 'font-size:20px;font-weight:600';
	heading.textContent = title;
	const body = document.createElement('div');
	body.style.cssText = 'font-size:14px;line-height:1.5;max-width:520px;opacity:.85';
	body.textContent = message;
	root.append(heading, body);
	if (detail) {
		const extra = document.createElement('pre');
		extra.style.cssText = 'font-size:12px;max-width:min(640px,90vw);max-height:30vh;overflow:auto;white-space:pre-wrap;text-align:left;opacity:.6;margin:0';
		extra.textContent = detail;
		root.append(extra);
	}
	const again = document.createElement('button');
	again.type = 'button';
	again.textContent = 'Reload';
	again.style.cssText = 'font:inherit;font-size:14px;padding:9px 22px;border:0;border-radius:8px;cursor:pointer;color:#fff;background:var(--mixar-accent,#7f9b78)';
	again.addEventListener('click', () => location.reload());
	root.append(again);
	container.append(root);
	return root;
}
