#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
"""No-credit Generate Image node Purpose replay in an isolated QA app.

QA_HARNESS points at mixar-qa-harness. A local catalog fixture (restored
afterwards) publishes two image models: one plain, one with image tasks.
Through real clicks on a card in the Zen Moodboard drawer, the replay
checks that the Purpose dropdown appears only for the task model, on the
model row between Model and the settings button; that picking purposes changes the prompt field
and adds the Mask input for Edit Masked Area; that a missing input is refused
before anything is queued; and that a run sends the purpose's task with the
connected image, captured by a stand-in for the queue so nothing is
submitted. Inspect the saved screenshots too.
"""

import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(os.environ['QA_HARNESS']) / 'scenarios'))
from lib import run_scenario  # noqa: E402

from moodboard_drawer_e2e import geometry, png, require, toggle  # noqa: E402
from moodboard_drawer_tools_e2e import resize  # noqa: E402

OUT = Path(os.environ.get('QA_SCENARIO_OUT', '/tmp/moodboard-image-purpose'))
ADD = 'MIXIE_OT_moodboard_add_template'
NODE = "drv.main_window().scene.mixie_moodboard_action_nodes[-1]"
HOST = 'VIEW_3D'  # the Zen drawer; the standalone editor shares the card code
TASKS = ["inpaint", "segment", "remove_background", "layers", "upscale", "svg",
         "depth", "normals", "instance_segmentation"]
CATALOG = [{
    'key': 'image_gen', 'label': 'image_gen', 'services': [{
        'key': 'image_gen', 'surface': 'moodboard',
        'models': [
            {'slug': 'qa-plain', 'label': 'QA Plain', 'is_default': True,
             'max_reference_images': 4, 'parameters': {}},
            {'slug': 'qa-tasks', 'label': 'QA Tasks', 'max_reference_images': 14,
             'image_tasks': TASKS,
             'parameters': {'resolution': {'type': 'string', 'default': '1K',
                                           'enum': ['1K', '2K', '4K', '8K']}}},
        ],
    }],
}]


def set_catalog(qa, capabilities):
    qa.eval(f'''
from mixar.bootstrap import generation_catalog_cache as catalog
with catalog._lock:
    catalog._catalog={{'capabilities':{capabilities!r}}}
    catalog._bump_enum_version_locked()
catalog._on_catalog_swapped()
result=True
''')


def node_state(qa):
    return qa.eval(f'''
n={NODE}
result={{'purpose': n.purpose_id, 'show_purpose': n.show_purpose,
         'show_prompt': n.show_prompt, 'hint': n.prompt_placeholder,
         'sockets': [s.socket_id for s in n.input_sockets],
         'model': n.model_slug, 'state': n.state, 'error': n.error}}
''')


def card_widgets(qa, prop):
    return qa.find(prop=prop, area_type=HOST)['widgets']


def choose(qa, prop, text):
    """Open the card's dropdown and pick *text*, like a person."""
    qa.click(prop=prop, area_type=HOST)
    qa.wait(f"len(drv.find(popup=True, text={text!r})) > 0", timeout=5)
    qa.click(text=text, popup=True)


def run(qa):
    OUT.mkdir(parents=True, exist_ok=True)
    require(qa.eval("result=__import__('os').environ.get('MIXAR_QA')=='1'"),
            'Use an isolated QA app')
    qa.wait("hasattr(bpy.types.Scene, 'mixie_moodboard_images')", timeout=60)
    qa.eval('''
from mixar.bootstrap import generation_catalog_cache as catalog
import mixar.modules.common.job_queue as jq
ns=bpy.app.driver_namespace
ns['_qa_purpose_catalog']=catalog._catalog
ns['_qa_purpose_enqueue']=jq.enqueue_generation
ns['_qa_purpose_payloads']=[]
class _Job:
    id='qa-purpose-job'
def _capture(**kw):
    ns['_qa_purpose_payloads'].append({'model': kw['model'], 'payload': kw['payload']})
    return _Job()
jq.enqueue_generation=_capture
result=True
''')
    evidence = {}
    try:
        if geometry(qa)['amount'] < .02:
            toggle(qa, 1)
        resize(qa, 1100)
        set_catalog(qa, CATALOG)
        # The editor draws its strip a tick after the area switch and swap.
        qa.wait(f"len(drv.find(op={ADD!r}, text='Generate Image', area_type=HOST)) > 0",
                timeout=10)
        qa.click(op=ADD, text='Generate Image', area_type=HOST)
        qa.wait(f"{NODE}.action_type=='IMAGE_GEN'", timeout=5)
        state = node_state(qa)
        require(state['model'] == 'qa-plain' and not state['show_purpose'],
                f'A model without tasks must not show Purpose: {state}')
        require(not card_widgets(qa, 'purpose'), 'Purpose drawn for a plain model')

        choose(qa, 'model', 'QA Tasks')
        qa.wait(f"{NODE}.show_purpose", timeout=5)
        model_row = card_widgets(qa, 'model')[0]['rect']
        purpose_row = card_widgets(qa, 'purpose')[0]['rect']
        settings = qa.find(op='MIXIE_OT_moodboard_node_settings', area_type=HOST)['widgets'][0]['rect']
        # One row: [Model] [Purpose] [Settings], left to right, same height.
        require(abs(model_row[1] - purpose_row[1]) <= 2 and abs(purpose_row[1] - settings[1]) <= 2,
                f'Purpose must share the model row: {model_row}, {purpose_row}, {settings}')
        require(model_row[2] <= purpose_row[0] and purpose_row[2] <= settings[0],
                f'Expected Model, Purpose, Settings left to right: {model_row}, {purpose_row}, {settings}')
        qa.snap(str(OUT / '01-purpose-generate.png'))
        evidence['generate'] = node_state(qa)

        choose(qa, 'purpose', 'Split into Layers')
        qa.wait(f"{NODE}.purpose_id=='layers'", timeout=5)
        state = node_state(qa)
        require(state['show_prompt'] and state['hint'] == 'Optional: which elements to separate',
                state)
        qa.snap(str(OUT / '02-purpose-layers.png'))
        evidence['layers'] = state

        choose(qa, 'purpose', 'Upscale')
        qa.wait(f"{NODE}.purpose_id=='upscale'", timeout=5)
        require(not node_state(qa)['show_prompt'], 'Upscale must hide the prompt')
        require(not card_widgets(qa, 'prompt'), 'Prompt still drawn for Upscale')
        qa.snap(str(OUT / '03-purpose-upscale.png'))

        choose(qa, 'purpose', 'Edit Masked Area')
        qa.wait(f"{NODE}.purpose_id=='inpaint'", timeout=5)
        require('edit_mask' in node_state(qa)['sockets'], 'Edit Masked Area lacks its Mask input')
        qa.snap(str(OUT / '04-purpose-mask-input.png'))

        # Refused before queuing: nothing connected.
        choose(qa, 'purpose', 'Split into Layers')
        qa.wait(f"{NODE}.purpose_id=='layers'", timeout=5)
        require('edit_mask' not in node_state(qa)['sockets'], 'Mask input outlived its purpose')
        qa.click(op='MIXIE_OT_moodboard_run_action_node', area_type=HOST)
        qa.wait(f"'Connect an image' in {NODE}.error or "
                f"bool(bpy.app.driver_namespace['_qa_purpose_payloads'])", timeout=5)
        require(not qa.eval("result=len(bpy.app.driver_namespace['_qa_purpose_payloads'])"),
                'A layer split without an image reached the queue')

        # Connect a still and run: the task and its single source go out.
        source = png(OUT / 'source.png', (200, 80, 60))
        qa.eval(f'''
from mixar.modules.common.utils.image_utils import add_image_to_moodboard
from mixar.modules.moodboard.core.node_graph import add_link, ensure_media_node_ids
scene=drv.main_window().scene
img=bpy.data.images.load({str(source)!r}, check_existing=False)
item=add_image_to_moodboard(img, position_x=-900.0, position_y=0.0, scene=scene)
ensure_media_node_ids(scene)
add_link(scene, item.node_id, {NODE}.node_id)
result=True
''')
        qa.click(op='MIXIE_OT_moodboard_run_action_node', area_type=HOST)
        qa.wait("len(bpy.app.driver_namespace['_qa_purpose_payloads'])==1", timeout=8)
        sent = qa.eval("p=bpy.app.driver_namespace['_qa_purpose_payloads'][0];"
                       "result={'model':p['model'],'task':p['payload']['params'].get('task'),"
                       "'refs':len(p['payload'].get('reference_images_b64',[])),"
                       "'roles':p['payload'].get('reference_image_roles'),"
                       "'prompt':p['payload']['prompt']}")
        require(sent == {'model': 'qa-tasks', 'task': 'layers', 'refs': 1,
                         'roles': ['source_image'], 'prompt': ''}, sent)
        evidence['layers_run'] = sent
        qa.snap(str(OUT / '05-layers-queued.png'))
    finally:
        qa.eval('''
from mixar.bootstrap import generation_catalog_cache as catalog
import mixar.modules.common.job_queue as jq
ns=bpy.app.driver_namespace
jq.enqueue_generation=ns.pop('_qa_purpose_enqueue', jq.enqueue_generation)
with catalog._lock:
    catalog._catalog=ns.pop('_qa_purpose_catalog', None)
    catalog._bump_enum_version_locked()
catalog._on_catalog_swapped()
result=True
''')
    result = {'backend_submissions': 0, 'evidence': evidence, 'screenshots': str(OUT)}
    (OUT / 'state-evidence.json').write_text(json.dumps(result, indent=2))
    return result


if __name__ == '__main__':
    run_scenario('moodboard_image_purpose_e2e', run)
