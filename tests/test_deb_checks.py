"""The Store-rule checks (packaging/deb_checks.py), the listing and the Store icon."""
import copy
import importlib.util
import json
import os
import re
import struct
import zlib
from pathlib import Path

import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location(
    "deb_checks", ROOT / "packaging" / "deb_checks.py")
deb_checks = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(deb_checks)

CONTROL = {"Package": "sentryzero", "Version": "0.6.0", "Architecture": "arm64",
           "Maintainer": "Someone <someone@users.noreply.github.com>"}


def _elf(machine: int) -> bytes:
    head = b"\x7fELF" + bytes([2, 1, 1, 0]) + bytes(8) + struct.pack("<HH", 3, machine)
    return head + bytes(40)


def _tree(tmp_path: Path) -> Path:
    base = tmp_path / "usr" / "share" / "APPLaunch"
    (base / "applications").mkdir(parents=True)
    (base / "bin").mkdir()
    (base / "share" / "images").mkdir(parents=True)
    (base / "applications" / "sentryzero.desktop").write_text(
        "[Desktop Entry]\nName=SentryZero\n"
        "Exec=/usr/share/APPLaunch/bin/sentryzero\n"
        "Icon=share/images/sentryzero.png\nTerminal=false\nType=Application\n",
        encoding="utf-8")
    (base / "share" / "images" / "sentryzero.png").write_bytes(b"png")
    starter = base / "bin" / "sentryzero"
    starter.write_text("#!/bin/sh\n", encoding="utf-8")
    starter.chmod(0o755)
    lib = tmp_path / "usr" / "lib" / "sentryzero" / "cv2"
    lib.mkdir(parents=True)
    (lib / "native.so").write_bytes(_elf(183))
    docs = tmp_path / "usr" / "share" / "doc" / "sentryzero"
    docs.mkdir(parents=True)
    (docs / "LICENSE").write_text("MIT", encoding="utf-8")
    (docs / "THIRD_PARTY_NOTICES.md").write_text("notices", encoding="utf-8")
    (tmp_path / "DEBIAN").mkdir()
    (tmp_path / "DEBIAN" / "control").write_text("Package: sentryzero\n", encoding="utf-8")
    return tmp_path


def _png(path: Path, size: int | tuple[int, int]):
    size = (size, size) if isinstance(size, int) else size
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGBA", size).save(path)


def _listing() -> dict:
    return {"package_name": "sentryzero", "store": {
        "summary": "Records motion and alerts you",
        "categories": ["Media", "AI"],
        "screenshots": ["store/screenshots/1.png", "store/screenshots/2.png"],
        "icon": "store/icon.png",
        "license": "MIT",
        "source_repo": "https://github.com/someone/SentryZero",
        "author": {"display_name": "Someone"},
        "share_code": "SNTR",
        "permissions": {k: False for k in deb_checks.PERMISSIONS},
    }}


@pytest.fixture
def listing_base(tmp_path):
    _png(tmp_path / "store" / "icon.png", 256)
    _png(tmp_path / "store" / "screenshots" / "1.png", (320, 170))
    _png(tmp_path / "store" / "screenshots" / "2.png", (320, 170))
    return tmp_path


def _store_problems(listing_base, **changes):
    listing = copy.deepcopy(_listing())
    listing["store"].update(changes)
    return deb_checks.listing_problems(listing, listing_base, release=False)


# ---- the listing ----

def test_good_listing_has_no_problems(listing_base):
    assert deb_checks.listing_problems(_listing(), listing_base, release=True) == []


def test_empty_summary(listing_base):
    assert _store_problems(listing_base, summary="") == ["The summary is empty."]


def test_too_long_summary(listing_base):
    assert _store_problems(listing_base, summary="x" * 81) == [
        "The summary is 81 characters; the limit is 80."]


def test_three_categories(listing_base):
    assert _store_problems(listing_base, categories=["Media", "AI", "Games"]) == [
        "Categories: choose 1 or 2."]


def test_unknown_category(listing_base):
    assert _store_problems(listing_base, categories=["Media", "Cameras"]) == [
        'Category "Cameras" is not one of the Store categories.']


def test_share_code_of_five_characters(listing_base):
    assert _store_problems(listing_base, share_code="SNTR1") == [
        "The share code must be exactly 4 letters or digits."]


def test_missing_permission_key(listing_base):
    perms = {k: False for k in deb_checks.PERMISSIONS}
    del perms["imu"]
    assert _store_problems(listing_base, permissions=perms) == [
        "Permissions must be exactly: " + ", ".join(deb_checks.PERMISSIONS) + "."]


def test_permission_that_is_not_a_boolean(listing_base):
    perms = {k: False for k in deb_checks.PERMISSIONS}
    perms["camera"] = "yes"
    assert _store_problems(listing_base, permissions=perms) == [
        "Every permission must be true or false."]


def test_small_icon(listing_base):
    _png(listing_base / "store" / "icon.png", 100)
    assert _store_problems(listing_base) == [
        "The icon store/icon.png is 100x100; it must be square, 128 to 512 px."]


def test_wrong_size_screenshot(listing_base):
    _png(listing_base / "store" / "screenshots" / "2.png", (640, 340))
    assert _store_problems(listing_base) == [
        "Screenshot store/screenshots/2.png is 640x340; it must be 320x170."]


def test_missing_screenshot_file(listing_base):
    assert _store_problems(listing_base, screenshots=["store/screenshots/9.png"]) == [
        "Screenshot store/screenshots/9.png does not exist."]


def test_no_screenshots(listing_base):
    assert _store_problems(listing_base, screenshots=[]) == [
        "Screenshots: need 1 to 6, found 0."]


def test_duplicate_screenshot_names(listing_base):
    _png(listing_base / "other" / "1.png", (320, 170))
    assert _store_problems(
        listing_base, screenshots=["store/screenshots/1.png", "other/1.png"]) == [
        "Screenshot file name 1.png is used more than once."]


def test_source_repo_must_be_https(listing_base):
    assert _store_problems(listing_base, source_repo="http://example.org/x") == [
        "The source repo must be an https:// address."]


def test_release_refuses_every_placeholder(listing_base):
    for placeholder in deb_checks.PLACEHOLDERS:
        listing = copy.deepcopy(_listing())
        if placeholder in deb_checks.IDENTITY_PLACEHOLDERS:
            listing["store"]["author"]["display_name"] = placeholder
        else:
            listing["store"]["description"] = f"before {placeholder} after"
        found = deb_checks.listing_problems(listing, listing_base, release=True)
        assert f'The placeholder "{placeholder}" is still there.' in found
        assert deb_checks.listing_problems(listing, listing_base, release=False) == []


def test_m5stack_in_the_summary_is_fine(listing_base):
    listing = copy.deepcopy(_listing())
    listing["store"]["summary"] = "Security camera for the M5Stack CardputerZero"
    listing["store"]["description"] = "Made for the M5Stack CardputerZero. Your Name stays yours."
    assert deb_checks.listing_problems(listing, listing_base, release=True) == []


@pytest.mark.parametrize("author", ["M5Stack", "Your Name"])
def test_m5stack_or_your_name_as_the_author_is_refused(listing_base, author):
    listing = copy.deepcopy(_listing())
    listing["store"]["author"]["display_name"] = author
    assert deb_checks.listing_problems(listing, listing_base, release=True) == [
        f'The placeholder "{author}" is still there.']


def test_identity_placeholders_count_only_in_identity_fields():
    assert deb_checks.placeholder_problems(
        ["Security camera for the M5Stack CardputerZero"],
        identity=["Your Name <someone@users.noreply.github.com>"]) == [
        'The placeholder "Your Name" is still there.']
    assert deb_checks.placeholder_problems(["TODO"], identity=["MAINTAINER"]) == [
        'The placeholder "MAINTAINER" is still there.', 'The placeholder "TODO" is still there.']


def test_the_real_listing_passes_in_a_test_build():
    listing = json.loads((ROOT / "app-builder.json").read_text(encoding="utf-8"))
    for release in (False, True):
        found = deb_checks.listing_problems(listing, ROOT, release=release)
        assert found == []
    assert listing["package_name"] == "sentryzero"
    assert listing["store"]["share_code"] == "SNTR"
    assert listing["store"]["categories"] == ["Media", "AI"]
    assert "maintainer" not in json.dumps(listing).lower()


def test_the_real_listing_is_release_ready_but_for_screenshots():
    listing = json.loads((ROOT / "app-builder.json").read_text(encoding="utf-8"))
    name = listing["store"]["author"]["display_name"]
    assert deb_checks.placeholder_problems(deb_checks._strings(listing), identity=[name]) == []
    text = (ROOT / "packaging" / "build_deb.py").read_text(encoding="utf-8")
    maintainer = re.search(r'^MAINTAINER = "([^"]+)"', text, re.M).group(1)
    assert deb_checks.placeholder_problems([], identity=[maintainer]) == []
    summary = listing["store"]["summary"]
    assert len(summary) <= 80
    assert summary.lower().find("motion detection") in range(0, 21)
    assert 0 <= summary.lower().find("notification") <= 45
    assert listing["description"] == summary


def test_store_icon_is_the_logo_at_256():
    icon = Image.open(ROOT / "store" / "icon.png")
    assert icon.mode == "RGBA" and icon.size == (256, 256)
    assert icon.getpixel((0, 0))[3] == 0
    r, g, b, a = icon.getpixel((41, 41))
    assert a == 255
    assert all(abs(x - y) <= 8 for x, y in zip((r, g, b), (240, 136, 62)))


def test_png_size_reads_the_header(tmp_path):
    _png(tmp_path / "a.png", (7, 9))
    assert deb_checks.png_size(tmp_path / "a.png") == (7, 9)
    (tmp_path / "b.png").write_bytes(b"nope")
    with pytest.raises(ValueError):
        deb_checks.png_size(tmp_path / "b.png")


# ---- the package ----

def test_good_tree_has_no_problems(tmp_path):
    assert deb_checks.package_problems(_tree(tmp_path), CONTROL) == []


@pytest.mark.parametrize("key", ["Package", "Version", "Architecture", "Maintainer"])
def test_missing_control_field(tmp_path, key):
    control = {k: v for k, v in CONTROL.items() if k != key}
    assert f"The control file has no {key}." in deb_checks.package_problems(
        _tree(tmp_path), control)


def test_wrong_architecture(tmp_path):
    found = deb_checks.package_problems(_tree(tmp_path), {**CONTROL, "Architecture": "amd64"})
    assert found == ["Architecture is amd64; it must be arm64."]


def test_path_in_usr_local(tmp_path):
    tree = _tree(tmp_path)
    (tree / "usr" / "local" / "bin").mkdir(parents=True)
    (tree / "usr" / "local" / "bin" / "x").write_text("x", encoding="utf-8")
    found = deb_checks.package_problems(tree, CONTROL)
    assert any(p.startswith("usr/local/bin/x is outside the allowed folders") for p in found)


def test_x86_elf(tmp_path):
    tree = _tree(tmp_path)
    (tree / "usr" / "lib" / "sentryzero" / "cv2" / "native.so").write_bytes(_elf(62))
    assert deb_checks.package_problems(tree, CONTROL) == [
        "usr/lib/sentryzero/cv2/native.so is a program for the wrong processor "
        "(e_machine 62); it must be aarch64 (183)."]


def test_file_over_50_mb(tmp_path):
    tree = _tree(tmp_path)
    with open(tree / "usr" / "lib" / "sentryzero" / "big.bin", "wb") as fh:
        fh.truncate(51 * 1024 * 1024)
    assert deb_checks.package_problems(tree, CONTROL) == [
        "usr/lib/sentryzero/big.bin is over 50 MB."]


def test_limits_are_in_decimal_megabytes(tmp_path):
    assert (deb_checks.MAX_FILE, deb_checks.MAX_DEB) == (50_000_000, 80_000_000)
    tree = _tree(tmp_path / "tree")
    with open(tree / "usr" / "lib" / "sentryzero" / "big.bin", "wb") as fh:
        fh.truncate(50_000_001)  # under 50 MiB, over 50 MB
    assert deb_checks.package_problems(tree, CONTROL) == [
        "usr/lib/sentryzero/big.bin is over 50 MB."]
    (tree / "usr" / "lib" / "sentryzero" / "big.bin").unlink()
    deb = tmp_path / "sentryzero_0.6.0_arm64.deb"
    with open(deb, "wb") as fh:
        fh.truncate(80_000_000)  # under 80 MiB
    assert deb_checks.package_problems(tree, CONTROL, deb) == ["The .deb is 80 MB or more."]


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs named pipes")
def test_a_named_pipe_does_not_block_the_checks(tmp_path):
    tree = _tree(tmp_path)
    os.mkfifo(tree / "usr" / "lib" / "sentryzero" / "pipe")
    assert deb_checks.package_problems(tree, CONTROL) == []


def test_symlink_leaving_the_package(tmp_path):
    tree = _tree(tmp_path)
    try:
        os.symlink("/usr/bin/python3", tree / "usr" / "lib" / "sentryzero" / "python")
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not allowed here")
    assert deb_checks.package_problems(tree, CONTROL) == [
        "usr/lib/sentryzero/python is a symlink that leaves the package."]


def test_relative_symlink_inside_the_package_is_fine(tmp_path):
    tree = _tree(tmp_path)
    try:
        os.symlink("cv2/native.so", tree / "usr" / "lib" / "sentryzero" / "link.so")
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not allowed here")
    assert deb_checks.package_problems(tree, CONTROL) == []


def test_relative_symlink_climbing_out(tmp_path):
    tree = _tree(tmp_path)
    try:
        os.symlink("../../../../../etc", tree / "usr" / "lib" / "sentryzero" / "etc")
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not allowed here")
    assert deb_checks.package_problems(tree, CONTROL) == [
        "usr/lib/sentryzero/etc is a symlink that leaves the package."]


def test_maintainer_script(tmp_path):
    tree = _tree(tmp_path)
    (tree / "DEBIAN" / "postinst").write_text("#!/bin/sh\n", encoding="utf-8")
    assert deb_checks.package_problems(tree, CONTROL) == [
        "DEBIAN/postinst is not allowed: the package has no maintainer scripts."]


def test_md5sums_is_allowed(tmp_path):
    tree = _tree(tmp_path)
    (tree / "DEBIAN" / "md5sums").write_text("", encoding="utf-8")
    assert deb_checks.package_problems(tree, CONTROL) == []


def test_missing_licences(tmp_path):
    tree = _tree(tmp_path)
    docs = tree / "usr" / "share" / "doc" / "sentryzero"
    (docs / "LICENSE").unlink()
    (docs / "THIRD_PARTY_NOTICES.md").unlink()
    assert deb_checks.package_problems(tree, CONTROL) == [
        "usr/share/doc/sentryzero/LICENSE is missing.",
        "usr/share/doc/sentryzero/THIRD_PARTY_NOTICES.md is missing."]


def test_launcher_entry_problems_are_included(tmp_path):
    tree = _tree(tmp_path)
    entry = tree / "usr" / "share" / "APPLaunch" / "applications" / "sentryzero.desktop"
    entry.write_text(entry.read_text(encoding="utf-8").replace("Terminal=false", "Terminal=true"),
                     encoding="utf-8")
    found = deb_checks.package_problems(tree, CONTROL)
    assert found == ["sentryzero.desktop: Terminal=false is required."]


@pytest.mark.skipif(os.name == "nt", reason="needs Unix file modes")
def test_setuid_and_world_writable(tmp_path):
    tree = _tree(tmp_path)
    starter = tree / "usr" / "share" / "APPLaunch" / "bin" / "sentryzero"
    starter.chmod(0o4755)
    notes = tree / "usr" / "share" / "doc" / "sentryzero" / "LICENSE"
    notes.chmod(0o666)
    found = deb_checks.package_problems(tree, CONTROL)
    assert "usr/share/APPLaunch/bin/sentryzero is setuid or setgid." in found
    assert "usr/share/doc/sentryzero/LICENSE is world-writable." in found


def test_deb_name_and_size(tmp_path):
    tree = _tree(tmp_path / "tree")
    good = tmp_path / "sentryzero_0.6.0_arm64.deb"
    good.write_bytes(b"deb")
    assert deb_checks.package_problems(tree, CONTROL, good) == []
    bad = tmp_path / "sentryzero-0.6.0.deb"
    bad.write_bytes(b"deb")
    assert deb_checks.package_problems(tree, CONTROL, bad) == [
        "The .deb is named sentryzero-0.6.0.deb; it must be sentryzero_0.6.0_arm64.deb."]
    with open(good, "wb") as fh:
        fh.truncate(80 * 1024 * 1024)
    assert deb_checks.package_problems(tree, CONTROL, good) == ["The .deb is 80 MB or more."]
