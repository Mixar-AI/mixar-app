#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
"""Verify scene export delivery in an isolated native Mixar QA profile."""
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(os.environ['QA_HARNESS']) / 'scenarios'))
from lib import run_scenario


def run(qa):
    out = Path(os.environ.get('QA_SCENARIO_OUT', '/tmp/mixar-export-dispatch-qa'))
    out.mkdir(parents=True, exist_ok=True)
    qa.press('ESC')  # dismiss a previous run's native error popup
    export = qa.step('real-linked-mesh-export', qa.eval, f'''
import os
assert os.environ.get('MIXAR_QA') == '1'
from mixar.modules.onboarding.core.tour import session as tour_session
if tour_session.is_running():
    tour_session.current().stop('exited')
from mixar.modules.space_mixie_chat.core.agent_export import run_export
from mixar.modules.space_mixie_chat.core.export_destination import set_destination
from mixar.modules.space_mixie_chat.core.export_verify import verify_export
w=drv.main_window()
with bpy.context.temp_override(window=w):
    bpy.ops.object.select_all(action='SELECT')
    bpy.ops.object.delete(use_global=False)
    bpy.ops.mesh.primitive_cube_add()
    a=bpy.context.object
    a.name='QA_Export_A'
    b=a.copy()
    b.data=a.data
    b.name='QA_Export_B'
    b.location.x=3
    bpy.context.scene.collection.objects.link(b)
    set_destination('qa-export', {str(out/'linked.glb')!r})
    output=run_export('qa-export', {{'format':'glb','target_scope':'scene','use_case':'other'}})
    assert output['success'], output
    assert output['delivery_status']=='verified', output
    assert output['verification']['mesh_instances']==2, output
    assert len(bpy.context.scene.objects)==2
result=output
''')
    missing = qa.step('finished-without-a-written-file', qa.eval, f'''
from pathlib import Path
from mixar.modules.space_mixie_chat.core import agent_export
w=drv.main_window()
destination=Path({str(out/'old.glb')!r})
destination.write_bytes(b'earlier file')
old_exporter=agent_export._exporter
try:
    agent_export._exporter=lambda fmt: lambda **kwargs: {{'FINISHED'}}
    with bpy.context.temp_override(window=w):
        result=agent_export.export_to_path(str(destination), {{'format':'glb','target_scope':'scene'}})
    assert result['success'] is False and result['delivery_status']=='write_failed', result
    assert destination.read_bytes()==b'earlier file'
finally:
    agent_export._exporter=old_exporter
''')
    native = qa.step('native-save-required', qa.eval, f'''
from mixar.modules.space_mixie_chat.core import agent_export
from mixar.modules.space_mixie_chat.core.export_destination import has_destination, set_destination
set_destination('qa-native-save', {str(out/'parked.glb')!r})
result=agent_export.run_export('qa-native-save', {{'format':'mixar'}})
assert result['delivery_status']=='native_save_required' and not result['success'], result
assert not has_destination('qa-native-save')
result['picker_path_consumed']=True
''')
    # Real bad geometry: STL write succeeds but an open plane is not watertight.
    bad = qa.step('real-unverified-delivery-warning', qa.eval, f'''
from mixar.modules.space_mixie_chat.core.agent_export import run_export
from mixar.modules.space_mixie_chat.core.export_destination import set_destination
w=drv.main_window()
with bpy.context.temp_override(window=w):
    bpy.ops.mesh.primitive_plane_add(location=(0,-3,0))
    plane=bpy.context.object
    set_destination('qa-open-stl', {str(out/'open.stl')!r})
    output=run_export('qa-open-stl', {{'format':'stl','mesh_names':[plane.name]}})
    assert output['success'],output
    assert output['delivery_status']=='verification_failed',output
    assert 'Review verification.issues' in output['warning'],output
result=output
''')
    qa.snap(str(out/'export-scene.png'))
    return {"verified_export": export["delivery_status"], "write_failure": missing["delivery_status"],
            "native_save": native["delivery_status"], "picker_path_consumed": native["picker_path_consumed"], "verification_failure": bad["delivery_status"]}


if __name__ == "__main__":
    run_scenario("agent_export_file_result_e2e", run)
