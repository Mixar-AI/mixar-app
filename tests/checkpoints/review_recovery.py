# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

import types,sys,logging,tempfile,errno,os,hashlib,functools
from pathlib import Path
from types import SimpleNamespace as S
from importlib import import_module
from unittest.mock import patch
here=Path.cwd()
src=Path(__file__).resolve().parents[2]/'src/scripts/mixar'
def module(name,path=here,**kw):
    mod=sys.modules[name]=types.ModuleType(name)
    mod.__path__=[str(path)]
    vars(mod).update(kw)
    return mod
module('mixar',src)
module('mixar.config')
module('mixar.config.logging_config',get_logger=logging.getLogger)
module('mixar.modules',src/'modules')
module('mixar.modules.common')
module('mixar.modules.common.utils')
module('mixar.modules.common.utils.digests',sha256_file=lambda path:hashlib.sha256(Path(path).read_bytes()).hexdigest())
module('mixar.modules.space_mixie_chat')
chat='mixar.modules.space_mixie_chat.core'
module(chat,src/'modules/space_mixie_chat/core')
module(chat+'.checkpoint_timeline',undo_stamp=lambda:'4:0x123:test')
store=import_module(chat+'.checkpoint_store')
pkg='mixar.modules.session_recovery'
module(pkg,src/'modules/session_recovery')
q=import_module(pkg+'.snapshots')
j=import_module(pkg+'.journal')
scheduler=import_module(pkg+'.scheduler').SavePointScheduler()
decision=import_module(pkg+'.decision')
scene=S(name='A',session_uid=3, frame_current=1,mixie_session_id='active',mixie_chat_mode='AGENT',mixie_chat_messages=[],mixie_chat_input='draft',mixie_chat_pending_attachments=[],custom_value=1)
rt=module(pkg+'.runtime',_state={'scheduler':scheduler},_on_depsgraph_update=lambda:None,_busy=lambda:False,_job_records=lambda:[],agent_scenes=lambda:[],_tab_scenes=lambda:[scene],_mono=lambda:1,telemetry=S(track=lambda *a,**kw:None,save_point_write_failed=lambda *a:None))
class Native:
    calls=0
    def mixar_snapshot_stamp(self):return '4:0x123:test'
    def mixar_snapshot_start(self,path,turn):
        self.calls+=1
        Path(path).write_text(str(scene.custom_value))
        return self.calls
    def mixar_snapshot_poll(self,*a,**kw):return 1
    def mixar_snapshot_finish(self,*a,**kw):pass
wm=Native()
module('bpy',context=S(window_manager=wm),data=S(scenes=[scene],filepath='',use_autopack=False),app=S(handlers=S(depsgraph_update_post=[rt._on_depsgraph_update],exit_pre=[],persistent=lambda f:f),timers=S(is_registered=lambda f:True,unregister=lambda f:None)))
with tempfile.TemporaryDirectory(dir=here) as directory:
    store.checkpoints_root=lambda:directory
    jr=rt._state['journal']=j.Journal(directory,1234)
    def point():assert q.start(os.path.join(jr.dir,'capture.part'),reasons=['test'])==1
    point()
    q.drain()
    scene.custom_value=2
    record=dict(session_id='active',turn_index=1,request_id='',kind='turn',id='test',_pending=True)
    assert q.start(os.path.join(directory,'test.part'),record=record,publish=functools.partial(store.publish,max_turns=8,max_safety=1))==1
    q.drain()
    print('native calls',wm.calls,'current value',scene.custom_value,'checkpoint value',Path(store._file_path(record)).read_text())
    logging.disable(logging.CRITICAL)
    diskfull=OSError(errno.ENOSPC,'disk full')
    scene.custom_value=3
    with patch.object(j,'stage_manifest',side_effect=diskfull):
        point()
        q.drain()
        q._pool.submit(lambda:None).result()
        print('new journal surviving files', [(p.name,p.read_text()) for p in Path(jr.dir).glob('*.mixar')])
    assert wm.calls == 3 and Path(store._file_path(record)).read_text() == "2" if sys.argv[1]=="edit" else any(p.read_text()=="3" for p in Path(jr.dir).glob("*.mixar"))
    jr.close_clean()
