"""On-screen keyboard."""

import string

import pytest
from PyQt5.QtWidgets import QLineEdit

from widgets import VirtualKeyboard

LAYOUTS = (VirtualKeyboard.ROWS_LOWER, VirtualKeyboard.ROWS_UPPER,
           VirtualKeyboard.ROWS_ACCENT, VirtualKeyboard.ROWS_ACCENT_UPPER)


@pytest.fixture
def keyboard():
    keyboard = VirtualKeyboard()
    keyboard.field = QLineEdit()
    keyboard.set_target(keyboard.field)
    return keyboard


def press(keyboard, *keys):
    for key in keys:
        next(btn for k, btn in keyboard._key_buttons if k == key).click()


def test_layouts_have_the_same_shape():
    assert len({tuple(map(len, rows)) for rows in LAYOUTS}) == 1


def test_covers_ascii():
    """A WiFi password can hold any printable character."""
    keys = {key for rows in LAYOUTS for row in rows for key in row}
    assert set(string.printable.strip()) <= keys


def test_typing(keyboard):
    press(keyboard, "a", keyboard.SHIFT, "B", "c", keyboard.SPACE,
          keyboard.KEY_ACCENTS, "é", keyboard.SHIFT, "\\", "(",
          keyboard.KEY_LETTERS, "d", "e", keyboard.BACKSPACE)
    assert keyboard.field.text() == "aBc é\\(d"


def test_ampersand_is_shown(keyboard):
    press(keyboard, keyboard.SHIFT)
    assert dict(keyboard._key_buttons)["&"].text() == "&&"


def test_new_field_starts_on_plain_letters(keyboard):
    press(keyboard, keyboard.KEY_ACCENTS, keyboard.SHIFT)
    keyboard.set_target(QLineEdit())
    assert keyboard._key_buttons[10][0] == "a"


def test_ok_closes_it(keyboard):
    keyboard.show()
    press(keyboard, "OK")
    assert keyboard.isHidden()
