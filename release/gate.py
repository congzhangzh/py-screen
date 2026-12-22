#!/usr/bin/env python3
"""May this run go on? Every job must have passed, but for a machine that is optional: a Mac
GitHub had none of, or an emulated riscv64 build that ran out of time. Those are named, their
files are left out, and the next release brings them. A job that ran and failed always stops
the release, on every system: that is why `continue-on-error` alone won't do, which hides it.

    release/gate.py [--jobs FILE] JOB...      judge this run's jobs of these names

It reads the run's jobs from GitHub ($GITHUB_REPOSITORY, $GITHUB_RUN_ID, through gh), or from
FILE, exits 1 when the run must stop, and writes to $GITHUB_OUTPUT:
    os     a JSON list: the runner images whose job passed (the next matrix)
    note   Markdown lines for the release notes: what is missing, in the user's words"""
from __future__ import annotations

import json
import os
import subprocess
import sys

OK, MISSING, FAILED = "ok", "missing", "failed"


def judge(job: dict) -> tuple[str, str]:
    """(OK | MISSING | FAILED, why) of one job as GitHub's API gives it."""
    name, end, steps = job["name"], job.get("conclusion"), job.get("steps") or []
    if end == "success":
        return OK, end
    if bad := [s["name"] for s in steps if s.get("conclusion") == "failure"]:
        return FAILED, f"failed at: {bad[0]}"
    if job.get("status") != "completed":
        return FAILED, f"not finished: {job.get('status')}"
    if "macos" in name and end == "cancelled" and not steps and not job.get("runner_name"):
        return MISSING, "GitHub had no machine"
    if "riscv64" in name and end in ("cancelled", "timed_out"):
        return MISSING, "the emulated build ran out of time"
    return FAILED, str(end)     # skipped too: what it waited for failed, so nothing passed


def split(name: str) -> tuple[str, list[str]]:
    """"ci / wheels (macos-15, arm64)" -> ("wheels", ["macos-15", "arm64"]): a reusable
    workflow's jobs carry their caller's name in front."""
    job, _, matrix = name.rpartition(" / ")[2].partition(" (")
    return job, [v.strip() for v in matrix.rstrip(")").split(",") if v.strip()]


def gate(jobs: list[dict], wanted: list[str]) -> tuple[bool, list[str], list[str], list[str]]:
    """(may go on, the runner images that passed, the missing jobs' names, a report).
    A wanted name with no job at all is a no."""
    ok, passed, missing, report, seen = True, [], [], [], set()
    for job in jobs:
        kind, matrix = split(job["name"])
        if kind not in wanted:
            continue
        seen.add(kind)
        what, why = judge(job)
        report.append(f"{what:8} {job['name']}: {why}")
        if what == MISSING:
            missing.append(job["name"])
        elif what == OK and matrix and matrix[0] not in passed:
            passed.append(matrix[0])
        ok = ok and what != FAILED
    for kind in wanted:
        if kind not in seen:
            ok = False
            report.append(f"{FAILED:8} no job named {kind}")
    return ok, passed, missing, report


SYSTEMS = {"macos-latest": "macOS", "macos-15": "macOS Apple Silicon",
           "macos-15-intel": "macOS Intel"}


def note(name: str) -> str:
    """One missing job as a line of the release notes."""
    kind, matrix = split(name)
    system = "Linux riscv64" if "riscv64" in matrix else SYSTEMS.get(matrix[0], matrix[0])
    return {
        "test": f"- the test suite did not run on {system}",
        "wheels": f"- no files for {system}: `uv tool install` builds pys from the source "
                  "package there (without a C compiler: on the slower pyte engine)",
        "smoke": f"- the wheel for {system} was built, but not installed and tried",
        "bundle": f"- no ready-to-use archive for {system}",
    }.get(kind, f"- {name}")


def main(argv: list[str]) -> int:
    if argv[:1] == ["--jobs"]:
        with open(argv[1], encoding="utf-8") as f:
            jobs, argv = json.load(f)["jobs"], argv[2:]
    else:
        run = f"repos/{os.environ['GITHUB_REPOSITORY']}/actions/runs/{os.environ['GITHUB_RUN_ID']}"
        out = subprocess.run(["gh", "api", "--paginate", f"{run}/jobs?filter=latest&per_page=100",
                              "--jq", ".jobs[]"], check=True, stdout=subprocess.PIPE,
                             encoding="utf-8").stdout
        jobs = [json.loads(line) for line in out.splitlines() if line]
    ok, passed, missing, report = gate(jobs, argv)
    print("\n".join(report))
    for name in missing:
        print(f"::warning::{name}: no result, going on without it")
    if path := os.environ.get("GITHUB_OUTPUT"):
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"os={json.dumps(passed)}\nnote<<EOF_NOTE\n")
            f.writelines(note(name) + "\n" for name in missing)
            f.write("EOF_NOTE\n")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
