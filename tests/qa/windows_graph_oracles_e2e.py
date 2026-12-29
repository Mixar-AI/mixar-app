# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Run the existing native graph oracles in four independent profiles."""
from concurrent.futures import ThreadPoolExecutor
import subprocess
import sys

from qa_child import owned
from windows_qa import HERE, binary, evidence, measure, verdict

CASES = {
    "operators": ("graph_patch_e2e.py", "--operators", "--seed", "73"),
    "walk": ("graph_patch_e2e.py", "--walk", "--seed", "73"),
    "patch": ("graph_patch_e2e.py", "--objects", "600", "--steps", "24"),
    "sparse": ("sparse_eval_e2e.py", "--objects", "400", "--rounds", "2", "--windowed"),
}


def main():
    exe, root = binary(), evidence("graph")

    def replay(folder, env, log):
        script, *flags = CASES[folder.name]
        env["QA_ORACLE_LOGS"] = str(folder)
        command = [sys.executable, "-u", str(HERE / script), "--binary", exe, *flags]
        with log.open("wb") as output:
            with owned(command, env=env, stdout=output, stderr=subprocess.STDOUT) as proc:
                status = proc.wait(timeout=2700 if folder.name == "sparse" else 660)
        marker = "PASS all evaluated snapshots match forced full" if folder.name == "sparse" else "PATCH_DONE"
        with log.open(encoding="utf-8", errors="replace") as stream:
            if status or not any(line.startswith(marker) for line in stream):
                raise RuntimeError(f"exit {status}, expected {marker} and successful validation")

    with ThreadPoolExecutor(max_workers=4) as pool:
        return verdict(list(pool.map(lambda name: measure(root, name, replay), CASES)))


if __name__ == "__main__":
    sys.exit(main())
