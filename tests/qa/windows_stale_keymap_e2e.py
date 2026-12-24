# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Run the stale key-map checks in a private background app of the tested build."""
import subprocess
import sys

from qa_child import owned
from windows_qa import HERE, binary, evidence, measure, verdict


def main():
    exe, root = binary(), evidence("keymap")

    def replay(_folder, env, log):
        command = [exe, "--background", "--factory-startup", "--offline-mode",
                   "--python-exit-code", "1", "-P", str(HERE / "stale_keymap_e2e.py")]
        with log.open("wb") as output:
            with owned(command, env=env, stdout=output, stderr=subprocess.STDOUT) as proc:
                status = proc.wait(timeout=300)
        # A crash of the unprotected build ends the process before the summary line.
        if status:
            raise RuntimeError(f"Private app exited {status}")
        if "stale_keymap_e2e: PASS" not in log.read_text(encoding="utf-8", errors="replace"):
            raise RuntimeError("No summary line")

    return verdict([measure(root, "stale_keymap", replay)])


if __name__ == "__main__":
    sys.exit(main())
