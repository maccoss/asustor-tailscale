"""Consistency checks across the files under package/ (no build needed)."""

from __future__ import annotations

import json
import re

from conftest import REPO
import apkg
import build

PKG = REPO / "package"


def config() -> dict:
    text = (PKG / "CONTROL" / "config.json.in").read_text()
    for key in ("@VERSION@", "@ARCH@", "@MAINTAINER@", "@EMAIL@"):
        text = text.replace(key, {"@VERSION@": "1.0.0.r01", "@ARCH@": "x86-64"}.get(key, "x"))
    return json.loads(text)


def conf_defaults() -> dict[str, str]:
    values = {}
    for line in (PKG / "etc" / "tailscale-adm.conf").read_text().splitlines():
        m = re.match(r"^([A-Z_]+)=(.*)$", line)
        if m:
            values[m.group(1)] = m.group(2)
    return values


def script_defaults() -> dict[str, str]:
    """The TS_* defaults hard-coded at the top of bin/tailscale-adm."""
    text = (PKG / "bin" / "tailscale-adm").read_text()
    block = text.split("# Defaults.", 1)[1].split("if [ -r", 1)[0]
    return dict(re.findall(r"^(TS_[A-Z_]+)=(.*)$", block, re.M))


def test_config_template_is_valid():
    assert apkg.validate_config(config()) == []


def test_package_name_matches_scripts():
    name = config()["general"]["package"]
    for path in [*(PKG / "CONTROL").glob("*.sh"), PKG / "bin" / "tailscale-adm"]:
        text = path.read_text()
        assert f"/usr/local/AppCentral/{name}" in text or f"PKG_NAME={name}" in text, path.name


def test_web_port_agrees_everywhere():
    """The ADM desktop icon and the default setting must agree."""
    cfg = config()
    port = cfg["adm-desktop"]["app"]["port"]
    assert int(conf_defaults()["TS_WEB_PORT"]) == port
    assert int(script_defaults()["TS_WEB_PORT"]) == port


def test_tailscale_port_agrees_everywhere():
    port = int(conf_defaults()["TS_PORT"])
    assert int(script_defaults()["TS_PORT"]) == port
    assert port in config()["register"]["port"]


def test_conf_file_and_script_defaults_match():
    conf, script = conf_defaults(), script_defaults()
    assert set(conf) == set(script), "a setting is documented in only one place"
    for key in conf:
        assert conf[key] == script[key], key


def test_web_port_is_not_offered_for_internet_forwarding():
    """ADM offers to forward every register.port through the router (UPnP).

    The web UI is an unauthenticated login page: exposed to the internet while
    the NAS is logged out, anyone could attach the NAS to their own tailnet.
    """
    cfg = config()
    assert cfg["adm-desktop"]["app"]["port"] not in cfg["register"]["port"]


def test_ports_avoid_other_tailscale_apps_and_adm():
    # 22688/22689: official tailscale-docker app; 8089: tailscale-native;
    # 8000/8001: ADM itself.
    taken = {22688, 22689, 8089, 8000, 8001}
    cfg = config()
    assert not taken & set(cfg["register"]["port"])
    assert cfg["adm-desktop"]["app"]["port"] not in taken


def test_symbolic_links_point_at_shipped_commands():
    links = config()["register"]["symbolic-link"]["/bin"]
    assert "tailscale-adm" in links
    for name in links:
        assert (PKG / "bin" / name).exists() or name in ("tailscale", "tailscaled")


def test_all_hook_scripts_are_known_to_adm():
    for path in (PKG / "CONTROL").glob("*.sh"):
        assert path.name in apkg.HOOK_SCRIPTS, path.name


def test_text_files_use_lf():
    for path in PKG.rglob("*"):
        if path.is_file() and path.suffix != ".png":
            assert b"\r\n" not in path.read_bytes(), path


def test_icon_meets_adm_rules():
    assert apkg.png_size((PKG / "CONTROL" / "icon.png").read_bytes()) == apkg.ICON_SIZE


def test_pinned_version_is_well_formed():
    assert build.VERSION_RE.match(build.VERSION_FILE.read_text().strip())


def test_foreign_tailscaled_check_is_identical_in_both_copies():
    """pre-install.sh duplicates foreign_tailscaled; keep the copies in step."""
    def body(path):
        text = path.read_text()
        start = text.index("foreign_tailscaled() {")
        end = text.index("\n}\n", start)
        return [line.strip() for line in text[start:end].splitlines() if line.strip() and not line.strip().startswith("#")]

    assert body(PKG / "bin" / "tailscale-adm") == body(PKG / "CONTROL" / "pre-install.sh")
