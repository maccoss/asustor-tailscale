"""Tests for tools/build.py, using a fake package server (no network)."""

from __future__ import annotations

import hashlib
import json
import shutil

import pytest

from conftest import FAKE_VERSION
import apkg
import build


def test_builds_valid_package(build_opts, fake_server):
    fake_server()
    [out] = build.build(build_opts())
    assert out.name == f"tailscale-adm_{FAKE_VERSION}.r01_x86-64.apk"
    assert apkg.validate_apk(out) == []
    apk = apkg.read_apk(out)
    general = apk.config["general"]
    assert general["version"] == f"{FAKE_VERSION}.r01"
    assert general["architecture"] == "x86-64"
    assert apk.data["bin/tailscaled"].mode == 0o755
    assert apk.data["bin/tailscale-adm"].mode == 0o755
    assert apk.data["etc/tailscale-adm.conf"].mode == 0o644
    assert apk.data["var/lib/tailscale"].mode == 0o700
    assert "config.json.in" not in apk.control
    assert f"Tailscale {FAKE_VERSION}" in apk.control["changelog.txt"].data.decode()


def test_builds_every_architecture(build_opts, fake_server):
    fake_server()
    outs = build.build(build_opts(archs=list(build.ARCHITECTURES)))
    assert sorted(p.name.rsplit("_", 1)[1] for p in outs) == ["arm.apk", "arm64.apk", "x86-64.apk"]
    for out in outs:
        assert apkg.validate_apk(out) == []
    sums = (outs[0].parent / "SHA256SUMS").read_text().splitlines()
    assert len(sums) == 3
    for line in sums:
        digest, name = line.split()
        assert hashlib.sha256((outs[0].parent / name).read_bytes()).hexdigest() == digest


def test_checksum_mismatch_fails(build_opts, fake_server):
    fake_server(checksum="0" * 64)
    with pytest.raises(build.BuildError, match="checksum mismatch"):
        build.build(build_opts())


def test_wrong_binary_architecture_fails_validation(build_opts, fake_server):
    fake_server(machine=apkg.ELF_MACHINES["arm"])  # 32-bit ARM binaries in the amd64 tarball
    with pytest.raises(build.BuildError, match="failed validation"):
        build.build(build_opts())
    assert not list((build_opts().out_dir).glob("*.apk"))


def test_missing_binary_in_tarball_fails(build_opts, fake_server):
    fake_server(omit="tailscaled")
    with pytest.raises(build.BuildError, match="no tailscaled"):
        build.build(build_opts())


def test_downloads_are_cached_for_offline_builds(build_opts, fake_server):
    fake_server()
    build.build(build_opts())
    for f in fake_server.root.iterdir():
        f.unlink()  # the "server" is gone
    [out] = build.build(build_opts(offline=True))
    assert apkg.validate_apk(out) == []


def test_offline_without_cache_fails(build_opts):
    with pytest.raises(build.BuildError, match="--offline"):
        build.build(build_opts(offline=True))


def test_corrupted_cache_is_detected(build_opts, fake_server):
    fake_server()
    opts = build_opts()
    build.build(opts)
    cached = opts.cache_dir / f"tailscale_{FAKE_VERSION}_amd64.tgz"
    cached.write_bytes(cached.read_bytes()[:-10])
    with pytest.raises(build.BuildError, match="checksum mismatch"):
        build.build(opts)


def test_reproducible_builds(build_opts, fake_server, tmp_path):
    fake_server()
    [a] = build.build(build_opts(out_dir=tmp_path / "a"))
    [b] = build.build(build_opts(out_dir=tmp_path / "b"))
    assert a.read_bytes() == b.read_bytes()


def test_default_maintainer_matches_license():
    license_text = (build.REPO_ROOT / "LICENSE").read_text(encoding="utf-8")
    assert f"Copyright (c) 2026, {build.DEFAULT_MAINTAINER}\n" in license_text


def test_maintainer_and_revision_are_applied(build_opts, fake_server):
    fake_server()
    [out] = build.build(build_opts(revision=7, maintainer="Someone", email="someone@example.com"))
    general = apkg.read_apk(out).config["general"]
    assert general["version"] == f"{FAKE_VERSION}.r07"
    assert general["maintainer"] == "Someone"
    assert general["email"] == "someone@example.com"


def test_crlf_in_package_files_is_rejected(build_opts, fake_server, tmp_path):
    fake_server()
    pkg = tmp_path / "pkg"
    shutil.copytree(build.PACKAGE_DIR, pkg)
    script = pkg / "CONTROL" / "start-stop.sh"
    script.write_bytes(script.read_bytes().replace(b"\n", b"\r\n"))
    with pytest.raises(build.BuildError, match="CRLF"):
        build.build(build_opts(package_dir=pkg))


def test_resolve_version():
    # file:// URLs cannot carry the ?mode=json query, so resolve "latest" via a stub fetch.
    original = build.fetch
    build.fetch = lambda url: json.dumps({"TarballsVersion": "9.8.7"}).encode()
    try:
        assert build.resolve_version("latest") == "9.8.7"
    finally:
        build.fetch = original
    assert build.resolve_version("1.2.3") == "1.2.3"
    assert build.resolve_version("pinned") == build.VERSION_FILE.read_text().strip()
    for bad in ("v1.2.3", "1.2", "latest-ish"):
        with pytest.raises(build.BuildError):
            build.resolve_version(bad)


def test_cli_reports_errors(capsys, tmp_path):
    rc = build.main(["--version", "1.2.3", "--offline", "--cache", str(tmp_path), "--out", str(tmp_path / "o")])
    assert rc == 1
    assert "error:" in capsys.readouterr().err


def test_package_version_format():
    assert build.package_version("1.106.4", 1) == "1.106.4.r01"
    assert build.package_version("1.106.4", 12) == "1.106.4.r12"
