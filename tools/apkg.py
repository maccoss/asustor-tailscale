"""Read, write and validate ASUSTOR App Central packages (APKG 2.0 ".apk" files).

An APK is a zip archive holding exactly three members:

    apkg-version     the text "2.0\\n"
    control.tar.gz   the package's CONTROL folder (config.json, icon, hook scripts)
    data.tar.gz      everything else in the package folder (binaries, config)

ADM unpacks both tarballs into /usr/local/AppCentral/<package>/ and runs the
hook scripts as root. Reference: ASUSTOR "App Central Developer's Guide",
APKG 2.0, revision 4.2.5.

ASUSTOR's own apkg-tools script takes file modes and owners from the disk,
must run as root on Linux, and produces different bytes on every run. This
module builds the tarballs from explicit entries instead, so a package built on
Windows is identical to one built on Linux, and two builds of the same inputs
are byte-for-byte identical.
"""

from __future__ import annotations

import gzip
import io
import json
import re
import struct
import tarfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

APKG_FORMAT_VERSION = "2.0"
APK_MEMBERS = ("apkg-version", "control.tar.gz", "data.tar.gz")

# general.architecture values accepted by ADM 4.x and 5.x.
ALLOWED_ARCHITECTURES = ("x86-64", "arm64", "arm", "any")

# general.package may only use these characters.
PACKAGE_NAME_RE = re.compile(r"^[A-Za-z0-9+.\-]+$")

REQUIRED_GENERAL_FIELDS = ("package", "name", "version", "architecture", "firmware")

HOOK_SCRIPTS = (
    "pre-install.sh",
    "post-install.sh",
    "pre-uninstall.sh",
    "post-uninstall.sh",
    "start-stop.sh",
    "pre-snapshot-restore.sh",
    "post-snapshot-restore.sh",
)

SYMLINK_TARGET_DIRS = ("/bin", "/etc", "/lib", "/lib64", "/sbin", "/var")

ICON_SIZE = (90, 90)

# ELF e_machine and class for each architecture's Tailscale binaries.
ELF_MACHINES = {
    "x86-64": (62, 64),  # EM_X86_64
    "arm64": (183, 64),  # EM_AARCH64
    "arm": (40, 32),  # EM_ARM
}

DIR_MODE = 0o755
FILE_MODE = 0o644
EXEC_MODE = 0o755


@dataclass(frozen=True)
class Entry:
    """One file, directory or symlink inside control.tar.gz or data.tar.gz."""

    path: str  # relative POSIX path, without a leading "./"
    data: bytes | None = None  # None for a directory or symlink
    mode: int = FILE_MODE
    link: str | None = None  # symlink target

    @property
    def is_dir(self) -> bool:
        return self.data is None and self.link is None


@dataclass
class Member:
    """One member read back from a tarball inside an APK."""

    name: str
    mode: int
    uid: int
    gid: int
    uname: str
    gname: str
    kind: str  # "file", "dir", "symlink" or "other"
    data: bytes = b""
    link: str = ""


@dataclass
class Apk:
    """The parsed contents of an APK file."""

    zip_names: list[str]
    apkg_version: str
    control: dict[str, Member] = field(default_factory=dict)
    data: dict[str, Member] = field(default_factory=dict)

    @property
    def config(self) -> dict:
        return json.loads(self.control["config.json"].data)


class ApkError(Exception):
    pass


def _normalize(path: str) -> str:
    path = path.replace("\\", "/")
    while path.startswith("./"):
        path = path[2:]
    path = path.strip("/")
    if not path or path == ".":
        raise ApkError("empty path")
    parts = path.split("/")
    if any(p in ("", ".", "..") for p in parts):
        raise ApkError(f"unsafe path: {path!r}")
    return path


def build_tar_gz(entries: list[Entry], mtime: int) -> bytes:
    """Build a deterministic gzipped tar whose members are "./<path>", owned by root."""
    by_path: dict[str, Entry] = {}
    for entry in entries:
        path = _normalize(entry.path)
        if path in by_path:
            raise ApkError(f"duplicate entry: {path}")
        by_path[path] = Entry(path, entry.data, entry.mode, entry.link)
    # Add any parent directories that were not listed explicitly.
    for path in list(by_path):
        parts = path.split("/")
        for i in range(1, len(parts)):
            parent = "/".join(parts[:i])
            if parent not in by_path:
                by_path[parent] = Entry(parent, None, DIR_MODE)
            elif not by_path[parent].is_dir:
                raise ApkError(f"{parent} is both a file and a directory")

    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w", format=tarfile.GNU_FORMAT) as tar:
        tar.addfile(_tarinfo(".", tarfile.DIRTYPE, DIR_MODE, mtime))
        for path in sorted(by_path):
            entry = by_path[path]
            name = "./" + path
            if entry.link is not None:
                info = _tarinfo(name, tarfile.SYMTYPE, 0o777, mtime)
                info.linkname = entry.link
                tar.addfile(info)
            elif entry.data is None:
                tar.addfile(_tarinfo(name, tarfile.DIRTYPE, entry.mode, mtime))
            else:
                info = _tarinfo(name, tarfile.REGTYPE, entry.mode, mtime)
                info.size = len(entry.data)
                tar.addfile(info, io.BytesIO(entry.data))

    out = io.BytesIO()
    # mtime=0 and no file name keep the gzip header identical between builds.
    with gzip.GzipFile(filename="", fileobj=out, mode="wb", compresslevel=9, mtime=0) as gz:
        gz.write(raw.getvalue())
    return out.getvalue()


def _tarinfo(name: str, kind: bytes, mode: int, mtime: int) -> tarfile.TarInfo:
    info = tarfile.TarInfo(name)
    info.type = kind
    info.mode = mode
    info.uid = info.gid = 0
    info.uname = info.gname = "root"
    info.mtime = mtime
    return info


def write_apk(path: Path, control: list[Entry], data: list[Entry], mtime: int) -> Path:
    """Write an APK. Members are stored uncompressed, as ASUSTOR's tool does."""
    for entry in data:
        if _normalize(entry.path).split("/")[0] == "CONTROL":
            raise ApkError("CONTROL files belong in the control archive, not data")
    members = {
        "apkg-version": (APKG_FORMAT_VERSION + "\n").encode(),
        "control.tar.gz": build_tar_gz(control, mtime),
        "data.tar.gz": build_tar_gz(data, mtime),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_STORED) as zf:
        for name in APK_MEMBERS:
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.external_attr = (0o100644 << 16)
            info.create_system = 3  # Unix, so the mode above is honored
            zf.writestr(info, members[name])
    return path


def _read_tar(blob: bytes) -> dict[str, Member]:
    members: dict[str, Member] = {}
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as tar:
        for info in tar.getmembers():
            name = info.name
            while name.startswith("./"):
                name = name[2:]
            if name in ("", "."):
                name = "."
            if info.isfile():
                kind = "file"
                f = tar.extractfile(info)
                content = f.read() if f else b""
            elif info.isdir():
                kind, content = "dir", b""
            elif info.issym():
                kind, content = "symlink", b""
            else:
                kind, content = "other", b""
            members[name] = Member(
                name=name,
                mode=info.mode & 0o7777,
                uid=info.uid,
                gid=info.gid,
                uname=info.uname,
                gname=info.gname,
                kind=kind,
                data=content,
                link=info.linkname,
            )
    return members


def read_apk(path: Path) -> Apk:
    try:
        with zipfile.ZipFile(path) as zf:
            names = zf.namelist()
            missing = [n for n in APK_MEMBERS if n not in names]
            if missing:
                raise ApkError(f"{path.name}: missing {', '.join(missing)}")
            apk = Apk(
                zip_names=names,
                apkg_version=zf.read("apkg-version").decode("ascii", "replace").strip(),
            )
            apk.control = _read_tar(zf.read("control.tar.gz"))
            apk.data = _read_tar(zf.read("data.tar.gz"))
            return apk
    except zipfile.BadZipFile as e:
        raise ApkError(f"{path.name}: not a zip archive") from e


def png_size(blob: bytes) -> tuple[int, int] | None:
    if len(blob) < 24 or blob[:8] != b"\x89PNG\r\n\x1a\n" or blob[12:16] != b"IHDR":
        return None
    return struct.unpack(">II", blob[16:24])


def elf_machine(blob: bytes) -> tuple[int, int] | None:
    """Return (e_machine, bits) for an ELF file, or None if it is not ELF."""
    if len(blob) < 20 or blob[:4] != b"\x7fELF":
        return None
    bits = {1: 32, 2: 64}.get(blob[4])
    endian = "<" if blob[5] == 1 else ">"
    (machine,) = struct.unpack(endian + "H", blob[18:20])
    return machine, bits


def validate_config(config: dict) -> list[str]:
    """Check config.json against the rules in the App Central developer guide."""
    errors: list[str] = []
    general = config.get("general")
    if not isinstance(general, dict):
        return ["config.json: missing 'general' section"]
    for key in REQUIRED_GENERAL_FIELDS:
        value = general.get(key)
        if not isinstance(value, str) or not value.strip():
            errors.append(f"config.json: general.{key} is missing or empty")
    package = general.get("package", "")
    if isinstance(package, str) and package and not PACKAGE_NAME_RE.match(package):
        errors.append(f"config.json: general.package {package!r} has characters outside [A-Za-z0-9+.-]")
    arch = general.get("architecture")
    if arch is not None and arch not in ALLOWED_ARCHITECTURES:
        errors.append(f"config.json: general.architecture {arch!r} is not one of {ALLOWED_ARCHITECTURES}")
    firmware = general.get("firmware", "")
    if isinstance(firmware, str) and firmware and not re.fullmatch(r"\d+(\.\d+){1,2}", firmware):
        errors.append(f"config.json: general.firmware {firmware!r} is not a version like 4.1.0")
    for key in ("depends", "conflicts"):
        if key in general and not isinstance(general[key], list):
            errors.append(f"config.json: general.{key} must be a list")
    for text in json.dumps(config).split('"'):
        if "@" in text and re.search(r"@[A-Z_]+@", text):
            errors.append(f"config.json: unreplaced template placeholder in {text!r}")

    desktop = config.get("adm-desktop")
    if desktop is not None:
        app = desktop.get("app", {})
        kind = app.get("type")
        if kind not in ("custom", "webserver", "internal", "external"):
            errors.append(f"config.json: adm-desktop.app.type {kind!r} is not valid")
        if kind == "custom":
            if app.get("protocol") not in ("http", "https"):
                errors.append("config.json: adm-desktop.app.protocol must be http or https")
            port = app.get("port")
            if not isinstance(port, int) or not 1 <= port <= 65535:
                errors.append("config.json: adm-desktop.app.port must be an integer port")
            if not isinstance(app.get("url"), str):
                errors.append("config.json: adm-desktop.app.url must be a string")
        privilege = desktop.get("privilege", {})
        if privilege.get("accessible", "administrators") not in ("administrators", "users"):
            errors.append("config.json: adm-desktop.privilege.accessible must be administrators or users")

    register = config.get("register", {})
    for port in register.get("port", []):
        if not isinstance(port, int) or not 1 <= port <= 65535:
            errors.append(f"config.json: register.port entry {port!r} is not an integer port")
    for target in register.get("symbolic-link", {}):
        if target not in SYMLINK_TARGET_DIRS:
            errors.append(f"config.json: register.symbolic-link target {target!r} is not allowed")
    priority = register.get("boot-priority", {})
    for key in ("start-order", "stop-order"):
        if key in priority and not (isinstance(priority[key], int) and 0 <= priority[key] <= 99):
            errors.append(f"config.json: register.boot-priority.{key} must be 0-99")
    return errors


def validate_apk(path: Path) -> list[str]:
    """Return a list of problems with an APK; an empty list means it looks installable."""
    try:
        apk = read_apk(path)
    except (ApkError, tarfile.TarError, OSError) as e:
        return [str(e)]
    errors: list[str] = []

    if apk.zip_names != list(APK_MEMBERS):
        errors.append(f"zip members are {apk.zip_names}, expected {list(APK_MEMBERS)}")
    if apk.apkg_version != APKG_FORMAT_VERSION:
        errors.append(f"apkg-version is {apk.apkg_version!r}, expected {APKG_FORMAT_VERSION!r}")

    for label, members in (("control", apk.control), ("data", apk.data)):
        for m in members.values():
            if m.uid != 0 or m.gid != 0:
                errors.append(f"{label}: {m.name} is owned by {m.uid}:{m.gid}, expected root")
            if m.name.startswith("/") or ".." in m.name.split("/"):
                errors.append(f"{label}: unsafe path {m.name}")
            if m.kind == "other":
                errors.append(f"{label}: {m.name} is not a regular file, directory or symlink")

    if "config.json" not in apk.control:
        errors.append("control: config.json is missing")
        return errors
    try:
        config = apk.config
    except json.JSONDecodeError as e:
        errors.append(f"control: config.json is not valid JSON: {e}")
        return errors
    errors += validate_config(config)

    icon = apk.control.get("icon.png")
    if icon is None:
        errors.append("control: icon.png is missing")
    elif png_size(icon.data) != ICON_SIZE:
        errors.append(f"control: icon.png must be a {ICON_SIZE[0]}x{ICON_SIZE[1]} PNG, got {png_size(icon.data)}")

    for name in HOOK_SCRIPTS:
        script = apk.control.get(name)
        if script is None:
            continue
        if script.mode != EXEC_MODE:
            errors.append(f"control: {name} has mode {oct(script.mode)}, expected 0o755")
        errors += _check_script(f"control: {name}", script.data)

    for name, m in apk.data.items():
        if name.split("/")[0] == "CONTROL":
            errors.append(f"data: {name} belongs in control.tar.gz")
        if m.kind == "file" and m.data.startswith(b"#!"):
            if not m.mode & 0o111:
                errors.append(f"data: script {name} is not executable")
            errors += _check_script(f"data: {name}", m.data)

    general = config.get("general", {})
    arch = general.get("architecture")
    expected = f"{general.get('package')}_{general.get('version')}_{arch}.apk"
    if path.name != expected:
        errors.append(f"file name is {path.name}, ADM convention is {expected}")

    if arch in ELF_MACHINES:
        for binary in ("bin/tailscale", "bin/tailscaled"):
            m = apk.data.get(binary)
            if m is None:
                errors.append(f"data: {binary} is missing")
                continue
            if not m.mode & 0o111:
                errors.append(f"data: {binary} is not executable")
            found = elf_machine(m.data)
            if found != ELF_MACHINES[arch]:
                errors.append(f"data: {binary} is ELF {found}, expected {ELF_MACHINES[arch]} for {arch}")

    # Every command ADM links into /usr/local must exist and be executable.
    for target, names in config.get("register", {}).get("symbolic-link", {}).items():
        for name in names:
            m = apk.data.get(f"{target.strip('/')}/{name}")
            if m is None or not m.mode & 0o111:
                errors.append(f"data: {target.strip('/')}/{name} (symbolic-link) is missing or not executable")
    return errors


def _check_script(label: str, blob: bytes) -> list[str]:
    errors = []
    if b"\r\n" in blob:
        errors.append(f"{label} has CRLF line endings; ADM's shell needs LF")
    if not blob.startswith(b"#!/bin/sh"):
        errors.append(f"{label} must start with #!/bin/sh (ADM has BusyBox sh, not bash)")
    return errors
