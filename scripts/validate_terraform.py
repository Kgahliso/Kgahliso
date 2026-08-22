#!/usr/bin/env python3
"""Cheap Terraform sanity check for CI, where the terraform CLI may not be present.

Parses every .tf file and confirms that each `aws_*.<name>` reference points at
a resource or data block that actually exists. It is not a substitute for
`terraform validate` — it does not know provider schemas — but it catches the
mistake that actually happens: a target group, log group or security group
referenced from one file and never defined in another.
"""

from __future__ import annotations

import glob
import re
import sys
from pathlib import Path

import hcl2

REF = re.compile(r"\b(aws_[a-z0-9_]+)\.([a-z0-9_]+)\.")


def _unquote(value: str) -> str:
    return value.strip('"')


def collect(directory: Path) -> tuple[set[str], set[str]]:
    defined: set[str] = set()
    for path in sorted(directory.glob("*.tf")):
        with path.open() as fh:
            parsed = hcl2.load(fh)
        for kind in ("resource", "data"):
            for block in parsed.get(kind, []):
                for rtype, bodies in block.items():
                    for rname in bodies:
                        defined.add(f"{_unquote(rtype)}.{_unquote(rname)}")

    referenced: set[str] = set()
    for path in directory.glob("*.tf"):
        for match in REF.finditer(path.read_text()):
            referenced.add(f"{match.group(1)}.{match.group(2)}")
    return defined, referenced


def main() -> int:
    directory = Path(sys.argv[1] if len(sys.argv) > 1 else "infra/terraform")
    if not directory.exists():
        print(f"no such directory: {directory}")
        return 1

    try:
        defined, referenced = collect(directory)
    except Exception as exc:
        print(f"HCL parse failed: {exc}")
        return 1

    print(f"parsed {len(glob.glob(str(directory / '*.tf')))} files, {len(defined)} blocks defined")

    missing = sorted(referenced - defined)
    if missing:
        print("\nreferences with no matching block:")
        for ref in missing:
            print(f"  - {ref}")
        return 1

    print(f"all {len(referenced)} internal references resolve")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
