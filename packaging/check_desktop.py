"""Check a launcher entry (.desktop file) against the CardputerZero launcher's rules.

    python packaging/check_desktop.py FILE
    python packaging/check_desktop.py --root DIR

--root checks every launcher entry in a staged package tree. Prints one line per problem and exits 1 if there are any. Standard library only.
"""
import os
import re
import sys
from pathlib import Path

BARE_COMMANDS = {"bash", "sh", "python3", "vim", "vi", "nano"}
EXEC_FORBIDDEN = set("|&;<>`$") | {chr(92), chr(10)}  # ... plus backslash and new line
ICON_RE = re.compile(r"^share/images/[^/]+\.png$")
CONTROL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def _size(value: str) -> int:
    return len(value.encode("utf-8"))


def problems(text: str, applaunch_files: set[str] | None = None) -> list[str]:
    """Return one plain-English line per broken rule; empty means the entry is fine.

    applaunch_files holds paths relative to /usr/share/APPLaunch.
    """
    found: list[str] = []
    if CONTROL_RE.search(text):
        found.append("The entry contains control characters.")

    lines = text.splitlines()
    content = [ln for ln in lines if ln.strip() and not ln.lstrip().startswith("#")]
    if not content or content[0] != "[Desktop Entry]":
        found.append("The first line must be exactly [Desktop Entry].")

    fields: dict[str, str] = {}
    in_entry = False
    for ln in content:
        if ln.startswith("["):
            in_entry = ln == "[Desktop Entry]"
            continue
        if in_entry and "=" in ln:
            key, _, value = ln.partition("=")
            fields.setdefault(key.strip(), value.strip())

    name, exe, icon = fields.get("Name"), fields.get("Exec"), fields.get("Icon")
    if not name:
        found.append("Name is missing.")
    elif _size(name) > 128:
        found.append("Name is longer than 128 bytes.")
    if not exe:
        found.append("Exec is missing.")
    if fields.get("Type", "Application") != "Application":
        found.append("Type must be Application.")
    for key in ("Hidden", "NoDisplay"):
        if fields.get(key, "").lower() == "true":
            found.append(f"{key}=true hides the app from the launcher.")
    if fields.get("Terminal") != "false":
        found.append("Terminal=false is required.")

    if exe:
        if _size(exe) > 512:
            found.append("Exec is longer than 512 bytes.")
        if any(c.isspace() for c in exe):
            found.append("Exec has arguments. With Terminal=false the launcher doesn't "
                         "split them: point Exec at a starter script.")
        if any(c in EXEC_FORBIDDEN for c in exe):
            found.append("Exec has a shell character (| & ; < > ` $ backslash or a new line).")
        elif not exe.startswith("/") and exe not in BARE_COMMANDS:
            found.append("Exec must be an absolute path or one of "
                         + ", ".join(sorted(BARE_COMMANDS)) + ".")
    if icon:
        if _size(icon) > 512:
            found.append("Icon is longer than 512 bytes.")
        if not ICON_RE.match(icon):
            found.append("Icon must look like share/images/<name>.png.")
    else:
        found.append("Icon is missing.")

    if applaunch_files is not None:
        prefix = "/usr/share/APPLaunch/"
        if exe and exe.startswith(prefix) and exe[len(prefix):] not in applaunch_files:
            found.append("The Exec file is not in the package.")
        if icon and icon not in applaunch_files:
            found.append("The Icon file is not in the package.")
    return found


APPLAUNCH = "/usr/share/APPLaunch/"
ENTRY_DIR = "usr/share/APPLaunch/applications"


def check_root(root: Path) -> list[str]:
    """Check every launcher entry in a staged package tree; empty means all fine."""
    root = Path(root)
    entries = sorted((root / ENTRY_DIR).glob("*.desktop"))
    if not entries:
        return [f"No launcher entry in {ENTRY_DIR}/."]
    base = root / "usr" / "share" / "APPLaunch"
    files = {p.relative_to(base).as_posix() for p in base.rglob("*") if p.is_file()}
    found: list[str] = []
    for entry in entries:
        text = entry.read_text(encoding="utf-8")
        issues = problems(text, files)
        m = re.search(r"^Exec=(\S+)$", text, re.M)
        if m and m.group(1).startswith(APPLAUNCH) and os.name != "nt":
            target = base / m.group(1)[len(APPLAUNCH):]
            if target.is_file() and not os.access(target, os.X_OK):
                issues.append("The Exec file is not executable.")
        found += [f"{entry.name}: {issue}" for issue in issues]
    return found


def main(argv: list[str]) -> int:
    if len(argv) == 3 and argv[1] == "--root":
        issues = check_root(Path(argv[2]))
    elif len(argv) == 2 and argv[1] != "--root":
        with open(argv[1], encoding="utf-8") as fh:
            issues = problems(fh.read())
    else:
        print("usage: python check_desktop.py FILE | --root DIR")
        return 2
    for issue in issues:
        print(issue)
    return 1 if issues else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
