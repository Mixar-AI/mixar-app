# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "src" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from mixar.modules.testing.mock_bpy import install_bpy_mock

install_bpy_mock()

for _name in ("blf", "gpu", "gpu.state", "gpu.shader", "gpu_extras", "gpu_extras.batch"):
    sys.modules.setdefault(_name, MagicMock(name=_name))

sys.modules.setdefault(
    "mixar.modules.common.utils.mixie_space_utils",
    MagicMock(name="mixie_space_utils"),
)

from mixar.modules.common.updates import constants
from mixar.modules.common.updates.core import installer, result_report, win_installer

PER_USER_DIR = r"C:\Users\ana\AppData\Local\Programs\Mixar"
STAGING_DIR = r"C:\Users\ana\AppData\Local\Mixar\Updates"


def _script(**overrides):
    kwargs = dict(
        installer_path=STAGING_DIR + r"\Mixar-4.5.5.msi",
        staging_dir=STAGING_DIR,
        version="4.5.5",
        pid=4242,
        relaunch_candidates=[PER_USER_DIR + r"\mixar-launcher.exe"],
        require_signature=True,
        signer_thumbprint="ab" * 20,
        install_dir=PER_USER_DIR,
        from_version="4.5.2",
        attempt_id="0123abcd",
        elevate=False,
        elevate_fallback=True,
    )
    kwargs.update(overrides)
    return win_installer.build_script(**kwargs)


def test_helper_constants_bound_msi_1310_retries():
    assert 1 <= constants.HELPER_MSI_1310_MAX_RETRIES <= 2
    assert 1 <= constants.HELPER_MSI_1310_RETRY_DELAY_S <= 15


def test_script_sets_msi_1310_retry_settings():
    script = _script()
    assert f'set "MSI1310RETRIES={constants.HELPER_MSI_1310_MAX_RETRIES}"' in script
    assert f'set "MSI1310DELAY={constants.HELPER_MSI_1310_RETRY_DELAY_S}"' in script
    assert script.isascii()


def test_ps_install_retries_unelevated_msi_1310_and_rotates_log():
    ps = win_installer._PS_INSTALL
    assert "-SimpleMatch 'Error 1310.'" in ps
    assert "$rc -eq 1603 -and -not $up" in ps
    assert "$try -lt $max" in ps
    assert "Start-Sleep -Seconds" in ps
    assert "$env:MSIPREVLOG" in ps
    assert "Move-Item -LiteralPath $env:MSILOG -Destination $env:MSIPREVLOG" in ps
    assert "msi_retries=" in ps
    assert "MSI error 1310" in ps
    assert "Inst $false" in ps
    assert ps.count("Inst $true") == 1


def test_1625_fallback_marks_run_elevated_before_1310_retry():
    ps = win_installer._PS_INSTALL
    fallback = ps[ps.index("if($rc -eq 1625"):ps.index("while($rc -eq 1603")]
    assert "$up=$true" in fallback


def test_msi_1310_retry_happens_while_installer_is_held():
    script = _script(require_signature=True)
    hold = script.index("[IO.File]::Open($env:MSI,'Open','Read','Read')")
    verify = script.index("Get-AuthenticodeSignature -LiteralPath $env:MSI")
    retry = script.index("while($rc -eq 1603 -and -not $up")
    assert hold < retry
    assert verify < retry


def test_retried_result_classifies_and_respects_telemetry_allowlist(tmp_path, monkeypatch):
    import mixar.modules.common.updates.core.install_flow as install_flow
    import mixar.modules.common.updates.core.update_checker as update_checker
    from mixar.modules.common.analytics import update_events

    (tmp_path / "update-result.txt").write_text(
        "version=4.5.5\nstage=install\nexit=0\nfrom_version=4.5.2\n"
        "attempt_id=a1\nhelper_version=8\ntrigger=click\nwait_s=4\n"
        "elevation=none\nmsi_retries=1\n"
        f"installed_version=4.5.5\ninstall_location={PER_USER_DIR}\n"
        "relaunch_kind=registry\n",
        encoding="utf-8",
    )
    record = installer.consume_result(str(tmp_path))
    assert record["msi_retries"] == "1"
    verdict = installer.classify_result(record, "4.5.5", PER_USER_DIR + r"\mixar.exe")
    assert verdict["outcome"] == "success"

    monkeypatch.setattr(install_flow, "read_previous_result", lambda: record)
    monkeypatch.setattr(update_checker, "get_runtime_version", lambda: "4.5.5")
    monkeypatch.setattr(result_report, "_running_binary", lambda: PER_USER_DIR + r"\mixar.exe")
    monkeypatch.setattr(result_report, "_install_kind", lambda: "msi")
    with patch.object(update_events, "capture") as captured:
        result_report.report_previous_update_result()
    props = captured.call_args.args[1]
    assert props["outcome"] == "success"
    assert "msi_retries" not in props


def test_exhausted_1310_result_classifies_as_msi_error():
    record = {
        "version": "4.5.5",
        "stage": "install",
        "exit": "1603",
        "msi_error": "1310",
        "msi_retries": "2",
        "elevation": "none",
    }
    verdict = installer.classify_result(record, "4.5.2", PER_USER_DIR + r"\mixar.exe")
    assert (verdict["outcome"], verdict["failure_reason"]) == ("failed", "msi_error")
