"""End-to-end test: build a real package and run the real tailscaled from it.

Lays the .apk out the way ADM installs it, then drives it through the same
hook scripts ADM calls. tailscaled runs as an ordinary user in userspace
networking mode, so no root, TUN device or NAS is needed; this checks
everything except the kernel networking, which only a NAS can check (see
docs/TESTING.md for the on-device smoke test).

Opt-in, because it downloads ~30 MB of Tailscale binaries:
    RUN_INTEGRATION=1 python -m pytest tests/test_integration.py
Add RUN_NETWORK_TESTS=1 to also ask Tailscale's servers for a login URL.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from conftest import REPO
import apkg
import build

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not sys.platform.startswith("linux"), reason="needs Linux (use WSL on Windows)"),
    pytest.mark.skipif(os.environ.get("RUN_INTEGRATION") != "1", reason="set RUN_INTEGRATION=1 to run"),
]

HOST_ARCH = {"x86_64": "x86-64", "aarch64": "arm64", "armv7l": "arm"}.get(platform.machine())
SHELL = os.environ.get("TEST_SH", "sh")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def install_apk(apk_path: Path, pkg_dir: Path) -> None:
    """Unpack an APK the way ADM does: data at the top, control files in CONTROL/."""
    apk = apkg.read_apk(apk_path)
    for prefix, members in (("CONTROL/", apk.control), ("", apk.data)):
        for name, m in members.items():
            if name == ".":
                continue
            target = pkg_dir / (prefix + name)
            if m.kind == "dir":
                target.mkdir(parents=True, exist_ok=True)
                target.chmod(m.mode)
            elif m.kind == "file":
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(m.data)
                target.chmod(m.mode)


class Nas:
    """A package installed into a temporary directory, plus helpers to drive it."""

    def __init__(self, root: Path, apk_path: Path):
        self.root = root
        self.apk_path = apk_path
        self.pkg = root / "AppCentral" / "tailscale-adm"
        self.run_dir = root / "run"
        self.web_port = free_port()
        self.env = {
            **os.environ,
            "APKG_PKG_DIR": str(self.pkg),
            "TS_ADM_RUN_DIR": str(self.run_dir),
            "TS_ADM_UPGRADE_BACKUP": str(root / "upgrade-backup"),
            "TS_ADM_TUN_DEV": str(root / "no-tun"),
            "TS_ADM_START_TIMEOUT": "30",
        }

    def install(self) -> None:
        install_apk(self.apk_path, self.pkg)
        conf = self.pkg / "etc" / "tailscale-adm.conf"
        with conf.open("a") as f:
            f.write(f"\nTS_TUN_MODE=userspace\nTS_PORT=0\nTS_WEB_ADDR=127.0.0.1\nTS_WEB_PORT={self.web_port}\n")

    def hook(self, script: str, status: str) -> subprocess.CompletedProcess:
        return subprocess.run([SHELL, str(self.pkg / "CONTROL" / script)], env={**self.env, "APKG_PKG_STATUS": status},
                              capture_output=True, text=True, timeout=120)

    def ctl(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run([SHELL, str(self.pkg / "CONTROL" / "start-stop.sh"), *args], env=self.env,
                              capture_output=True, text=True, timeout=120)

    def cli(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run([str(self.pkg / "bin" / "tailscale"), f"--socket={self.run_dir}/tailscaled.sock", *args],
                              capture_output=True, text=True, timeout=60)

    def pid(self, name: str) -> int | None:
        try:
            return int((self.run_dir / f"{name}.pid").read_text())
        except (OSError, ValueError):
            return None

    def state_digest(self) -> str:
        return hashlib.sha256((self.pkg / "var/lib/tailscale/tailscaled.state").read_bytes()).hexdigest()

    def web(self, path: str, method: str = "GET", headers: dict | None = None, body: bytes | None = None):
        url = f"http://127.0.0.1:{self.web_port}{path}"
        req = urllib.request.Request(url, data=body, method=method, headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode()

    def wait_for_web(self, timeout: float = 20) -> None:
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                if self.web("/api/data")[0] == 200:
                    return
            except OSError:
                pass
            time.sleep(0.5)
        raise AssertionError("web UI never answered\n" + self.logs())

    def logs(self) -> str:
        out = []
        for name in ("tailscaled.log", "web.log"):
            p = self.pkg / "var" / "log" / name
            if p.exists():
                out.append(f"--- {name}\n" + p.read_text()[-4000:])
        return "\n".join(out)


def alive(pid: int | None) -> bool:
    if not pid:
        return False
    try:
        state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
        return state != "Z"
    except OSError:
        return False


@pytest.fixture(scope="module")
def apk_path(tmp_path_factory) -> Path:
    if HOST_ARCH is None:
        pytest.skip(f"no ADM architecture for {platform.machine()}")
    version = build.resolve_version("pinned")
    opts = build.BuildOptions(version=version, archs=[HOST_ARCH], out_dir=tmp_path_factory.mktemp("dist"))
    [out] = build.build(opts)
    return out


@pytest.fixture(scope="module")
def nas(tmp_path_factory, apk_path):
    nas = Nas(tmp_path_factory.mktemp("nas"), apk_path)
    # ADM runs pre-install.sh from the unpacked package before moving the
    # files into place; unpacking first is equivalent for these scripts.
    nas.install()
    r = nas.hook("pre-install.sh", "install")
    assert r.returncode == 0, r.stdout + r.stderr
    assert nas.hook("post-install.sh", "install").returncode == 0
    r = nas.ctl("start")
    assert r.returncode == 0, r.stdout + r.stderr + nas.logs()
    nas.wait_for_web()
    yield nas
    nas.ctl("stop")


def test_built_package_is_valid(apk_path):
    assert apkg.validate_apk(apk_path) == []


def test_daemon_runs_and_reports_status(nas):
    r = nas.ctl("status")
    assert r.returncode == 0, r.stdout
    assert "userspace networking" in r.stdout
    assert "backend: NeedsLogin" in r.stdout


def test_real_cli_talks_to_daemon(nas):
    r = nas.cli("status", "--json")
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["BackendState"] == "NeedsLogin"
    assert nas.cli("version").stdout.split()[0] == build.resolve_version("pinned")


def test_web_ui_serves_status(nas):
    status, body = nas.web("/api/data")
    assert status == 200
    data = json.loads(body)
    assert data["Status"] == "NeedsLogin"
    assert data["TUNMode"] is False  # userspace networking


def test_web_ui_csrf_rules(nas):
    """Browsers send Sec-Fetch-Site; requests from other sites are refused.

    These pin down the web UI behavior the ADM login flow depends on.
    """
    origin = f"http://127.0.0.1:{nas.web_port}"
    same_site = {"Origin": origin, "Sec-Fetch-Site": "same-origin", "Content-Type": "application/json"}
    status, _ = nas.web("/api/no-such-endpoint", "POST", same_site, b"{}")
    assert status == 404  # passed the CSRF check, then hit an unknown endpoint

    cross_site = {"Origin": "http://evil.example", "Sec-Fetch-Site": "cross-site", "Content-Type": "application/json"}
    status, body = nas.web("/api/up", "POST", cross_site, b"{}")
    assert status == 403, body

    proxied = {"Origin": "https://nas.example:22689", "Content-Type": "application/json"}  # no Sec-Fetch-Site
    status, body = nas.web("/api/up", "POST", proxied, b"{}")
    assert status == 403 and "mismatched Origin" in body


@pytest.mark.network
@pytest.mark.skipif(os.environ.get("RUN_NETWORK_TESTS") != "1", reason="set RUN_NETWORK_TESTS=1 to contact Tailscale")
def test_log_in_button_returns_login_url(nas):
    """What the web UI's "Log In" button does: POST /api/up with {}, then open the URL.

    On a node that has never logged in, stock tailscaled leaves this request
    hanging forever (the "Log In does nothing" bug). tailscale-adm starts a
    login in the background at startup so the URL is ready.
    """
    headers = {"Origin": f"http://127.0.0.1:{nas.web_port}", "Sec-Fetch-Site": "same-origin",
               "Content-Type": "application/json"}
    started = time.time()
    status, body = nas.web("/api/up", "POST", headers, b"{}")
    assert status == 200, body
    url = json.loads(body)["url"]
    assert url.startswith("https://login.tailscale.com/")
    assert time.time() - started < 10, "Log In took too long; a browser would block the popup"
    status_out = nas.ctl("status").stdout
    assert f"to log in, open: {url}" in status_out


def test_diag(nas):
    r = nas.ctl("diag")
    assert r.returncode == 0
    assert "tailscaled is running" in r.stdout
    assert "other tailscaled: none" in r.stdout


def test_restart_keeps_identity(nas):
    before = nas.state_digest()
    old_pid = nas.pid("tailscaled")
    r = nas.ctl("restart")
    assert r.returncode == 0, r.stdout + r.stderr
    nas.wait_for_web()
    assert nas.pid("tailscaled") != old_pid
    assert not alive(old_pid)
    assert nas.state_digest() == before


def test_upgrade_keeps_identity(nas):
    before = nas.state_digest()
    assert nas.hook("pre-install.sh", "upgrade").returncode == 0
    assert nas.hook("pre-uninstall.sh", "upgrade").returncode == 0
    assert not alive(nas.pid("tailscaled"))
    shutil.rmtree(nas.pkg)  # ADM replaces the package directory
    install_apk(nas.apk_path, nas.pkg)
    r = nas.hook("post-install.sh", "upgrade")
    assert r.returncode == 0, r.stdout + r.stderr
    assert nas.state_digest() == before
    assert f"TS_WEB_PORT={nas.web_port}" in (nas.pkg / "etc" / "tailscale-adm.conf").read_text()
    r = nas.ctl("start")
    assert r.returncode == 0, r.stdout + r.stderr + nas.logs()
    nas.wait_for_web()
    assert nas.state_digest() == before


def test_stop_leaves_nothing_running(nas):
    daemon, web = nas.pid("tailscaled"), nas.pid("web")
    assert alive(daemon) and alive(web)
    r = nas.ctl("stop")
    assert r.returncode == 0
    time.sleep(1)
    assert not alive(daemon)
    assert not alive(web)
    assert "killed it" not in r.stdout  # tailscaled exited cleanly on TERM
    assert nas.ctl("status").returncode == 3
    assert nas.ctl("start").returncode == 0  # and it comes back for the fixture teardown
