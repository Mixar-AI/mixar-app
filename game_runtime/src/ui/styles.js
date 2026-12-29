// SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
// SPDX-License-Identifier: MIT

/**
 * The overlay's look. The scene stays the picture: type sits straight on it
 * over a soft shade, with no panels. The one flourish is the lit menu item, a
 * bar of the game's accent colour that runs in from the edge of the screen.
 * Sizes follow the game's own box (cq units), not the window, so an embedded
 * game looks the same as a full-screen one.
 */
export const UI_CSS = `
.mx-ui { position: absolute; inset: 0; z-index: 5; overflow: hidden; pointer-events: none; container-type: size; color: #fff;
	font-family: var(--mx-font, system-ui, sans-serif); font-size: 16px; line-height: 1.3; text-align: left; -webkit-font-smoothing: antialiased;
	user-select: none; -webkit-user-select: none; --mx-edge: clamp(18px, 5cqmin, 56px);
	--mx-shadow: 0 1px 2px rgb(0 0 0 / .6), 0 0 16px rgb(0 0 0 / .4); }
.mx-ui *, .mx-ui *::before { box-sizing: border-box; }
.mx-ui [hidden] { display: none !important; }

.mx-hud { position: absolute; inset: 0; text-shadow: var(--mx-shadow); font-variant-numeric: tabular-nums; transition: opacity .25s; }
.mx-hud.mx-dim { opacity: 0; visibility: hidden; transition: none; }
.mx-tl, .mx-tr, .mx-br { position: absolute; display: grid; gap: 2px; }
.mx-tl { top: calc(var(--mx-edge) * .7); left: var(--mx-edge); }
.mx-tr { top: calc(var(--mx-edge) * .7); right: var(--mx-edge); justify-items: end; text-align: right; }
.mx-br { bottom: calc(var(--mx-edge) * .7); right: var(--mx-edge); justify-items: end; }
.mx-clock { font-size: clamp(26px, 6cqmin, 46px); font-weight: 750; line-height: 1; letter-spacing: -.01em; }
.mx-clock.mx-late { color: #ff6a55; }
.mx-stat { display: flex; align-items: baseline; gap: .45em; font-size: clamp(15px, 2.7cqmin, 20px); }
.mx-stat span { opacity: .82; }
.mx-stat b { font-weight: 750; font-size: 1.35em; line-height: 1.15; }
.mx-pips { display: flex; gap: 4px; align-self: center; }
.mx-pips i { width: 1.05em; height: .62em; background: rgb(0 0 0 / .45); transform: skewX(-14deg); box-shadow: 0 0 0 1px rgb(255 255 255 / .5) inset; }
.mx-pips i.mx-full { background: var(--mx-accent, #7F9B78); box-shadow: none; }
.mx-bar { width: clamp(96px, 20cqmin, 180px); height: .62em; align-self: center; background: rgb(0 0 0 / .45); transform: skewX(-14deg); overflow: hidden; }
.mx-bar i { display: block; height: 100%; background: var(--mx-accent, #7F9B78); transform-origin: left; }
.mx-speed { display: flex; align-items: baseline; gap: .12em; font-size: clamp(54px, 14cqmin, 112px); font-weight: 800; line-height: .82; letter-spacing: -.045em; }
.mx-speed small { font-size: .2em; font-weight: 600; letter-spacing: 0; opacity: .85; min-width: 2.3em; }
.mx-speed em { font-style: normal; font-size: .38em; letter-spacing: 0; margin-right: .35em; opacity: .85; }
.mx-revs { width: clamp(150px, 34cqmin, 270px); height: 7px; margin-top: 12px; background: rgb(0 0 0 / .4); transform: skewX(-24deg); overflow: hidden; }
.mx-revs i { display: block; height: 100%; transform-origin: left; background: linear-gradient(90deg, #fff 82%, #ff4d3d 82%); clip-path: inset(0 calc(100% - var(--mx-rev, 0) * 100%) 0 0); }
.mx-ui.mx-touching .mx-tr { right: 126px; }
.mx-ui.mx-touching .mx-br { right: auto; left: 50%; transform: translateX(-50%); }
.mx-ui.mx-touching .mx-revs { display: none; }
.mx-ui.mx-touching .mx-speed { font-size: clamp(36px, 10cqmin, 60px); }
.mx-ui.mx-touching .mx-hint { left: 50%; transform: translateX(-50%); text-align: center; }
.mx-ui.mx-pads .mx-hint { top: 40%; bottom: auto; }
.mx-ui.mx-touching .mx-hint:has(.mx-keys):not(:has(.mx-tap)), .mx-ui.mx-touching .mx-hint .mx-keys, .mx-ui:not(.mx-touching) .mx-tap { display: none; }
@container (max-aspect-ratio: 1/1) {
	.mx-ui.mx-touching .mx-br, .mx-touching .mx-br { bottom: 178px; }
}

.mx-message { position: absolute; left: 50%; top: 23%; max-width: min(88cqw, 34em); transform: translateX(-50%); padding: .34em 1.1em .4em; text-align: center; text-wrap: balance;
	font-size: clamp(18px, 3.8cqmin, 30px); font-weight: 700; line-height: 1.2; background: rgb(0 0 0 / .6); clip-path: polygon(.5em 0, 100% 0, calc(100% - .5em) 100%, 0 100%);
	opacity: 0; transition: opacity .18s; }
.mx-message.mx-on { opacity: 1; }
.mx-count { position: absolute; left: 50%; top: 42%; transform: translate(-50%, -50%); font-size: clamp(110px, 38cqmin, 330px); font-weight: 850; line-height: .8; letter-spacing: -.05em;
	text-shadow: 0 3px 0 rgb(0 0 0 / .35), 0 0 40px rgb(0 0 0 / .45); }
.mx-count.mx-go { color: var(--mx-accent, #7F9B78); }
.mx-count.mx-tick { animation: mx-tick .9s cubic-bezier(.2, .9, .3, 1); }
@keyframes mx-tick { from { transform: translate(-50%, -50%) scale(1.5); opacity: 0; } 18% { transform: translate(-50%, -50%) scale(1); opacity: 1; } to { transform: translate(-50%, -50%) scale(.94); opacity: 1; } }
.mx-hint { position: absolute; left: 50%; bottom: calc(var(--mx-edge) * .8); transform: translateX(-50%); width: max-content; max-width: 88cqw; font-weight: 600; text-shadow: 0 0 3px rgb(0 0 0 / .8), 0 1px 8px rgb(0 0 0 / .7);
	font-size: clamp(14px, 2.4cqmin, 18px); transition: opacity .5s; }
.mx-hint.mx-gone { opacity: 0; }
.mx-ui:has(.mx-speed:not([hidden])) .mx-hint { left: var(--mx-edge); transform: none; max-width: 52cqw; }
.mx-keys { display: flex; flex-wrap: wrap; gap: .45em 1.3em; margin: 0; padding: 0; list-style: none; }
.mx-keys li { display: flex; align-items: center; gap: .32em; }
.mx-keys kbd { min-width: 1.75em; padding: .1em .45em .16em; border-radius: 4px; text-align: center; font: inherit; font-weight: 700; line-height: 1.3; color: #111; background: #fff; text-shadow: none; }
.mx-keys span { margin-left: .25em; }
.mx-hurt { position: absolute; inset: 0; opacity: 0; background: radial-gradient(closest-side, transparent 55%, rgb(214 28 12 / .75) 135%); }
.mx-hurt.mx-on { animation: mx-hurt .5s ease-out; }
@keyframes mx-hurt { from { opacity: 1; } to { opacity: 0; } }
.mx-way { position: absolute; display: grid; justify-items: center; gap: 5px; transform: translate(-50%, -50%); font-weight: 700; font-size: 14px; }
.mx-way-mark { width: 15px; height: 15px; rotate: 45deg; background: var(--mx-accent, #7F9B78); box-shadow: 0 0 0 2px #fff, 0 0 10px rgb(0 0 0 / .5); }
.mx-off .mx-way-mark { width: 24px; height: 22px; rotate: none; box-shadow: none; background: #fff; clip-path: polygon(50% 0, 100% 100%, 50% 76%, 0 100%); }

.mx-screen { position: absolute; inset: 0; display: flex; flex-direction: column; justify-content: flex-end; padding: var(--mx-edge) 0 calc(var(--mx-edge) * 1.1); pointer-events: auto; cursor: default;
	overflow-y: auto; background: linear-gradient(78deg, rgb(0 0 0 / .74), rgb(0 0 0 / .4) 42%, rgb(0 0 0 / .06) 78%); }
.mx-screen.mx-stop { background: linear-gradient(78deg, rgb(0 0 0 / .82), rgb(0 0 0 / .5)); }
.mx-screen > * { flex: none; }
.mx-screen h1 { max-width: min(15ch, 92cqw); margin: auto 0 0; padding: 0 var(--mx-edge); font-size: clamp(38px, 13cqmin, 128px); font-weight: 850; line-height: .94; letter-spacing: -.035em; text-wrap: balance;
	overflow-wrap: anywhere; text-shadow: 0 2px 18px rgb(0 0 0 / .4); }
.mx-screen h1.mx-long { font-size: clamp(30px, 8.5cqmin, 84px); max-width: min(22ch, 92cqw); }
.mx-screen p { max-width: 46ch; margin: .9em 0 0; padding: 0 var(--mx-edge); font-size: clamp(16px, 2.7cqmin, 21px); line-height: 1.45; white-space: pre-line; display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 5; overflow: hidden; }
.mx-rows { display: grid; grid-template-columns: max-content max-content; gap: .1em 1.4em; margin: 1.1em 0 0; padding: 0 var(--mx-edge); font-size: clamp(18px, 3.4cqmin, 28px); font-variant-numeric: tabular-nums; }
.mx-rows dt { opacity: .8; }
.mx-rows dd { margin: 0; font-weight: 750; }
.mx-menu { display: grid; justify-items: start; margin-top: clamp(18px, 4.5cqmin, 44px); }
.mx-item { position: relative; display: flex; align-items: center; gap: .8em; min-height: 48px; margin: 0; padding: .22em 1.15em .28em var(--mx-edge); border: 0; background: none; color: #fff; font: inherit;
	font-size: clamp(22px, 4.6cqmin, 38px); font-weight: 700; line-height: 1.15; letter-spacing: -.01em; text-align: left; cursor: pointer; isolation: isolate; outline: none; }
.mx-item::before { content: ''; position: absolute; inset: 0; z-index: -1; background: var(--mx-accent, #7F9B78); clip-path: polygon(0 0, 100% 0, calc(100% - .55em) 100%, 0 100%); transform: scaleX(0); transform-origin: left; transition: transform .14s ease-out; }
.mx-item.mx-lit { color: var(--mx-on-accent, #000); }
.mx-item.mx-lit::before { transform: none; }
.mx-level { display: flex; gap: 3px; padding: .3em 0; touch-action: none; }
.mx-level i { width: .34em; height: .8em; background: currentColor; opacity: .28; transform: skewX(-14deg); }
.mx-level i.mx-full { opacity: 1; }
.mx-screen .mx-keys { padding: 0 var(--mx-edge); margin-top: clamp(16px, 4cqmin, 36px); font-size: clamp(14px, 2.2cqmin, 17px); }
@container (max-height: 430px) {
	.mx-screen h1 { font-size: clamp(28px, 11cqh, 48px); }
	.mx-screen p { display: none; }
	.mx-item { min-height: 40px; font-size: 21px; }
}
/* The lit item is always the focused one: the bar is its focus mark. Where colours are the system's own, a line stands in for it. */
@media (forced-colors: active) {
	.mx-item.mx-lit { outline: 2px solid; }
}
@media (prefers-reduced-motion: reduce) {
	.mx-item::before { transition: none; }
	.mx-count.mx-tick, .mx-hurt.mx-on { animation-duration: .01s; }
}
`;
