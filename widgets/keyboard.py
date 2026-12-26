"""On-screen AZERTY keyboard."""

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QFrame, QVBoxLayout, QHBoxLayout, QPushButton


class VirtualKeyboard(QFrame):
    """On-screen AZERTY keyboard for touchscreen input.

    Two layers (letters / accents+symbols), each with a shift variant, which
    together cover all of printable ASCII: a WiFi password can hold any of it.
    All layouts share the same shape so buttons are relabelled in place.
    """

    SHIFT = "⇧"
    BACKSPACE = "⌫"
    SPACE = "␣"
    KEY_ACCENTS = "éà"  # layer toggles
    KEY_LETTERS = "abc"

    _LAST_ROW = [SPACE, "@", "-", ".", "#"]

    ROWS_LOWER = [
        list("1234567890"),
        list("azertyuiop"),
        list("qsdfghjklm"),
        [SHIFT, *"wxcvbn", BACKSPACE],
        [*_LAST_ROW, KEY_ACCENTS, "OK"],
    ]
    ROWS_UPPER = [
        list("!\"#$%&*()_"),
        list("AZERTYUIOP"),
        list("QSDFGHJKLM"),
        [SHIFT, *"WXCVBN", BACKSPACE],
        [*_LAST_ROW, KEY_ACCENTS, "OK"],
    ]
    ROWS_ACCENT = [
        list("éèêëàâçùûü"),
        list("îïôöœ!?'\"&"),
        list("()[]{}<>%="),
        [SHIFT, *"_/:;*~", BACKSPACE],
        [*_LAST_ROW, KEY_LETTERS, "OK"],
    ]
    ROWS_ACCENT_UPPER = [
        list("ÉÈÊËÀÂÇÙÛÜ"),
        list("ÎÏÔÖŒ!?'\"&"),
        list("+,\\^|`€£§°"),
        [SHIFT, *"_/:;*~", BACKSPACE],
        [*_LAST_ROW, KEY_LETTERS, "OK"],
    ]
    _MIN_WIDTHS = {SPACE: 180, SHIFT: 56, BACKSPACE: 56, "OK": 72}

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("virtualKeyboard")
        self._target = None
        self._shifted = False
        self._accent = False
        self._key_buttons = []  # [(key, button)]
        self._setup_ui()
        self.hide()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(3)

        for row_keys in self.ROWS_LOWER:
            row_layout = QHBoxLayout()
            row_layout.setSpacing(3)
            for key in row_keys:
                btn = QPushButton(self._display_text(key))
                btn.setObjectName("kbKeyOk" if key == "OK" else "kbKey")
                btn.setFocusPolicy(Qt.NoFocus)
                btn.setMinimumHeight(38)
                if key in self._MIN_WIDTHS:
                    btn.setMinimumWidth(self._MIN_WIDTHS[key])
                # Look up the key at click time so shift can swap layouts
                # without rewiring signal connections.
                index = len(self._key_buttons)
                btn.clicked.connect(
                    lambda _checked, i=index: self._on_key(self._key_buttons[i][0]))
                row_layout.addWidget(btn)
                self._key_buttons.append((key, btn))
            layout.addLayout(row_layout)

    def _display_text(self, key):
        # "&&": a single one marks the next letter as a shortcut
        return {self.SPACE: "espace", "&": "&&"}.get(key, key)

    def set_target(self, widget):
        """Type into this field, starting on the plain letters."""
        self._target = widget
        self._set_layer(accent=False, shifted=False)

    def _on_key(self, key):
        if not self._target:
            return
        if key == self.SHIFT:
            self._set_layer(self._accent, not self._shifted)
        elif key == self.BACKSPACE:
            self._target.backspace()
        elif key == "OK":
            # Give up the focus too: the keyboard opens on focus, so tapping
            # the same field again wouldn't bring it back.
            self._target.clearFocus()
            self.hide()
        elif key in (self.KEY_ACCENTS, self.KEY_LETTERS):
            self._set_layer(key == self.KEY_ACCENTS, False)
        else:
            self._target.insert(" " if key == self.SPACE else key)
            self._set_layer(self._accent, False)

    def _set_layer(self, accent: bool, shifted: bool):
        if (accent, shifted) == (self._accent, self._shifted):
            return
        self._accent, self._shifted = accent, shifted
        if accent:
            rows = self.ROWS_ACCENT_UPPER if shifted else self.ROWS_ACCENT
        else:
            rows = self.ROWS_UPPER if shifted else self.ROWS_LOWER
        keys = [key for row in rows for key in row]
        self._key_buttons = [(key, btn) for key, (_, btn) in zip(keys, self._key_buttons)]
        for key, btn in self._key_buttons:
            btn.setText(self._display_text(key))
