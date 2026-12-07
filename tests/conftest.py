"""Shared fixtures: a fake Tailscale package server so build tests need no network."""

from __future__ import annotations

import hashlib
import io
import struct
import sys
import tarfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tools"))

import apkg  # noqa: E402
import build  # noqa: E402

FAKE_VERSION = "1.2.3"


def fake_elf(machine: int, bits: int) -> bytes:
    """A minimal ELF header with the given e_machine, padded like a binary."""
    header = bytearray(64)
    header[:4] = b"\x7fELF"
    header[4] = 2 if bits == 64 else 1
    header[5] = 1  # little-endian
    header[6] = 1
    struct.pack_into("<H", header, 16, 2)  # ET_EXEC
    struct.pack_into("<H", header, 18, machine)
    return bytes(header) + b"\0" * 64


def fake_tarball(version: str, ts_arch: str, machine: tuple[int, int] | None = None,
                 omit: str | None = None) -> bytes:
    adm_arch = {v: k for k, v in build.ARCHITECTURES.items()}[ts_arch]
    elf = fake_elf(*(machine or apkg.ELF_MACHINES[adm_arch]))
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w:gz") as tar:
        for name in ("tailscale", "tailscaled"):
            if name == omit:
                continue
            info = tarfile.TarInfo(f"tailscale_{version}_{ts_arch}/{name}")
            info.size, info.mode, info.mtime = len(elf), 0o755, 1_700_000_000
            tar.addfile(info, io.BytesIO(elf))
    return raw.getvalue()


@pytest.fixture
def fake_server(tmp_path: Path):
    """A directory laid out like pkgs.tailscale.com/stable, served via file:// URLs."""
    root = tmp_path / "server"
    root.mkdir()

    def publish(version: str = FAKE_VERSION, archs=("amd64", "arm64", "arm"), checksum: str | None = None, **kw):
        for ts_arch in archs:
            blob = fake_tarball(version, ts_arch, **kw)
            name = f"tailscale_{version}_{ts_arch}.tgz"
            (root / name).write_bytes(blob)
            digest = checksum or hashlib.sha256(blob).hexdigest()
            (root / (name + ".sha256")).write_text(digest + "\n")
        return root

    publish.root = root
    publish.url = root.as_uri()
    return publish


@pytest.fixture
def build_opts(tmp_path: Path, fake_server):
    def make(**overrides) -> build.BuildOptions:
        values = dict(
            version=FAKE_VERSION,
            archs=["x86-64"],
            out_dir=tmp_path / "dist",
            cache_dir=tmp_path / "cache",
            base_url=fake_server.url,
        )
        values.update(overrides)
        return build.BuildOptions(**values)

    return make
