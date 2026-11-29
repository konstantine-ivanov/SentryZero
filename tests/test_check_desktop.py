"""The launcher-entry checker (packaging/check_desktop.py) and the dev entry."""
import importlib.util
import re
import subprocess
import sys
from pathlib import Path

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
