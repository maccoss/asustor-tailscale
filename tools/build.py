#!/usr/bin/env python3
"""Build ASUSTOR ADM packages (.apk) for Tailscale.

Downloads Tailscale's official static Linux binaries from pkgs.tailscale.com,
verifies them against the published SHA-256 checksums, and packs them with the
files under package/ into one .apk per architecture.

    python tools/build.py                       # pinned version, all architectures
    python tools/build.py --arch x86-64         # just one architecture
    python tools/build.py --version latest      # newest stable Tailscale

Only the Python standard library is needed, on Windows, macOS or Linux.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import sys
import tarfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import apkg  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parent.parent
PACKAGE_DIR = REPO_ROOT / "package"
VERSION_FILE = REPO_ROOT / "TAILSCALE_VERSION"
DEFAULT_BASE_URL = "https://pkgs.tailscale.com/stable"
DEFAULT_MAINTAINER = "Michael MacCoss"

# ADM architecture name -> Tailscale tarball architecture.
ARCHITECTURES = {
    "x86-64": "amd64",
    "arm64": "arm64",
    "arm": "arm",
}

# Files in the package tree that are rendered rather than copied.
TEMPLATES = {"CONTROL/config.json.in": "CONTROL/config.json", "CONTROL/changelog.txt": "CONTROL/changelog.txt"}

VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")


class BuildError(Exception):
    pass


@dataclass
class BuildOptions:
    version: str
    archs: list[str]
    revision: int = 1
    out_dir: Path = REPO_ROOT / "dist"
    cache_dir: Path = REPO_ROOT / ".cache" / "downloads"
    base_url: str = DEFAULT_BASE_URL
    package_dir: Path = PACKAGE_DIR
    maintainer: str = DEFAULT_MAINTAINER
    email: str = ""
    offline: bool = False


def fetch(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "asustor-tailscale-build"})
    with urllib.request.urlopen(request, timeout=120) as response:
        return response.read()


def resolve_version(spec: str, base_url: str = DEFAULT_BASE_URL) -> str:
    """Turn "pinned", "latest" or "1.2.3" into a concrete Tailscale version."""
    if spec == "pinned":
        spec = VERSION_FILE.read_text(encoding="utf-8").strip()
    if spec == "latest":
        index = json.loads(fetch(base_url.rstrip("/") + "/?mode=json"))
        spec = index.get("TarballsVersion", "")
    if not VERSION_RE.match(spec):
        raise BuildError(f"not a Tailscale version: {spec!r}")
    return spec


def package_version(ts_version: str, revision: int) -> str:
    """ADM package version, following the official app's "1.104.7.r01" style."""
    return f"{ts_version}.r{revision:02d}"


def download_tarball(opts: BuildOptions, ts_arch: str) -> bytes:
    """Return the verified Tailscale tarball for one architecture, using the cache."""
    name = f"tailscale_{opts.version}_{ts_arch}.tgz"
    cached = opts.cache_dir / name
    url = f"{opts.base_url.rstrip('/')}/{name}"
    if cached.exists():
        blob = cached.read_bytes()
    elif opts.offline:
        raise BuildError(f"{name} is not in {opts.cache_dir} and --offline was given")
    else:
        print(f"  downloading {url}")
        blob = fetch(url)

    sha_cached = cached.with_name(name + ".sha256")
    if sha_cached.exists():
        expected = sha_cached.read_text(encoding="ascii")
    elif opts.offline:
        raise BuildError(f"{name}.sha256 is not in {opts.cache_dir} and --offline was given")
    else:
        expected = fetch(url + ".sha256").decode("ascii")
    expected = expected.strip().split()[0].lower() if expected.strip() else ""
    actual = hashlib.sha256(blob).hexdigest()
    if actual != expected:
        raise BuildError(f"checksum mismatch for {name}: expected {expected}, got {actual}")

    opts.cache_dir.mkdir(parents=True, exist_ok=True)
    cached.write_bytes(blob)
    sha_cached.write_text(expected + "\n", encoding="ascii")
    return blob


def extract_binaries(tarball: bytes, version: str, ts_arch: str) -> dict[str, bytes]:
    prefix = f"tailscale_{version}_{ts_arch}/"
    wanted = {prefix + "tailscale": "tailscale", prefix + "tailscaled": "tailscaled"}
    found: dict[str, bytes] = {}
    with tarfile.open(fileobj=io.BytesIO(tarball), mode="r:gz") as tar:
        for info in tar.getmembers():
            if info.name in wanted and info.isfile():
                f = tar.extractfile(info)
                if f is not None:
                    found[wanted[info.name]] = f.read()
    missing = set(wanted.values()) - set(found)
    if missing:
        raise BuildError(f"tarball for {ts_arch} has no {', '.join(sorted(missing))}")
    return found


def tarball_mtime(tarball: bytes) -> int:
    """A reproducible timestamp for the package: the newest entry in Tailscale's tarball."""
    with tarfile.open(fileobj=io.BytesIO(tarball), mode="r:gz") as tar:
        return max((int(i.mtime) for i in tar.getmembers()), default=0)


def is_executable(rel: str, blob: bytes) -> bool:
    return rel.startswith("bin/") or rel.endswith(".sh") or blob.startswith(b"#!")


def collect_package_files(opts: BuildOptions, arch: str, version: str) -> tuple[list[apkg.Entry], list[apkg.Entry]]:
    substitutions = {
        "@VERSION@": version,
        "@TS_VERSION@": opts.version,
        "@ARCH@": arch,
        "@MAINTAINER@": opts.maintainer,
        "@EMAIL@": opts.email,
    }
    control: list[apkg.Entry] = []
    data: list[apkg.Entry] = []
    for path in sorted(opts.package_dir.rglob("*")):
        if not path.is_file() or path.name in (".gitkeep", ".DS_Store"):
            continue
        rel = path.relative_to(opts.package_dir).as_posix()
        blob = path.read_bytes()
        is_text = not blob.startswith(b"\x89PNG")
        if is_text and b"\r\n" in blob:
            raise BuildError(f"{rel} has CRLF line endings; check .gitattributes (ADM needs LF)")
        if rel in TEMPLATES:
            text = blob.decode("utf-8")
            for key, value in substitutions.items():
                text = text.replace(key, value)
            rel = TEMPLATES[rel]
            blob = text.encode("utf-8")
        mode = apkg.EXEC_MODE if is_executable(rel, blob) else apkg.FILE_MODE
        if rel.startswith("CONTROL/"):
            control.append(apkg.Entry(rel[len("CONTROL/"):], blob, mode))
        else:
            data.append(apkg.Entry(rel, blob, mode))
    # Directories the scripts expect, so a fresh install has them even before first start.
    data.append(apkg.Entry("var/lib/tailscale", None, 0o700))
    data.append(apkg.Entry("var/log", None, apkg.DIR_MODE))
    return control, data


def build_one(opts: BuildOptions, arch: str) -> Path:
    if arch not in ARCHITECTURES:
        raise BuildError(f"unknown architecture {arch!r}; choose from {', '.join(ARCHITECTURES)}")
    ts_arch = ARCHITECTURES[arch]
    version = package_version(opts.version, opts.revision)
    print(f"{arch}: Tailscale {opts.version} ({ts_arch}) -> package {version}")

    tarball = download_tarball(opts, ts_arch)
    binaries = extract_binaries(tarball, opts.version, ts_arch)
    control, data = collect_package_files(opts, arch, version)
    for name, blob in binaries.items():
        data.append(apkg.Entry(f"bin/{name}", blob, apkg.EXEC_MODE))

    mtime = int(os.environ.get("SOURCE_DATE_EPOCH") or tarball_mtime(tarball))
    out = opts.out_dir / f"tailscale-adm_{version}_{arch}.apk"
    apkg.write_apk(out, control, data, mtime)

    errors = apkg.validate_apk(out)
    if errors:
        out.unlink()
        raise BuildError(f"{out.name} failed validation:\n  " + "\n  ".join(errors))
    print(f"  wrote {out.relative_to(REPO_ROOT) if out.is_relative_to(REPO_ROOT) else out}")
    return out


def write_checksums(paths: list[Path]) -> Path:
    out = paths[0].parent / "SHA256SUMS"
    lines = [f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}" for p in sorted(paths)]
    out.write_text("\n".join(lines) + "\n", encoding="ascii")
    return out


def build(opts: BuildOptions) -> list[Path]:
    built = [build_one(opts, arch) for arch in opts.archs]
    if built:
        write_checksums(built)
    return built


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", default="pinned",
                        help='Tailscale version: "pinned" (TAILSCALE_VERSION file), "latest", or e.g. 1.106.4')
    parser.add_argument("--arch", action="append", choices=sorted(ARCHITECTURES),
                        help="ADM architecture to build; repeat for several (default: all)")
    parser.add_argument("--revision", type=int, default=1, help="package revision, the NN in .rNN (default 1)")
    parser.add_argument("--out", type=Path, default=REPO_ROOT / "dist", help="output directory (default dist/)")
    parser.add_argument("--cache", type=Path, default=REPO_ROOT / ".cache" / "downloads", help="download cache")
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL, help="Tailscale package server (or a file:// URL)")
    parser.add_argument("--maintainer", default=os.environ.get("APK_MAINTAINER", DEFAULT_MAINTAINER))
    parser.add_argument("--email", default=os.environ.get("APK_EMAIL", ""))
    parser.add_argument("--offline", action="store_true", help="use only cached downloads")
    parser.add_argument("--print-version", action="store_true", help="print the resolved Tailscale version and exit")
    args = parser.parse_args(argv)

    try:
        version = resolve_version(args.version, args.base_url)
        if args.print_version:
            print(version)
            return 0
        opts = BuildOptions(
            version=version,
            archs=args.arch or list(ARCHITECTURES),
            revision=args.revision,
            out_dir=args.out.resolve(),
            cache_dir=args.cache.resolve(),
            base_url=args.base_url,
            maintainer=args.maintainer,
            email=args.email,
            offline=args.offline,
        )
        build(opts)
    except (BuildError, apkg.ApkError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
