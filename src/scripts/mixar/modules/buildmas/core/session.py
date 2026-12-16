# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""One showing of the present: its phases, input, drawing and QA state.

Wrapped (IDLE) → three tugs → OPENING (the claim is in flight and the box
rumbles; at least ``MIN_RUMBLE_S``) → BURST (lid flies, confetti, the amount
counts up from the claim's answer) → REVEAL (buttons live). A failed claim
goes to ERROR (Try again / Later). Esc or "Not now" closes at any time.

The modal operator owns the timer; this object owns the POST_PIXEL handler on
the host region's space type and draws only in that region, tagging only it.
While open, the Agent island is minimised (as for the splash) and input in
the host window is consumed so nothing reaches the scene behind.
"""

from __future__ import annotations

import datetime as dt
import json
import threading
import time
from typing import Dict, Optional

import bpy

from mixar.config.logging_config import get_logger

from .. import constants as C
from . import anim, card_draw, confetti, flow, gfx, layout, scene_draw, sprite, texts
from . import offer as offer_mod
from .gfx import Geo

logger = get_logger(__name__)

_PASS_TYPES = {"NONE", "WINDOW_DEACTIVATE"}
_HIT_ORDER = ("close", "build", "start", "retry", "later", "box")


def _capture(stage: str, offer: offer_mod.Offer) -> None:
    if flow.is_preview():
        return
    try:
        from mixar.modules.common.analytics.promo_events import capture_buildmas_present
        capture_buildmas_present(stage, offer.kind)
    except Exception:  # noqa: BLE001 — telemetry never breaks the screen
        pass


class GiftSession:
    def __init__(self, offer: offer_mod.Offer) -> None:
        self.offer = offer
        self.phase = C.PHASE_IDLE
        self.clicks = 0
        self.error_text = ""
        self.hover: Optional[str] = None
        self.running = False
        self.close_reason = ""
        now = time.monotonic()
        self.t_start = now
        self.t_click = -10.0
        self.t_rumble = 0.0
        self.t_burst = 0.0
        self._claim_result = None      # (ok, payload) once the claim answered
        self._claim_token = 0
        self._flakes = anim.make_snow()
        self._field = None            # built off the main thread (numpy warm-up)
        threading.Thread(target=self._build_field, name="buildmas-confetti",
                         daemon=True).start()
        self._sprite = self._make_sprite()
        self.t_sprite: Optional[float] = None   # when the first frame showed
        self._targets: Dict[str, layout.Rect] = {}
        self._stage: Optional[layout.Stage] = None
        self._handle = None
        self._space_cls = None
        self._window = None
        self._area = None
        self._region = None
        self._region_ptr = 0
        self._ui_scale = 1.0
        self._bubble_minimised = False
        self._published = None

    def _build_field(self) -> None:
        try:
            self._field = confetti.make_field()
        except Exception as exc:  # noqa: BLE001 — the burst goes without confetti
            logger.warning("Build-mas: confetti unavailable: %s", exc)

    @staticmethod
    def _make_sprite():
        try:
            gift = sprite.GiftSprite()
            gift.prefetch(range(C.GIFT_INTRO[0], C.GIFT_INTRO[0] + sprite.LOOKAHEAD))
            return gift
        except Exception as exc:  # noqa: BLE001 — the drawn box stands in
            logger.warning("Build-mas: gift frames disabled: %s", exc)
            return None

    # -- lifecycle -----------------------------------------------------------

    def start(self, window, area, region) -> bool:
        space = getattr(area.spaces, "active", None)
        cls = type(space) if space is not None else None
        if cls is None or not hasattr(cls, "draw_handler_add"):
            return False
        try:
            self._handle = cls.draw_handler_add(self.draw, (), 'WINDOW', 'POST_PIXEL')
        except Exception as exc:  # noqa: BLE001
            logger.warning("Build-mas: draw handler failed: %s", exc)
            return False
        self._space_cls = cls
        self._window, self._area, self._region = window, area, region
        self._region_ptr = region.as_pointer()
        try:
            self._ui_scale = float(bpy.context.preferences.system.ui_scale)
        except Exception:  # noqa: BLE001
            self._ui_scale = 1.0
        self.running = True
        flow.set_showing(True)
        flow.mark_shown()
        self._minimise_bubble()
        self._publish(force=True)
        _capture("shown", self.offer)
        self._redraw()
        return True

    def stop(self, reason: str) -> None:
        if not self.running:
            return
        self.running = False
        self.close_reason = reason
        self._claim_token += 1
        if self._handle is not None and self._space_cls is not None:
            try:
                self._space_cls.draw_handler_remove(self._handle, 'WINDOW')
            except Exception:  # noqa: BLE001
                pass
        self._handle = None
        try:
            if self._window is not None:
                self._window.cursor_modal_restore()
        except Exception:  # noqa: BLE001
            pass
        if self._sprite is not None:
            self._sprite.close()
        flow.set_showing(False)
        self._restore_bubble()
        self.phase = C.PHASE_CLOSED
        self._publish(force=True)
        if reason in ("not_now", "escape", "later"):
            _capture("dismissed", self.offer)
        self._redraw()

    def _minimise_bubble(self) -> None:
        try:
            self._bubble_minimised = bpy.ops.mixar.bubble_minimise() == {'FINISHED'}
        except Exception:  # noqa: BLE001 — no island on this build or platform
            self._bubble_minimised = False

    def _restore_bubble(self) -> None:
        if not self._bubble_minimised:
            return
        self._bubble_minimised = False
        try:
            bpy.ops.mixar.bubble_restore()
        except Exception:  # noqa: BLE001
            pass

    def _redraw(self) -> None:
        try:
            if self._region is not None:
                self._region.tag_redraw()
        except Exception:  # noqa: BLE001 — region freed (screen change)
            pass

    # -- state ---------------------------------------------------------------

    def tick(self) -> None:
        if not self.running:
            return
        now = time.monotonic()
        if self.phase == C.PHASE_OPENING and self._claim_result is not None \
                and now - self.t_rumble >= C.MIN_RUMBLE_S:
            ok, payload = self._claim_result
            self._claim_result = None
            if ok:
                self.offer = payload
                self.phase = C.PHASE_BURST
                self.t_burst = now
                _capture("unwrapped", self.offer)
            else:
                self.phase = C.PHASE_ERROR
                self.error_text = payload or ""
                _capture("claim_failed", self.offer)
        elif self.phase == C.PHASE_BURST and now - self.t_burst >= C.BURST_S:
            self.phase = C.PHASE_REVEAL
        self._publish()
        self._redraw()

    def _tug(self) -> None:
        self.clicks += 1
        self.t_click = time.monotonic()
        if self.clicks >= C.CLICKS_TO_OPEN:
            self._open()

    def _open(self) -> None:
        self._set_hover(None)
        self.phase = C.PHASE_OPENING
        self.t_rumble = time.monotonic()
        self.error_text = ""
        self._claim_result = None
        self._claim_token += 1
        token = self._claim_token

        def _done(ok: bool, payload) -> None:
            if token == self._claim_token and self.running:
                self._claim_result = (ok, payload)

        flow.claim(_done)

    def _build_prompt(self) -> None:
        """Put today's prompt in the Agent composer and open Mixie."""
        text = texts.prompt_for_agent(self.offer, dt.date.today())
        try:
            scene = (self._window.scene if self._window is not None else None) \
                or bpy.context.scene
            scene.mixie_chat_input = text
        except Exception as exc:  # noqa: BLE001
            logger.debug("Build-mas: composer fill skipped: %s", exc)
        _capture("build_prompt", self.offer)
        self.stop("build")
        try:
            bpy.ops.mixar.open_mixie()
        except Exception as exc:  # noqa: BLE001
            logger.debug("Build-mas: open_mixie failed: %s", exc)

    def _activate(self, target: Optional[str]) -> None:
        if target == "close" or target == "later":
            self.stop("not_now" if target == "close" else "later")
        elif target == "box" and self.phase == C.PHASE_IDLE:
            self._tug()
        elif target == "retry" and self.phase == C.PHASE_ERROR:
            self._open()
        elif target == "build" and self.phase == C.PHASE_REVEAL:
            self._build_prompt()
        elif target == "start" and self.phase == C.PHASE_REVEAL:
            _capture("start_building", self.offer)
            self.stop("start")

    # -- input ---------------------------------------------------------------

    def _local(self, event):
        try:
            return (event.mouse_x - self._region.x, event.mouse_y - self._region.y)
        except Exception:  # noqa: BLE001
            return (-1.0, -1.0)

    def _hit(self, x: float, y: float) -> Optional[str]:
        for name in _HIT_ORDER:
            if layout.inside(self._targets.get(name), x, y):
                return name
        return None

    def _set_hover(self, target: Optional[str]) -> None:
        if target == self.hover:
            return
        self.hover = target
        try:
            if target:
                self._window.cursor_modal_set('HAND')
            else:
                self._window.cursor_modal_restore()
        except Exception:  # noqa: BLE001
            pass

    def handle_event(self, event) -> str:
        """``'RUNNING_MODAL'`` (consumed) or ``'PASS_THROUGH'``."""
        etype = event.type
        if etype.startswith("TIMER") or etype in _PASS_TYPES:
            return "PASS_THROUGH"
        if etype in ("MOUSEMOVE", "INBETWEEN_MOUSEMOVE"):
            self._set_hover(self._hit(*self._local(event)))
            return "RUNNING_MODAL"
        if event.value != 'PRESS':
            return "RUNNING_MODAL"
        if etype == "ESC":
            self.stop("escape")
        elif etype == "LEFTMOUSE":
            self._activate(self._hit(*self._local(event)))
        elif etype in ("SPACE", "RET", "NUMPAD_ENTER"):
            self._activate({
                C.PHASE_IDLE: "box",
                C.PHASE_ERROR: "retry",
                C.PHASE_REVEAL: "start",
            }.get(self.phase))
        return "RUNNING_MODAL"

    # -- drawing -------------------------------------------------------------

    def draw(self) -> None:
        if not self.running:
            return
        region = bpy.context.region
        if region is None or region.as_pointer() != self._region_ptr:
            return
        try:
            self._draw(float(region.width), float(region.height))
        except Exception as exc:  # noqa: BLE001 — a draw must never raise
            logger.warning("Build-mas: draw failed: %r", exc)

    def _top_inset(self) -> float:
        """Height of the area's top headers drawn over this region (Zen's
        floating toolbar with region overlap), so "Not now" is never under them."""
        try:
            region = self._region
            top = region.y + region.height
            lowest = top
            for other in self._area.regions:
                if other.type in ('HEADER', 'TOOL_HEADER') and other.height > 1 \
                        and region.y < other.y < top:
                    lowest = min(lowest, other.y)
            return float(top - lowest)
        except Exception:  # noqa: BLE001
            return 0.0

    def _box_state(self, now: float) -> scene_draw.BoxState:
        t = now - self.t_start
        hover = 1.0 if self.hover == "box" else 0.0
        if self.phase in (C.PHASE_IDLE, C.PHASE_ERROR):
            pose = anim.idle_pose(t)
            shake = anim.shake_pose(now - self.t_click, self.clicks)
            grow = 1.0 + 0.04 * hover
            pose = anim.Pose(pose.dx + shake.dx, pose.dy + shake.dy, pose.rot + shake.rot,
                             pose.sx * shake.sx * grow, pose.sy * shake.sy * grow)
            return scene_draw.BoxState(pose, (0.0, 0.0, 0.0, 1.0), False, 0.0, 0.0,
                                       1.0, hover)
        if self.phase == C.PHASE_OPENING:
            tr = now - self.t_rumble
            return scene_draw.BoxState(anim.rumble_pose(tr), (0.0, 0.0, 0.0, 1.0), False,
                                       anim.seam_glow(tr), 0.0, 1.0, 0.0)
        tb = now - self.t_burst
        sink, body_alpha = anim.box_sink(tb)
        return scene_draw.BoxState(anim.REST, anim.lid_flight(tb), True, 0.0, sink,
                                   body_alpha, 0.0)

    def _sprite_live(self, now: float) -> bool:
        """The rendered present is in use: decodable, and its first frame
        arrived within a second (otherwise the drawn box stands in)."""
        gift = self._sprite
        if gift is None or gift.failed:
            return False
        return gift.ready() or now - self.t_start < 1.0

    def _present_frame(self, now: float, tb: float):
        """``(frame, pose, alpha, opening)`` of the rendered present now."""
        hover = 1.0 if self.hover == "box" else 0.0
        if self.phase in (C.PHASE_IDLE, C.PHASE_ERROR):
            since = now - self.t_sprite if self.t_sprite is not None else 0.0
            shake = anim.shake_pose(now - self.t_click, self.clicks)
            grow = 1.0 + 0.04 * hover
            pose = shake._replace(sx=shake.sx * grow, sy=shake.sy * grow)
            return anim.wrapped_frame(since), pose, 1.0, False
        if self.phase == C.PHASE_OPENING:
            return C.GIFT_REST, anim.rumble_pose(now - self.t_rumble), 1.0, True
        sink, alpha = anim.box_sink(tb)
        return anim.open_frame(tb), anim.REST._replace(dy=sink), alpha, True

    def _draw_rendered(self, geo: Geo, stage: layout.Stage, now: float, tb: float,
                       fade: float) -> bool:
        """Draw the rendered present; False if the drawn box must stand in."""
        if not self._sprite_live(now):
            return False
        gift = self._sprite
        frame, pose, alpha, opening = self._present_frame(now, tb)
        gift.prefetch(anim.upcoming(frame, sprite.LOOKAHEAD, opening)
                      + ([C.GIFT_OPEN[0] + i for i in range(sprite.LOOKAHEAD)]
                         if self.phase == C.PHASE_IDLE and self.clicks else []))
        bs = stage.box_size
        if gift.ready() or gift.texture(frame) is not None:
            if self.t_sprite is None:
                self.t_sprite = now
            scene_draw.draw_gift_shadow(geo, stage.ox + pose.dx * bs, stage.oy,
                                        bs, alpha * fade * (1.0 - 3.0 * max(0.0, pose.dy)),
                                        0.85 if opening and frame > C.GIFT_REST else 0.62)
        geo.flush()
        corners = anim.sprite_quad(stage.ox, stage.oy, bs, gift.strip.size, pose)
        gift.draw(frame, corners, alpha * fade)
        return True

    def _draw(self, w: float, h: float) -> None:
        now = time.monotonic()
        t = now - self.t_start
        s = self._ui_scale
        fade = anim.clamp01(t / 0.35)
        stage = layout.compute(w, h, s, card_draw.close_width(s), self._top_inset())
        self._stage = stage
        bs = stage.box_size
        burst = self.phase in (C.PHASE_BURST, C.PHASE_REVEAL)
        tb = now - self.t_burst if burst else 0.0
        geo = Geo()
        glow = 1.0 + (0.8 if burst else 0.0)
        if self.phase == C.PHASE_OPENING:
            glow += 0.9 * anim.seam_glow(now - self.t_rumble)   # light leaks out
        scene_draw.draw_backdrop(geo, w, h, stage.ox, stage.oy + bs * 0.5, bs * 2.2,
                                 glow, fade)
        scene_draw.draw_snow(geo, self._flakes, t, w, h, s, fade)
        if burst:
            radius, ray_alpha = anim.burst_rays(tb)
            scene_draw.draw_rays(geo, stage.ox, stage.oy + bs * 0.72, bs * 2.4 * radius,
                                 t, ray_alpha * fade)
        if self.phase == C.PHASE_IDLE and not self._sprite_live(now):
            scene_draw.draw_twinkles(geo, stage.ox, stage.oy, bs, t, fade)
        if not self._draw_rendered(geo, stage, now, tb, fade):
            state = self._box_state(now)
            tag_px = 12.0 * s
            tag_w = (gfx.text_width(texts.tag_label(), tag_px) + 22.0 * s) / bs
            state = state._replace(body_alpha=state.body_alpha * fade)
            scene_draw.draw_box(geo, stage.ox, stage.oy, bs, state, tag_w)
            geo.flush()
            scene_draw.draw_tag_text(stage.ox, stage.oy, bs, state, texts.tag_label(),
                                     tag_px)
        if burst and self._field is not None:
            scene_draw.draw_confetti(self._field, tb, (stage.ox, stage.oy + bs * 0.8), bs,
                                     w, h, s, fade)

        targets: Dict[str, layout.Rect] = {}
        if self.phase in (C.PHASE_IDLE, C.PHASE_OPENING):
            card_draw.draw_wrapped_words(stage, self.offer, self.clicks,
                                         self.phase == C.PHASE_OPENING, fade, t)
        if self.phase == C.PHASE_IDLE:
            targets["box"] = layout.box_rect(stage)
        if self.phase != C.PHASE_REVEAL:
            targets.update(card_draw.draw_close(geo, stage, fade, self.hover == "close"))
        if burst:
            count = anim.count_up(tb)
            targets.update(card_draw.draw_reveal(
                geo, stage, self.offer, anim.card_rise(tb), count, dt.date.today(),
                self.hover, fade))
        elif self.phase == C.PHASE_ERROR:
            targets.update(card_draw.draw_error(geo, stage, self.error_text, self.hover,
                                                fade))
        geo.flush()
        self._targets = targets

    # -- QA state ------------------------------------------------------------

    def _renderer(self) -> str:
        gift = self._sprite
        if gift is not None and gift.ready():
            return "frames"
        return "loading" if self._sprite_live(time.monotonic()) else "drawn"

    def qa_targets(self) -> list:
        try:
            rx, ry = float(self._region.x), float(self._region.y)
        except Exception:  # noqa: BLE001
            return []
        return [{"name": name, "rect": [round(v, 1) for v in layout.to_window(rect, rx, ry)]}
                for name, rect in sorted(self._targets.items())]

    def _publish(self, force: bool = False) -> None:
        targets = self.qa_targets() if self.running else []
        renderer = self._renderer() if self.running else ""
        key = (self.phase, self.clicks, json.dumps(targets), renderer)
        if not force and key == self._published:
            return
        self._published = key
        try:
            wm = bpy.context.window_manager
            wm.mixar_buildmas_phase = self.phase
            wm.mixar_buildmas_clicks = self.clicks
            wm.mixar_buildmas_amount = self.offer.amount_label if self.offer.claimed else ""
            wm.mixar_buildmas_targets = json.dumps(targets)
            wm.mixar_buildmas_renderer = renderer
        except Exception as exc:  # noqa: BLE001
            logger.debug("Build-mas: publish failed: %s", exc)
