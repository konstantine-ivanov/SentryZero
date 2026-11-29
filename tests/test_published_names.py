"""The old product name must not appear in files that get published (contents or file names)."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
OLD_NAME = re.compile(r"(?<!sentry)zero[\W_]{0,2}" + "cctv", re.I)  # "sentryzero.cctv..." is a module path, not the old name
ALLOWED_FILES = {"src/sentryzero/migrate.py", "tests/test_migrate.py"}


def tracked_files(root: Path) -> list[str] | None:
    """Tracked paths (NUL-separated, so odd names stay exact); None when git can't say."""
    if shutil.which("git") is None:
        return None
    done = subprocess.run(["git", "ls-files", "-z"], cwd=root, capture_output=True)
    if done.returncode != 0:
        return None
    return [p.decode("utf-8", "replace") for p in done.stdout.split(b"\0") if p]


def find_offenders(root: Path, files: list[str]) -> list[str]:
    offenders = []
    for rel in files:
        if rel in ALLOWED_FILES:
            continue
        if OLD_NAME.search(rel):
            offenders.append(f"{rel} (file name)")
        path = root / rel
        if not path.is_file():
            continue
        try:
            data = path.read_bytes()
        except OSError:
            continue
        if b"\0" in data:  # a real binary
            continue
        text = data.decode("utf-8", errors="replace")
        for n, line in enumerate(text.splitlines(), 1):
            if OLD_NAME.search(line):
                offenders.append(f"{rel}:{n}")
    return offenders


def test_no_old_name_in_published_files():
    files = tracked_files(ROOT)
    if files is None:
        pytest.skip("not a git checkout, or git is not available")
    offenders = find_offenders(ROOT, files)
    assert not offenders, "old name still present:\n" + "\n".join(offenders)


def test_the_check_sees_every_kind_of_offender(tmp_path):
    if shutil.which("git") is None:
        pytest.skip("git is not available")
    old = "Zero" + " " + "CCTV"
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / "clean.txt").write_text("nothing here\n")
    (tmp_path / "text.txt").write_text(f"ok\nsee {old}\n")
    (tmp_path / "latin1.txt").write_bytes(b"caf\xe9 " + ("zero" + "cctv").encode())
    (tmp_path / "binary.bin").write_bytes(b"\0" + ("zero" + "cctv").encode())
    (tmp_path / ("zero" + "cctv-notes.txt")).write_text("x\n")
    (tmp_path / ("caf\u00e9-" + "zero_" + "cctv.txt")).write_text("x\n")
    (tmp_path / "docs" / "specs").mkdir(parents=True)
    (tmp_path / "docs" / "specs" / "a.md").write_text(old)
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    found = find_offenders(tmp_path, tracked_files(tmp_path))
    assert sorted(found) == sorted([
        "text.txt:2",
        "latin1.txt:1",
        "docs/specs/a.md:1",  # no folder is exempt: designs and plans stay in local/, never published
        "zero" + "cctv-notes.txt (file name)",
        "caf\u00e9-" + "zero_" + "cctv.txt (file name)",
    ])


def test_outside_a_git_checkout_the_files_are_unknown(tmp_path):
    if shutil.which("git") is None:
        pytest.skip("git is not available")
    assert tracked_files(tmp_path) is None
