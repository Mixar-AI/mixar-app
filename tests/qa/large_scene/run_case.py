# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Windowed --python entry point. run.py supplies the isolated startup profile and job."""
import json
from pathlib import Path
import sys

# Keep persistent callbacks in an imported module. Blender replaces __main__ on file load.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from bench_driver import start

start(json.loads(Path(sys.argv[sys.argv.index("--") + 1]).read_text(encoding="utf-8")))
