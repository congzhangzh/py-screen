"""release/gate.py: which jobs a release may go on without. The job lists have the shape
GitHub's API gave for real runs: a Mac it had no machine for is `cancelled`, with no runner
and no steps."""
import importlib.util
import json
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "release_gate", Path(__file__).parents[1] / "release" / "gate.py")
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)


def job(name, end="success", steps=("success", "success"), runner="GitHub Actions 1"):
    return {"name": name, "status": "completed", "conclusion": end, "runner_name": runner,
            "steps": [{"name": f"step {i}", "conclusion": c} for i, c in enumerate(steps)]}


def no_machine(name):
    return job(name, "cancelled", (), "")


def test_a_missing_mac_is_left_out_and_named():
    jobs = [job("wheels (ubuntu-latest, x86_64)"), job("wheels (ubuntu-latest, riscv64)"),
            job("wheels (macos-15-intel, x86_64)"), no_machine("wheels (macos-15, arm64)")]
    ok, passed, missing, _ = gate.gate(jobs, ["wheels"])
    assert ok and passed == ["ubuntu-latest", "macos-15-intel"]
    assert missing == ["wheels (macos-15, arm64)"]
    assert "macOS Apple Silicon" in gate.note(missing[0])


def test_a_mac_that_ran_and_failed_stops_the_release():
    jobs = [job("ci / test (ubuntu-latest)"),
            job("ci / test (macos-latest)", "failure", ("success", "failure", "skipped"))]
    assert not gate.gate(jobs, ["test"])[0]
    # cancelled halfway, after a failed step or on a machine that ran: no missing machine
    jobs[1] = job("ci / test (macos-latest)", "cancelled", ("failure", "cancelled"))
    assert not gate.gate(jobs, ["test"])[0]
    jobs[1] = job("ci / test (macos-latest)", "cancelled", ("success", "cancelled"))
    assert not gate.gate(jobs, ["test"])[0]


def test_only_a_mac_or_riscv64_may_be_missing():
    assert not gate.gate([no_machine("test (windows-latest)")], ["test"])[0]
    slow = job("wheels (ubuntu-latest, riscv64)", "cancelled", ("success", "cancelled"))
    ok, passed, missing, _ = gate.gate([job("wheels (ubuntu-latest, x86_64)"), slow], ["wheels"])
    assert ok and passed == ["ubuntu-latest"] and "Linux riscv64" in gate.note(missing[0])
    broken = job("wheels (ubuntu-latest, riscv64)", "failure", ("success", "failure"))
    assert not gate.gate([broken], ["wheels"])[0]


def test_no_such_job_or_an_unfinished_one_is_no_pass():
    assert not gate.gate([job("gate-wheels")], ["wheels"])[0]
    running = {"name": "bench", "status": "in_progress", "conclusion": None, "steps": []}
    assert not gate.gate([running], ["bench"])[0]


def test_its_outputs_are_the_next_matrix_and_the_notes(tmp_path, monkeypatch):
    jobs, out = tmp_path / "jobs.json", tmp_path / "out"
    jobs.write_text(json.dumps({"jobs": [job("smoke (ubuntu-latest)"),
                                         no_machine("bundle (macos-15)")]}), encoding="utf-8")
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    assert gate.main(["--jobs", str(jobs), "smoke", "bundle"]) == 0
    assert out.read_text(encoding="utf-8") == (
        'os=["ubuntu-latest"]\nnote<<EOF_NOTE\n'
        "- no ready-to-use archive for macOS Apple Silicon\nEOF_NOTE\n")


def test_a_skipped_job_is_no_pass():
    """When the tests fail, GitHub skips the jobs behind them. A gate that took those for
    passed would let the release go on after a failed test."""
    for name in ("wheels", "wheels (macos-15, arm64)", "wheels (ubuntu-latest, x86_64)"):
        assert not gate.gate([job("wheels (windows-latest, AMD64)"),
                              job(name, "skipped", (), None)], ["wheels"])[0]


def test_a_missing_mac_hides_no_other_failure():
    mac = no_machine("wheels (macos-15, arm64)")
    for other in (no_machine("wheels (windows-11-arm, ARM64)"),
                  job("wheels (ubuntu-latest, x86_64)", "failure", ("success", "failure"))):
        assert not gate.gate([mac, other], ["wheels"])[0]
    assert not gate.gate([], ["wheels"])[0]
