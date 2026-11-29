from sentryzero.ui import keys
from sentryzero.ui.keys import KeyDecoder, KeyEvent, load_symbol_map


def press(dec, *codes):
    out = []
    for c in codes:
        out += dec.feed(c, 1)
        out += dec.feed(c, 0)
    return out


def test_number_keys_under_the_screen_are_soft_keys():
    assert press(KeyDecoder(), 5, 6, 7, 8, 9) == [KeyEvent(k) for k in
                                                  (keys.SOFT1, keys.SOFT2, keys.SOFT3, keys.SOFT4, keys.SOFT5)]


def test_esc_ok_del():
    assert press(KeyDecoder(), 1, 28, 14) == [KeyEvent(keys.ESC), KeyEvent(keys.OK), KeyEvent(keys.DEL)]


ARROWS = [KeyEvent(keys.UP), KeyEvent(keys.DOWN), KeyEvent(keys.LEFT), KeyEvent(keys.RIGHT)]


def test_arrow_keys_work_without_fn_in_menus():
    # The keys with arrow labels (F up, X down, Z left, C right): letters aren't used in menus.
    assert press(KeyDecoder(), 33, 45, 44, 46) == ARROWS


def test_while_typing_they_are_letters_and_fn_gives_arrows():
    dec = KeyDecoder()
    dec.text_mode = True
    assert press(dec, 33) == [KeyEvent(keys.CHAR, "f")]
    dec.feed(464, 1)
    out = press(dec, 33, 45, 44, 46)
    dec.feed(464, 0)
    assert out == ARROWS


def test_typing_a_bot_token():
    dec = KeyDecoder()
    dec.text_mode = True
    out = press(dec, 2, 3, 4, 5, 6, 7, 8, 9, 10)            # 1..9
    out += press(dec, 80)                                     # SYM ':' arrives as code 80
    dec.feed(42, 1)
    out += press(dec, 30, 30, 35)                             # A A H with shift
    dec.feed(42, 0)
    out += press(dec, 71, 45, 70)                             # - x _
    dec.feed(54, 1)
    out += press(dec, 21)                                     # Y
    dec.feed(54, 0)
    assert "".join(e.char for e in out) == "123456789:AAH-x_Y"


def test_repeat_counts_for_arrows_and_chars_not_soft_keys():
    dec = KeyDecoder()
    assert dec.feed(103, 2) == [KeyEvent(keys.UP)]
    assert dec.feed(5, 2) == []


def test_symbol_map_file_and_fallback(tmp_path):
    f = tmp_path / "map"
    f.write_text("# comment\nkeycode 80 = colon\nkeycode 70 = underscore\n")
    assert load_symbol_map(f) == {80: ":", 70: "_"}
    assert load_symbol_map(tmp_path / "missing")[80] == ":"


def test_key_help_code_is_help():
    assert press(KeyDecoder(), 138) == [KeyEvent(keys.HELP)]


def test_fn_h_is_help():
    dec = KeyDecoder()
    dec.feed(keys.KEY_FN, 1)
    assert press(dec, 35) == [KeyEvent(keys.HELP)]


def test_fn_h_is_help_while_typing():
    dec = KeyDecoder()
    dec.text_mode = True
    dec.feed(keys.KEY_FN, 1)
    assert press(dec, 35) == [KeyEvent(keys.HELP)]


def test_h_alone_is_a_letter_while_typing():
    dec = KeyDecoder()
    dec.text_mode = True
    assert press(dec, 35) == [KeyEvent(keys.CHAR, "h")]


def test_sysrq_is_screenshot():
    assert press(KeyDecoder(), 99) == [KeyEvent(keys.SCREENSHOT)]


def test_fn_j_is_screenshot():
    dec = KeyDecoder()
    dec.feed(keys.KEY_FN, 1)
    assert press(dec, 36) == [KeyEvent(keys.SCREENSHOT)]


def test_fn_j_is_screenshot_while_typing():
    dec = KeyDecoder()
    dec.text_mode = True
    dec.feed(keys.KEY_FN, 1)
    assert press(dec, 36) == [KeyEvent(keys.SCREENSHOT)]


def test_j_alone_is_a_letter_while_typing():
    dec = KeyDecoder()
    dec.text_mode = True
    assert press(dec, 36) == [KeyEvent(keys.CHAR, "j")]
