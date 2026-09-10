# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Reject blank capture artifacts; human inspection still verifies scene content."""
from pathlib import Path
import shutil
import time


def has_frame_content(path):
    from PIL import Image
    with Image.open(path) as image:
        if min(image.size)<64:
            return False
        return max(high-low for low,high in image.convert('RGB').getextrema())>=16


def capture(qa,path):
    path=Path(path)
    assert not path.exists(),'Do not overwrite visual evidence'
    for index in range(3):
        attempt=path.with_name(f'{path.stem}-attempt-{index+1}.png')
        assert not attempt.exists()
        qa.snap(str(attempt),area='VIEW_3D')
        if has_frame_content(attempt):
            shutil.copyfile(attempt,path)
            return
        # Only read-only capture/redraw is repeated; scene operations never are.
        time.sleep(0.1)
    raise AssertionError(f'Viewport capture remained blank; attempts retained beside {path}')
