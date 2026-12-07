"""Tests for the APK reader, writer and validator in tools/apkg.py."""

from __future__ import annotations

import gzip
import io
import json
import tarfile
import zipfile
from pathlib import Path

import pytest

from conftest import REPO, fake_elf
import apkg

ICON = (REPO / "package" / "CONTROL" / "icon.png").read_bytes()


def minimal_config(**general) -> dict:
    g = {
        "package": "demo",
        "name": "Demo",
        "version": "1.0.0.r01",
        "architecture": "any",
        "firmware": "4.1.0",
    }
    g.update(general)
    return {"general": g}


def write_demo(tmp_path: Path, config: dict | None = None, control_extra=(), data=(), name=None) -> Path:
    config = config or minimal_config()
    g = config["general"]
    path = tmp_path / (name or f"{g['package']}_{g['version']}_{g['architecture']}.apk")
    control = [
        apkg.Entry("config.json", json.dumps(config).encode()),
        apkg.Entry("icon.png", ICON),
        *control_extra,
    ]
    return apkg.write_apk(path, control, list(data), mtime=1_700_000_000)


def test_roundtrip(tmp_path):
    path = write_demo(
        tmp_path,
        control_extra=[apkg.Entry("start-stop.sh", b"#!/bin/sh\nexit 0\n", apkg.EXEC_MODE)],
        data=[apkg.Entry("bin/tool", b"#!/bin/sh\necho hi\n", apkg.EXEC_MODE), apkg.Entry("etc/x.conf", b"a=1\n")],
    )
    apk = apkg.read_apk(path)
    assert apk.apkg_version == "2.0"
    assert apk.zip_names == ["apkg-version", "control.tar.gz", "data.tar.gz"]
    assert apk.config["general"]["package"] == "demo"
    assert apk.control["start-stop.sh"].mode == 0o755
    assert apk.data["bin/tool"].data == b"#!/bin/sh\necho hi\n"
    assert apk.data["etc/x.conf"].mode == 0o644
    assert apk.data["bin"].kind == "dir"  # parent directories are added
    assert apkg.validate_apk(path) == []


def test_tar_layout_matches_asustor_tool(tmp_path):
    """ASUSTOR's tool archives with tar.add('.'), giving a '.' root and './' prefixes."""
    path = write_demo(tmp_path, data=[apkg.Entry("bin/tool", b"x")])
    with zipfile.ZipFile(path) as zf:
        with tarfile.open(fileobj=io.BytesIO(zf.read("data.tar.gz"))) as tar:
            names = tar.getnames()
            infos = tar.getmembers()
    assert names[0] == "."
    assert all(n == "." or n.startswith("./") for n in names)
    assert all(i.uid == 0 and i.gid == 0 and i.uname == "root" for i in infos)


def test_zip_members_are_stored_in_order(tmp_path):
    path = write_demo(tmp_path)
    with zipfile.ZipFile(path) as zf:
        infos = zf.infolist()
        assert [i.filename for i in infos] == list(apkg.APK_MEMBERS)
        assert all(i.compress_type == zipfile.ZIP_STORED for i in infos)
        assert zf.read("apkg-version") == b"2.0\n"


def test_build_is_reproducible(tmp_path):
    a = write_demo(tmp_path / "a", data=[apkg.Entry("bin/tool", b"x", apkg.EXEC_MODE)])
    b = write_demo(tmp_path / "b", data=[apkg.Entry("bin/tool", b"x", apkg.EXEC_MODE)])
    assert a.read_bytes() == b.read_bytes()


def test_gzip_header_has_no_timestamp():
    blob = apkg.build_tar_gz([apkg.Entry("a", b"1")], mtime=123)
    assert blob[4:8] == b"\0\0\0\0"
    assert gzip.decompress(blob)


@pytest.mark.parametrize("bad", ["../escape", "/abs/../x", "a/./b", ""])
def test_unsafe_paths_are_rejected(bad):
    with pytest.raises(apkg.ApkError):
        apkg.build_tar_gz([apkg.Entry(bad, b"x")], mtime=0)


def test_duplicate_entries_are_rejected():
    with pytest.raises(apkg.ApkError, match="duplicate"):
        apkg.build_tar_gz([apkg.Entry("a", b"1"), apkg.Entry("./a", b"2")], mtime=0)


def test_file_and_directory_conflict_is_rejected():
    with pytest.raises(apkg.ApkError):
        apkg.build_tar_gz([apkg.Entry("a", b"1"), apkg.Entry("a/b", b"2")], mtime=0)


def test_control_files_cannot_go_in_data(tmp_path):
    with pytest.raises(apkg.ApkError, match="CONTROL"):
        apkg.write_apk(tmp_path / "x.apk", [], [apkg.Entry("CONTROL/config.json", b"{}")], 0)


def test_symlinks_roundtrip(tmp_path):
    path = write_demo(tmp_path, data=[apkg.Entry("lib/libx.so.1", b"x"), apkg.Entry("lib/libx.so", link="libx.so.1")])
    m = apkg.read_apk(path).data["lib/libx.so"]
    assert m.kind == "symlink" and m.link == "libx.so.1"


# --- validation ---------------------------------------------------------------

def test_validator_flags_crlf_scripts(tmp_path):
    path = write_demo(tmp_path, control_extra=[apkg.Entry("start-stop.sh", b"#!/bin/sh\r\nexit 0\r\n", apkg.EXEC_MODE)])
    assert any("CRLF" in e for e in apkg.validate_apk(path))


def test_validator_flags_bash_shebang(tmp_path):
    path = write_demo(tmp_path, control_extra=[apkg.Entry("post-install.sh", b"#!/bin/bash\nexit 0\n", apkg.EXEC_MODE)])
    assert any("#!/bin/sh" in e for e in apkg.validate_apk(path))


def test_validator_flags_non_executable_hook(tmp_path):
    path = write_demo(tmp_path, control_extra=[apkg.Entry("start-stop.sh", b"#!/bin/sh\n", apkg.FILE_MODE)])
    assert any("mode" in e for e in apkg.validate_apk(path))


def test_validator_flags_wrong_icon_size(tmp_path):
    config = minimal_config()
    path = tmp_path / "demo_1.0.0.r01_any.apk"
    tiny_png = ICON[:16] + (10).to_bytes(4, "big") + (10).to_bytes(4, "big") + ICON[24:]
    apkg.write_apk(path, [apkg.Entry("config.json", json.dumps(config).encode()), apkg.Entry("icon.png", tiny_png)], [], 0)
    assert any("icon.png" in e for e in apkg.validate_apk(path))


def test_validator_flags_file_name(tmp_path):
    path = write_demo(tmp_path, name="wrong.apk")
    assert any("file name" in e for e in apkg.validate_apk(path))


def test_validator_flags_wrong_binary_architecture(tmp_path):
    config = minimal_config(architecture="arm64")
    arm32 = fake_elf(*apkg.ELF_MACHINES["arm"])
    path = write_demo(tmp_path, config, data=[
        apkg.Entry("bin/tailscale", arm32, apkg.EXEC_MODE),
        apkg.Entry("bin/tailscaled", arm32, apkg.EXEC_MODE),
    ])
    errors = apkg.validate_apk(path)
    assert any("expected (183, 64)" in e for e in errors), errors


def test_validator_flags_missing_symlink_target(tmp_path):
    config = minimal_config()
    config["register"] = {"symbolic-link": {"/bin": ["nothere"]}}
    path = write_demo(tmp_path, config)
    assert any("nothere" in e for e in apkg.validate_apk(path))


def test_validator_rejects_non_zip(tmp_path):
    path = tmp_path / "x.apk"
    path.write_bytes(b"not a zip")
    assert apkg.validate_apk(path)


def test_validator_rejects_missing_members(tmp_path):
    path = tmp_path / "x.apk"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("apkg-version", "2.0\n")
    assert any("missing" in e for e in apkg.validate_apk(path))


@pytest.mark.parametrize(
    "change, fragment",
    [
        ({"architecture": "x86_64"}, "architecture"),  # ADM spells it x86-64
        ({"architecture": "amd64"}, "architecture"),
        ({"package": "has space"}, "package"),
        ({"package": "under_score"}, "package"),
        ({"firmware": "five"}, "firmware"),
        ({"version": ""}, "version"),
        ({"depends": "docker"}, "depends"),
        ({"maintainer": "@MAINTAINER@"}, "placeholder"),
    ],
)
def test_config_validation_rules(change, fragment):
    errors = apkg.validate_config(minimal_config(**change))
    assert any(fragment in e for e in errors), errors


def test_config_validation_register_rules():
    config = minimal_config()
    config["register"] = {
        "port": [41641, "8080", 70000],
        "symbolic-link": {"/opt": ["x"]},
        "boot-priority": {"start-order": 100},
    }
    config["adm-desktop"] = {"app": {"type": "custom", "protocol": "ftp", "port": 0, "url": "/"}}
    errors = apkg.validate_config(config)
    for fragment in ("'8080'", "70000", "/opt", "start-order", "protocol", "adm-desktop.app.port"):
        assert any(fragment in e for e in errors), (fragment, errors)


def test_minimal_config_is_valid():
    assert apkg.validate_config(minimal_config()) == []


def test_elf_and_png_helpers():
    assert apkg.elf_machine(fake_elf(62, 64)) == (62, 64)
    assert apkg.elf_machine(b"MZ not elf") is None
    assert apkg.png_size(ICON) == (90, 90)
    assert apkg.png_size(b"GIF89a") is None
