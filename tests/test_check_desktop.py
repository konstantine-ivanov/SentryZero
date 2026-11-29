"""The launcher-entry checker (packaging/check_desktop.py) and the dev entry."""
import importlib.util
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location(
    "check_desktop", ROOT / "packaging" / "check_desktop.py")
check_desktop = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_desktop)


def _dev_entry() -> str:
    script = (ROOT / "packaging" / "dev" / "install-dev.sh").read_text(encoding="utf-8")
    m = re.search(
        r'cat > "\$APPLAUNCH/applications/sentryzero-dev\.desktop" <<EOF\n(.*?)\nEOF',
        script, re.S)
    assert m, "dev entry not found in install-dev.sh"
    return m.group(1).replace("$APPLAUNCH", "/usr/share/APPLaunch") + "\n"


def _change(old: str, new: str) -> str:
    text = _dev_entry()
    assert old in text
    return text.replace(old, new)


def test_dev_entry_is_fine():
    assert check_desktop.problems(_dev_entry()) == []


def test_dev_entry_fine_with_file_list():
    files = {"bin/sentryzero-dev", "share/images/sentryzero-dev.png"}
    assert check_desktop.problems(_dev_entry(), files) == []


def test_wrong_header():
    assert check_desktop.problems(_change("[Desktop Entry]", "[Desktop Item]"))


def test_name_missing():
    assert check_desktop.problems(_change("Name=SentryZero\n", ""))


def test_type_link():
    assert check_desktop.problems(_change("Type=Application", "Type=Link"))


def test_nodisplay():
    assert check_desktop.problems(_dev_entry() + "NoDisplay=true\n")


def test_hidden():
    assert check_desktop.problems(_dev_entry() + "Hidden=true\n")


def test_long_name():
    assert check_desktop.problems(_change("Name=SentryZero", "Name=" + "a" * 129))


def test_name_128_ok():
    assert check_desktop.problems(_change("Name=SentryZero", "Name=" + "a" * 128)) == []


def test_exec_shell_char():
    assert check_desktop.problems(_change(
        "Exec=/usr/share/APPLaunch/bin/sentryzero-dev", "Exec=/usr/bin/a;b"))


def test_exec_bare_name_not_allowed():
    assert check_desktop.problems(_change(
        "Exec=/usr/share/APPLaunch/bin/sentryzero-dev", "Exec=foo"))


def test_exec_bare_name_allowed():
    assert check_desktop.problems(_change(
        "Exec=/usr/share/APPLaunch/bin/sentryzero-dev", "Exec=python3")) == []


def test_terminal_true():
    assert check_desktop.problems(_change("Terminal=false", "Terminal=true"))


def test_terminal_missing():
    assert check_desktop.problems(_change("Terminal=false\n", ""))


def test_icon_wrong_place():
    assert check_desktop.problems(_change(
        "Icon=share/images/sentryzero-dev.png", "Icon=images/x.png"))


def test_control_character():
    assert check_desktop.problems(_change("Name=SentryZero", "Name=Sentry\x07Zero"))


def test_missing_exec_file():
    files = {"share/images/sentryzero-dev.png"}
    assert check_desktop.problems(_dev_entry(), files)


def test_missing_icon_file():
    files = {"bin/sentryzero-dev"}
    assert check_desktop.problems(_dev_entry(), files)


def test_script_exit_codes(tmp_path):
    good = tmp_path / "good.desktop"
    good.write_text(_dev_entry(), encoding="utf-8")
    bad = tmp_path / "bad.desktop"
    bad.write_text(_change("Terminal=false", "Terminal=true"), encoding="utf-8")
    script = str(ROOT / "packaging" / "check_desktop.py")
    ok = subprocess.run([sys.executable, script, str(good)], capture_output=True, text=True)
    assert ok.returncode == 0
    no = subprocess.run([sys.executable, script, str(bad)], capture_output=True, text=True)
    assert no.returncode == 1 and "Terminal" in no.stdout


def test_exec_outside_applaunch_is_accepted_with_file_list():
    text = _change("Exec=/usr/share/APPLaunch/bin/sentryzero-dev", "Exec=/usr/bin/sentryzero")
    assert check_desktop.problems(text, {"share/images/sentryzero-dev.png"}) == []


def test_exec_with_arguments_is_flagged():
    text = _change("Exec=/usr/share/APPLaunch/bin/sentryzero-dev",
                   "Exec=/usr/share/APPLaunch/bin/sentryzero-dev app")
    assert ("Exec has arguments. With Terminal=false the launcher doesn't split them: "
            "point Exec at a starter script.") in check_desktop.problems(text)


def _package(tmp_path, with_starter=True):
    base = tmp_path / "usr" / "share" / "APPLaunch"
    (base / "applications").mkdir(parents=True)
    (base / "bin").mkdir()
    (base / "share" / "images").mkdir(parents=True)
    (base / "applications" / "sentryzero.desktop").write_text(
        _dev_entry().replace("sentryzero-dev", "sentryzero"), encoding="utf-8")
    (base / "share" / "images" / "sentryzero.png").write_bytes(b"png")
    if with_starter:
        starter = base / "bin" / "sentryzero"
        starter.write_text("#!/bin/sh\n", encoding="utf-8")
        starter.chmod(0o755)
    return tmp_path


def test_root_checks_every_launcher_entry(tmp_path):
    assert check_desktop.check_root(_package(tmp_path)) == []


def test_root_without_entry_is_a_problem(tmp_path):
    assert check_desktop.check_root(tmp_path) == [
        "No launcher entry in usr/share/APPLaunch/applications/."]


def test_root_flags_a_missing_exec_file(tmp_path):
    found = check_desktop.check_root(_package(tmp_path, with_starter=False))
    assert found == ["sentryzero.desktop: The Exec file is not in the package."]


@pytest.mark.skipif(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
                    reason="needs Unix file modes, checked as a normal user")
def test_root_flags_an_exec_file_that_is_not_executable(tmp_path):
    root = _package(tmp_path)
    (root / "usr" / "share" / "APPLaunch" / "bin" / "sentryzero").chmod(0o644)
    assert check_desktop.check_root(root) == [
        "sentryzero.desktop: The Exec file is not executable."]


def test_cli_root_exit_codes(tmp_path):
    script = str(ROOT / "packaging" / "check_desktop.py")
    good = _package(tmp_path / "good")
    ok = subprocess.run([sys.executable, script, "--root", str(good)],
                        capture_output=True, text=True)
    assert ok.returncode == 0
    bad = subprocess.run([sys.executable, script, "--root", str(tmp_path / "empty")],
                         capture_output=True, text=True)
    assert bad.returncode == 1 and "No launcher entry" in bad.stdout
    wrong = subprocess.run([sys.executable, script], capture_output=True, text=True)
    assert wrong.returncode == 2
