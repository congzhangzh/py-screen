#!/usr/bin/env python3
"""release/owners.py FILE...: no archive may name the person or machine that built it. A tar
records each file's owner by name; only root, no name, and GitHub's own build user may be there.
(A wheel or zip records none.) Exit 1 when another name is found, or no tar was given to check."""
from __future__ import annotations

import collections
import sys
import tarfile

NOBODY = {"", "root", "wheel", "runner", "staff"}     # runner/staff: GitHub's machines


def owners(path: str) -> collections.Counter[tuple[str, str]]:
    with tarfile.open(path) as tar:
        return collections.Counter((m.uname, m.gname) for m in tar)


def main(paths: list[str]) -> int:
    tars = [p for p in paths if p.endswith((".tar.gz", ".tgz", ".tar.xz", ".tar"))]
    bad = 0
    for path in tars:
        found = owners(path)
        named = [o for o in found if not NOBODY.issuperset(o)]
        bad += len(named)
        print("OWNER NAMED" if named else "ok", path, dict(found))
    if not tars:
        print("no tar to check")
    return 1 if bad or not tars else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
