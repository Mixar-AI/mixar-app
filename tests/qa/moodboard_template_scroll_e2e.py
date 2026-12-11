#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""No-credit scrollable template strip replay; inspect the saved PNGs too.

Set QA_HARNESS, MIXAR_QA_PORT and QA_SCENARIO_OUT for an isolated QA app.
A local catalog fixture (restored afterwards) publishes enough templates to
overflow the strip. In the drawer and the standalone editor the replay checks
that the row runs to the strip's end with the cut button clipped under a fade,
that the forward arrow sits at the extreme right and the back arrow appears on
the left once scrolled, that arrow clicks and the wheel reach every template,
that a scrolled button still creates its node, that a click after a wheel
scroll under a still pointer adds the template now under it (not the one
hovered before), and that a wide host shows no arrows. Nothing is submitted.
"""

import json
import time

from moodboard_catalog_templates_e2e import capability, fixture
from moodboard_drawer_e2e import OUT, geometry, require, run_scenario, target, toggle
from moodboard_drawer_tools_e2e import resize

ADD = 'MIXIE_OT_moodboard_add_template'
SCROLL = 'MIXIE_OT_moodboard_template_scroll'
STRIP = 'MIXIE_PT_canvas_templates'
PREV = 'MIXIE_PT_canvas_template_prev'
NEXT = 'MIXIE_PT_canvas_template_next'
REGION = {'VIEW_3D': 'TOOL_PROPS', 'MIXIE': 'WINDOW'}
CATALOG = [
    capability('image_gen', 'image_gen'),
    capability('model_gen', 'image_to_3d'),
    capability('video_gen', 'video_gen'),
    capability('video_upscale', 'video_upscale'),
    capability('world_labs', 'world_labs'),
    capability('pbr_generation', 'pbr_generation'),
    capability('retopology', 'retopology'),
    capability('mesh_segmentation', 'mesh_segmentation'),
    capability('uv_unwrapping', 'uv_unwrapping'),
]


def strip(qa, host):
    """Template buttons (left to right) and the arrows currently drawn."""
    widgets = qa.eval(f"""
widgets = [w for w in drv.find(area_type={host!r}, region_type={REGION[host]!r})
           if w.get('block') in ({STRIP!r}, {PREV!r}, {NEXT!r})]
result = [{{k: w.get(k) for k in ('block', 'text', 'tip', 'rect', 'layout_rect', 'op')}}
          for w in widgets]
""")
    templates = sorted((w for w in widgets if w['block'] == STRIP and w['op'] == ADD),
                       key=lambda w: w['layout_rect'][0])
    arrows = {name: next((w for w in widgets if w['block'] == block), None)
              for name, block in (('prev', PREV), ('next', NEXT))}
    return templates, arrows


def expected_labels(qa):
    return qa.eval("""
from mixar.modules.moodboard.core.canvas_template_fit import canvas_template_strip_items
from mixar.modules.moodboard.core.node_templates import available_templates
result = [item[1] for item in canvas_template_strip_items(available_templates())]
""")


def canvas_right(qa, host):
    # Native chrome keeps 12 scaled units of padding at the canvas edge.
    right = target(qa, 'moodboard_canvas', area_type=host)['rect'][2]
    return right - 12 * qa.eval('result=bpy.context.preferences.system.ui_scale')


def check(qa, host, labels):
    templates, arrows = strip(qa, host)
    shown = [w['text'] for w in templates]
    require(shown == [label for label in labels if label in shown],
            f'Template order changed: {shown}')
    for index, widget in enumerate(templates[1:], 1):
        require(widget['layout_rect'][0] > templates[index - 1]['layout_rect'][2],
                'Template buttons overlap')
    right = canvas_right(qa, host)
    if arrows['next']:
        arrow = arrows['next']['rect']
        require(arrow[2] >= right - 3, f'Forward arrow is not at the far right: {arrow}, {right}')
        require(abs((arrow[2] - arrow[0]) - (arrow[3] - arrow[1])) <= 3,
                'Forward arrow lost its square button')
        cut = templates[-1]
        require(cut['rect'][2] < cut['layout_rect'][2],
                f'The row stops short instead of running into the fade: {cut}')
        require(cut['rect'][2] <= arrow[0], 'A template is drawn under the forward arrow')
    if arrows['prev']:
        arrow = arrows['prev']['rect']
        first = templates[0]
        require(first['rect'][0] >= arrow[2], 'A template is drawn under the back arrow')
        require(first['rect'][0] > first['layout_rect'][0],
                f'Scrolled row shows no cut button behind the back arrow: {first}')
    return templates, arrows


def page_through(qa, host, labels, name):
    """Forward-arrow clicks reach every template, then the wheel returns."""
    templates, arrows = check(qa, host, labels)
    require(arrows['next'] and not arrows['prev'],
            f'Overflowing strip must start with only the forward arrow: {arrows}')
    # The dump leaves `tip` empty for operators with get_description, so the
    # arrow is checked by the operator it runs (descriptions: unit tests).
    require(arrows['next']['op'] == SCROLL, arrows['next'])
    qa.cmd('snap', path=str(OUT / f'{name}-start.png'), area=host)
    seen = {w['text'] for w in templates}
    for page in range(len(labels) + 1):
        if not arrows['next']:
            break
        cut = templates[-1]['text']
        x, y = arrow_center(arrows['next'])
        qa.cmd('click_xy', x=x, y=y)
        qa.wait(f"""any(w.get('block') == {PREV!r} for w in drv.find(area_type={host!r}))""",
                timeout=3)
        time.sleep(.4)  # Let the eased page scroll land.
        templates, arrows = check(qa, host, labels)
        require(arrows['prev'], 'The back arrow did not appear after scrolling')
        now = next((w for w in templates if w['text'] == cut), None)
        require(now is not None and now['rect'] == now['layout_rect'],
                f'Paging did not bring the cut template fully into view: {cut}, {templates}')
        seen |= {w['text'] for w in templates}
        if page == 0:
            qa.cmd('snap', path=str(OUT / f'{name}-scrolled.png'), area=host)
    require(not arrows['next'], 'Forward arrow never reached the end')
    require(seen == set(labels), f'Some templates were unreachable: {set(labels) - seen}')
    last = templates[-1]
    require(last['text'] == labels[-1] and last['rect'] == last['layout_rect'],
            f'At the end the last template must be whole: {last}')
    require(arrows['prev']['op'] == SCROLL, arrows['prev'])
    qa.cmd('snap', path=str(OUT / f'{name}-end.png'), area=host)

    # Wheel over the strip scrolls it, never zooms the board behind.
    before = view(qa, host)
    qa.cmd('wheel', widget={'op': ADD, 'text': last['text'], 'area_type': host},
           clicks=40, up=True)
    time.sleep(.3)
    templates, arrows = check(qa, host, labels)
    require(not arrows['prev'] and templates[0]['text'] == labels[0],
            f'Wheel did not scroll back to the start: {arrows}, {templates[:2]}')
    require(view(qa, host) == before, 'Wheel over the strip zoomed the board')
    return {'pages': page + 1, 'templates': len(labels)}


def reveal(qa, host, label):
    """Page the strip forward until `label` is drawn whole; returns its widget."""
    for _page in range(12):
        templates, arrows = strip(qa, host)
        widget = next((w for w in templates if w['text'] == label), None)
        if widget and widget['rect'] == widget['layout_rect']:
            return widget
        require(arrows['next'], f'{label!r} is not on the strip: {[w["text"] for w in templates]}')
        x, y = arrow_center(arrows['next'])
        qa.cmd('click_xy', x=x, y=y)
        time.sleep(.4)  # Let the eased page scroll land.
    require(False, f'{label!r} never came into view')


def arrow_center(widget):
    x0, y0, x1, y1 = widget['rect']
    return round((x0 + x1) / 2), round((y0 + y1) / 2)


def view(qa, host):
    return qa.eval(f"""
area = next(a for a in drv.main_window().screen.areas if a.type == {host!r})
region = next(r for r in area.regions if r.type == {REGION[host]!r})
result = [round(v, 3) for v in (*region.view2d.region_to_view(0, 0),
                                *region.view2d.region_to_view(100, 100))]
""")


def scrolled_click_creates(qa, host, labels):
    """After scrolling, a button still lands on its own template."""
    _templates, arrows = strip(qa, host)
    x, y = arrow_center(arrows['next'])
    qa.cmd('click_xy', x=x, y=y)
    time.sleep(.5)
    templates, _arrows = check(qa, host, labels)
    whole = next(w for w in templates if w['rect'] == w['layout_rect'] and w['text'] != labels[0])
    # Add Mesh makes an asset node; every other template an action node.
    counts = ('s=drv.main_window().scene;'
              'result=[len(s.mixie_moodboard_action_nodes),len(s.mixie_moodboard_asset_nodes)]')
    before = qa.eval(counts)
    x, y = arrow_center(whole)
    qa.cmd('click_xy', x=x, y=y)
    qa.wait('(lambda s: len(s.mixie_moodboard_action_nodes) + len(s.mixie_moodboard_asset_nodes))'
            f'(drv.main_window().scene) == {sum(before) + 1}', timeout=5)
    after = qa.eval(counts)
    if whole['text'] == 'Add Mesh':
        require(after == [before[0], before[1] + 1], f'Add Mesh made no mesh node: {after}')
        return whole['text']
    require(after == [before[0] + 1, before[1]], f'Expected one action node: {after}')
    node = qa.eval('n=drv.main_window().scene.mixie_moodboard_action_nodes[-1];'
                   'result=[n.state, n.job_id]')
    require(node == ['DRAFT', ''], f'Scrolled template click submitted work: {node}')
    return whole['text']


def _sim(qa, kind, x, y, value='PRESS'):
    qa.eval(f"drv.main_window().event_simulate(type={kind!r}, value={value!r}, x={x}, y={y});"
            "result=True")


def wheel_then_click_hits_pointer(qa, host):
    """Hover a template, wheel without moving, click: the node is the one now under the pointer.

    Raw event_simulate at ONE fixed point (a single MOUSEMOVE to hover, then
    wheel notches and press/release there): qa.cmd click/wheel post their own
    MOUSEMOVE first, which would re-hover and hide a stale active button."""
    templates, arrows = strip(qa, host)
    if arrows['prev']:
        qa.cmd('wheel', widget={'op': ADD, 'text': templates[-1]['text'], 'area_type': host},
               clicks=40, up=True)
        time.sleep(.3)
        templates, arrows = strip(qa, host)
    require(not arrows['prev'], f'Strip did not return to the start: {arrows}')
    hovered = templates[0]
    x, y = arrow_center(hovered)
    _sim(qa, 'MOUSEMOVE', x, y, 'NOTHING')
    time.sleep(.5)
    under = None
    for _notch in range(6):
        _sim(qa, 'WHEELDOWNMOUSE', x, y)
        time.sleep(.4)
        templates, _arrows = strip(qa, host)
        under = next((w for w in templates if w['rect'][0] <= x <= w['rect'][2]), None)
        if under and under['text'] != hovered['text']:
            break
    require(under and under['text'] != hovered['text'],
            f'The wheel never put another template under the pointer: {under}')
    keys = qa.eval("""
from mixar.modules.moodboard.core.canvas_template_fit import canvas_template_strip_items
from mixar.modules.moodboard.core.node_templates import available_templates
result = {item[1]: item[0] for item in canvas_template_strip_items(available_templates())}
""")
    require(keys[under['text']] != 'MESH_REFERENCE', 'Pick a generation template here')
    before = qa.eval('result=len(drv.main_window().scene.mixie_moodboard_action_nodes)')
    _sim(qa, 'LEFTMOUSE', x, y, 'PRESS')
    time.sleep(.1)
    _sim(qa, 'LEFTMOUSE', x, y, 'RELEASE')
    qa.wait(f'len(drv.main_window().scene.mixie_moodboard_action_nodes) == {before + 1}',
            timeout=5)
    node = qa.eval('n=drv.main_window().scene.mixie_moodboard_action_nodes[-1];'
                   'result=[n.action_type, n.state, n.job_id]')
    require(node == [keys[under['text']], 'DRAFT', ''],
            f'Click under {under["text"]!r} added {node} (hovered before: {hovered["text"]!r})')
    return {'hovered': hovered['text'], 'clicked': under['text'], 'node': node[0]}


def wide_has_no_arrows(qa, host, labels):
    templates, arrows = check(qa, host, labels)
    require(not arrows['prev'] and not arrows['next'], f'Arrows on a strip that fits: {arrows}')
    require([w['text'] for w in templates] == labels, 'A fitting strip hid templates')
    require(all(w['rect'] == w['layout_rect'] for w in templates), 'A fitting strip cut a button')


def run(qa):
    OUT.mkdir(parents=True, exist_ok=True)
    require(qa.eval("result=__import__('os').environ.get('MIXAR_QA')=='1'"),
            'Use an isolated QA app')
    qa.step('drawer_registered', qa.wait,
            "hasattr(bpy.context.window_manager, 'mixar_moodboard_drawer_amount') and "
            "hasattr(bpy.types.Scene, 'mixie_moodboard_images')", timeout=60)
    qa.eval("""
from mixar.bootstrap import generation_catalog_cache as catalog
bpy.app.driver_namespace['_qa_strip_catalog'] = catalog._catalog
result = True
""")
    old_scale = qa.eval('result=bpy.context.preferences.view.ui_scale')
    results = {}
    try:
        fixture(qa, CATALOG)
        labels = expected_labels(qa)
        require(len(labels) >= 5, f'Fixture published too few templates: {labels}')
        if geometry(qa)['workspace'] != 'Zen Mode':
            qa.click(area_type='TOPBAR', op='MIXAR_OT_set_ui_mode_ai')
        if geometry(qa)['amount'] < .02:
            toggle(qa, 1)
        for scale in (1.0, 1.5):
            qa.eval(f'bpy.context.preferences.view.ui_scale={scale}; result=True')
            time.sleep(.5)
            resize(qa, 420)
            results[f'drawer_{scale}'] = qa.step(
                f'drawer_{scale}_pages', page_through, qa, 'VIEW_3D', labels, f'drawer-{scale}')
        results['drawer_click'] = qa.step(
            'drawer_scrolled_click', scrolled_click_creates, qa, 'VIEW_3D', labels)
        qa.eval('bpy.context.preferences.view.ui_scale=1.0; result=True')
        time.sleep(.5)
        results['drawer_wheel_click'] = qa.step(
            'drawer_wheel_then_click', wheel_then_click_hits_pointer, qa, 'VIEW_3D')
        resize(qa, 1500)
        qa.step('drawer_wide', wide_has_no_arrows, qa, 'VIEW_3D', labels)
        qa.cmd('snap', path=str(OUT / 'drawer-wide.png'), area='VIEW_3D')

        qa.eval("area=next(a for a in drv.main_window().screen.areas if a.type=='VIEW_3D'); "
                "area.type='MIXIE'; result=True")
        time.sleep(.5)
        qa.step('editor_wide', wide_has_no_arrows, qa, 'MIXIE', labels)
        # A large UI scale makes the full-width editor overflow too.
        qa.eval('bpy.context.preferences.view.ui_scale=2.5; result=True')
        time.sleep(.5)
        results['editor'] = qa.step('editor_pages', page_through, qa, 'MIXIE', labels, 'editor')
    finally:
        qa.eval("area=next((a for a in drv.main_window().screen.areas if a.type=='MIXIE'),None)\n"
                "if area:\n    area.type='VIEW_3D'\n"
                f'bpy.context.preferences.view.ui_scale={old_scale}\n'
                "from mixar.bootstrap import generation_catalog_cache as catalog\n"
                "with catalog._lock:\n"
                "    catalog._catalog=bpy.app.driver_namespace.pop('_qa_strip_catalog', None)\n"
                "    catalog._bump_enum_version_locked()\n"
                "catalog._on_catalog_swapped()\nresult=True")
    result = {'backend_submissions': 0, 'results': results, 'both_hosts': True,
              'screenshots': str(OUT)}
    (OUT / 'state-evidence.json').write_text(json.dumps(result, indent=2))
    return result


if __name__ == '__main__':
    run_scenario('moodboard_template_scroll_e2e', run)
