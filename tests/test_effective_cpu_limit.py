# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Parse synthetic Linux controller hierarchies on every native test host."""
from pathlib import Path
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def parser(tmp_path_factory):
    compiler = shutil.which("c++")
    if not compiler:
        pytest.skip("requires C++17")
    directory = tmp_path_factory.mktemp("quota")
    exe = directory / "limit"
    source = directory / "probe.cc"
    source.write_text(r'''
#include "mixar_cpu_limit.hh"
#include <cassert>
int main(int argc, char **argv)
{
  assert(argc == 5);
  for (bool reference : {false, true}) {
    assert(mixar_cpu::effective(std::stoi(argv[2]), std::stoi(argv[3]), argv[1], reference)
           == std::stoi(argv[4]));
  }
}
''')
    subprocess.run([compiler, "-std=c++17", "-Wall", "-Werror", "-I", ROOT / "src/intern",
                    source, "-o", exe], check=True)
    return exe


def write(root, path, text):
    file = root / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(text + "\n")


@pytest.mark.parametrize("value,affinity,expected", [
    ("1600000 100000", 120, 16), ("100001 100000", 0, 2), ("1 100000", 120, 1),
    ("max 100000", 7, 7), ("1600000 100000", 3, 3), ("9223372036854775807 1", 140, 120),
    ("0 100", 0, 120), ("123 0", 100, 100), ("-1 100000", 120, 120),
    ("broken", 0, 120), ("120xyz 2", 0, 120), ("100 200 unexpected", 0, 120),
])
def test_v2(parser, tmp_path, value, affinity, expected):
    write(tmp_path, "sys/fs/cgroup/cpu.max", value)
    subprocess.run([parser, tmp_path, "120", str(affinity), str(expected)], check=True)


def test_nested_mounts(parser, tmp_path):
    write(tmp_path, "proc/self/cgroup", "0::/pod/team/job\n5:cpuacct,cpu:/group/worker")
    write(tmp_path, "proc/self/mountinfo",
          "12 2 0:2 /pod /unified rw - cgroup2 cgroup rw\n"
          "13 2 0:3 / /legacy rw - cgroup cgroup rw,cpu,cpuacct")
    write(tmp_path, "unified/team/job/cpu.max", "max 100")
    write(tmp_path, "unified/team/cpu.max", "450 100")
    write(tmp_path, "legacy/group/worker/cpu.cfs_quota_us", "210")
    write(tmp_path, "legacy/group/worker/cpu.cfs_period_us", "100")
    subprocess.run([parser, tmp_path, "120", "0", "3"], check=True)
    write(tmp_path, "legacy/group/worker/cpu.cfs_quota_us", "-1")
    subprocess.run([parser, tmp_path, "120", "0", "5"], check=True)
    subprocess.run([parser, tmp_path, "0", "0", "1"], check=True)
