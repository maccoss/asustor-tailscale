"""Run the shell test suite (tests/shell) from pytest, once per available shell.

The shell tests start and stop background processes and read /proc, so they
need Linux. On Windows, run them through WSL:  wsl sh tests/shell/run-all-shells.sh
"""

from __future__ import annotations

import shutil
import subprocess
import sys

import pytest

from conftest import REPO

SHELLS = ["busybox sh", "dash", "bash"]

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="shell tests need Linux (use WSL)")


@pytest.mark.parametrize("shell", SHELLS)
def test_shell_suite(shell):
    if shutil.which(shell.split()[0]) is None:
        pytest.skip(f"{shell} is not installed")
    result = subprocess.run(
        [*shell.split(), str(REPO / "tests" / "shell" / "run.sh")],
        env={"PATH": "/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin", "TEST_SH": shell},
        capture_output=True,
        text=True,
        timeout=600,
    )
    print(result.stdout)
    print(result.stderr, file=sys.stderr)
    assert result.returncode == 0, result.stdout[-3000:]
