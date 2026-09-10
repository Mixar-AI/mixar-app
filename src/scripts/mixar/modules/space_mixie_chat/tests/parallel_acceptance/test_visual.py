# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
from pathlib import Path
import pytest
from .visual import capture,has_frame_content

Image=pytest.importorskip('PIL.Image')


@pytest.mark.parametrize('color',[(0,0,0),(71,71,71),(255,255,255)])
def test_uniform_frame_cannot_be_visual_proof(tmp_path,color):
    path=tmp_path/'blank.png';Image.new('RGB',(100,100),color).save(path)
    assert not has_frame_content(path)


def content():
    image=Image.new('RGB',(100,100),(71,71,71))
    image.paste((180,120,140),(25,25,75,75))
    return image


def test_nonblank_frame_passes_only_capture_sanity(tmp_path):
    path=tmp_path/'frame.png';content().save(path)
    assert has_frame_content(path)


def test_recapture_keeps_the_blank_attempt(tmp_path):
    class QA:
        calls=0
        def snap(self,path,**kwargs):
            self.calls+=1
            (Image.new('RGB',(100,100),(71,71,71)) if self.calls==1 else content()).save(path)
    qa=QA();capture(qa,tmp_path/'frame.png')
    assert qa.calls==2 and not has_frame_content(tmp_path/'frame-attempt-1.png')
    assert (tmp_path/'frame.png').read_bytes()==(tmp_path/'frame-attempt-2.png').read_bytes()


def test_persistently_blank_viewport_fails_closed(tmp_path):
    class QA:
        def snap(self,path,**kwargs):Image.new('RGB',(100,100),(71,71,71)).save(path)
    with pytest.raises(AssertionError,match='remained blank'):capture(QA(),tmp_path/'frame.png')
    assert len(list(tmp_path.glob('*-attempt-*.png')))==3
    assert not (tmp_path/'frame.png').exists()
