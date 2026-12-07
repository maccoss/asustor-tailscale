#!/usr/bin/env python3
"""Show what is inside an ASUSTOR .apk and check it against the APKG 2.0 rules.

    python tools/inspect_apk.py dist/tailscale-adm_1.106.4.r01_x86-64.apk
    python tools/inspect_apk.py --show start-stop.sh some-other-app.apk

Works on any App Central package, which is handy for seeing how other apps
are put together. Exits non-zero if validation finds problems.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import apkg  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("apk", type=Path)
    parser.add_argument("--show", action="append", default=[], metavar="FILE",
                        help="print a control file (e.g. config.json, start-stop.sh)")
    args = parser.parse_args(argv)

    try:
        apk = apkg.read_apk(args.apk)
    except apkg.ApkError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1

    print(f"{args.apk.name}  (apkg-version {apk.apkg_version})")
    for label, members in (("control.tar.gz", apk.control), ("data.tar.gz", apk.data)):
        print(f"\n{label}")
        for m in sorted(members.values(), key=lambda m: m.name):
            extra = f" -> {m.link}" if m.link else ""
            print(f"  {oct(m.mode)[2:]:>4} {m.uid}:{m.gid} {len(m.data):>10} {m.name}{extra}")
    if "config.json" in apk.control:
        print("\nconfig.json general:")
        print(json.dumps(apk.config.get("general", {}), indent=2))
    for name in args.show:
        m = apk.control.get(name) or apk.data.get(name)
        print(f"\n===== {name}")
        print(m.data.decode("utf-8", "replace") if m else "(not found)")

    errors = apkg.validate_apk(args.apk)
    print()
    if errors:
        print("validation problems:")
        for e in errors:
            print(f"  - {e}")
        return 1
    print("validation: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
