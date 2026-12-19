# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later

"""Run against a fresh, isolated Mixar GUI with QA_HARNESS and QA_SCENARIO_OUT set."""

import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(os.environ["QA_HARNESS"]) / "scenarios"))
from lib import run_scenario

OUT = Path(os.environ["QA_SCENARIO_OUT"])


SCENE = "drv.main_window().scene"
SHOT = SCENE + ".mixar_director.shots[0]"
SETTINGS = """
s=drv.main_window().scene
r=s.render
result=[r.engine, r.filepath, r.resolution_percentage, r.image_settings.media_type,
        r.image_settings.file_format, s.frame_start, s.frame_end, s.frame_current,
        s.camera.name, s.view_settings.view_transform,
        s.compositing_node_group.name if s.compositing_node_group else None]
"""


def run(qa):
    OUT.mkdir(parents=True, exist_ok=True)
    qa.click(op="MIXAR_OT_director_enter")
    qa.wait(SCENE + ".mixar_director.is_directing")
    qa.eval(f"""
s={SCENE}
s.render.resolution_x=320
s.render.resolution_y=240
s.render.resolution_percentage=50
s.render.engine='CYCLES'
s.cycles.device='CPU'
s.cycles.samples=1
s.frame_set(1)
bpy.context.preferences.view.render_display_type='NONE'
result=True
""")
    qa.click(surface="director_capture")
    qa.wait("len(" + SHOT + ".beats)==1")
    qa.eval(f"s={SCENE}; s.frame_set(3); s.camera.location.x+=0.5; result=True")
    qa.click(surface="director_capture")
    qa.wait("len(" + SHOT + ".beats)==2")
    before = qa.eval(SETTINGS)
    status = qa.eval(f"""
from unittest.mock import patch
from mixar.modules.director.core import render_outputs, render_passes
s={SCENE}
sh={SHOT}
sh.render_output_types={{'BEAUTY'}}
with patch.object(render_passes, '_configure_beauty', side_effect=RuntimeError('QA pass setup failure')):
    try:
        render_outputs.start_shot_render(bpy.context, sh)
    except RuntimeError as exc:
        assert 'QA pass setup failure' in str(exc), str(exc)
    else:
        raise AssertionError('Failure injection did not reach pass setup')
result=[render_outputs.render_job_active(), sh.render_is_running]
""")
    assert status == [False, False], status
    restored = qa.eval(SETTINGS)
    assert restored == before, (before, restored)
    qa.eval(f"""
s={SCENE}
sh={SHOT}
sh.render_output_types={{'BEAUTY','CLAY','DEPTH'}}
sh.render_resolution_percentage=50
result=True
""")
    qa.click(surface="director_export")
    qa.wait("len(drv.find(op='MIXAR_OT_director_export_to_moodboard')) > 0")
    qa.snap(str(OUT / "export-options.png"))
    qa.click(op="MIXAR_OT_director_export_to_moodboard")
    qa.eval(f"s={SCENE}; s.name='QA Renamed Scene'; result=True")
    qa.wait("not " + SHOT + ".render_is_running", timeout=90)
    final = qa.eval(f"""
import os
s={SCENE}
sh={SHOT}
board=[i.image for i in s.mixie_moodboard_images]
result={{'movies':[(o.kind, o.image in board, o.image.frame_duration, os.path.getsize(bpy.path.abspath(o.image.filepath))) for o in sh.render_outputs],
        'stills':sum(b.image in board for b in sh.beats), 'status':sh.render_status}}
""")
    assert [m[0] for m in final["movies"]] == ["BEAUTY", "CLAY", "DEPTH"], final
    assert all(on_board and frames == 3 and size > 0 for _, on_board, frames, size in final["movies"]), final
    assert final["stills"] == 2 and qa.eval(SETTINGS) == before, final
    qa.snap(str(OUT / "export-complete.png"))
    return final


if __name__ == "__main__":
    run_scenario("cinema_guide_export", run)
