"""No published archive names who built it: release/bundle.py leaves the owner out, and
release/owners.py stops a release that has one."""
import importlib.util
import tarfile
from pathlib import Path


def load(name):
    spec = importlib.util.spec_from_file_location(
        f"release_{name}", Path(__file__).parents[1] / "release" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def pack(tmp_path, name, filter):
    (tmp_path / "file").write_text("x", encoding="utf-8")
    with tarfile.open(tmp_path / name, "w:gz") as tar:
        tar.add(tmp_path / "file", arcname="file", filter=filter)
    return str(tmp_path / name)


def named(member):
    member.uname, member.gname = "alice", "users"
    return member


def test_a_bundle_records_no_owner(tmp_path):
    path = pack(tmp_path, "a.tar.gz", lambda m: load("bundle").no_owner(named(m)))
    with tarfile.open(path) as tar:
        assert [(m.uid, m.gid, m.uname, m.gname) for m in tar] == [(0, 0, "", "")]
    assert load("owners").main([path]) == 0


def test_an_archive_that_names_its_builder_stops_the_release(tmp_path):
    good = pack(tmp_path, "good.tar.gz", load("bundle").no_owner)
    assert load("owners").main([good, pack(tmp_path, "bad.tar.gz", named)]) == 1
    assert load("owners").main([str(tmp_path / "only.whl")]) == 1
