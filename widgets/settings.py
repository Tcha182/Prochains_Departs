"""Settings screen: WiFi, API key, theme, sleep, brightness, updates."""

from functools import partial

from PyQt5.QtCore import Qt, pyqtSignal, QTimer
from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QLineEdit,
    QStackedWidget,
)

import system
from idfm import get_api_token
from styles import Icons, set_state
from widgets.common import (
    TappableFrame, fill_list, make_header, make_icon_button, make_icon_label,
    make_label, make_page, make_placeholder, make_scroll_list,
)


SLEEP_OPTIONS = [5, 10, 30, 0]  # 0 = disabled
SLEEP_LABELS = {5: "5 min", 10: "10 min", 30: "30 min", 0: "Désactivé"}
DIM_OPTIONS = [100, 50, 25]  # evening backlight, % of full
DIM_LABELS = {100: "Désactivé", 50: "50 %", 25: "25 %"}
THEME_LABELS = {"dark": "Sombre", "light": "Clair"}


def _next_option(options: list, current):
    """The option after `current`, back to the first one at the end."""
    i = options.index(current) if current in options else -1
    return options[(i + 1) % len(options)]


class SettingsScreen(QWidget):
    """Settings screen with WiFi, API key, theme, and sleep configuration."""

    back_to_home = pyqtSignal()
    theme_changed = pyqtSignal(str)
    sleep_delay_changed = pyqtSignal(int)
    api_token_saved = pyqtSignal(str)
    update_installed = pyqtSignal()  # the app must restart on the new code
    evening_brightness_changed = pyqtSignal(int)

    def __init__(self, run_task, current_theme: str = "dark",
                 current_sleep: int = 10, current_dim: int = 100, parent=None):
        """`run_task(work, on_done)`: see tasks.TaskRunner.run."""
        super().__init__(parent)
        self._run_task = run_task
        self._theme = current_theme
        self._sleep = current_sleep
        self._dim = current_dim
        self._update_in_progress = False
        self._selected_ssid = ""
        self._setup_ui()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.stack = QStackedWidget()
        layout.addWidget(self.stack)

        self._build_main_page()     # page 0
        self._build_wifi_page()     # page 1
        self._build_api_page()      # page 2

    # ── Page 0: Main settings ──

    def _build_main_page(self):
        page, layout = make_page()

        make_header("Paramètres", self.back_to_home.emit, layout)

        # Settings rows
        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 8, 0, 4)
        content_layout.setSpacing(4)

        def row(label, value, on_tap):
            frame, value_label = self._make_settings_row(label, value)
            frame.tapped.connect(on_tap)
            content_layout.addWidget(frame)
            return value_label

        # Which network the Pi is on is shown right on the row
        self.wifi_row_status = row("WiFi", None, self._open_wifi)
        row("Clé API", None, self._open_api)
        self.theme_value = row("Thème", THEME_LABELS[self._theme], self._toggle_theme)
        self.sleep_value = row("Mise en veille", SLEEP_LABELS.get(
            self._sleep, f"{self._sleep} min"), self._cycle_sleep)
        self.dim_value = row("Luminosité le soir", DIM_LABELS.get(
            self._dim, f"{self._dim} %"), self._cycle_dim)
        self.update_value = row("Mise à jour", "Vérifier", self._check_update)

        content_layout.addStretch()

        # Which code is actually running — the first thing to check when
        # the kiosk misbehaves ("did last night's update land?").
        version = system.app_version()
        if version:
            version_label = make_label(f"Version {version}", "statusLabel")
            version_label.setAlignment(Qt.AlignCenter)
            content_layout.addWidget(version_label)
        layout.addWidget(content, stretch=1)

        self.stack.addWidget(page)

    def _make_settings_row(self, label: str, value):
        """(row, its value label). No value: a row opening another page."""
        row = TappableFrame()
        row.setObjectName("settingsRow")
        layout = QHBoxLayout(row)
        layout.setContentsMargins(14, 8, 14, 8)
        layout.addWidget(make_label(label, "settingsLabel"), stretch=1)
        value_label = make_label(value or "", "settingsValue")
        layout.addWidget(value_label)
        if value is None:
            layout.addWidget(make_icon_label(Icons.CHEVRON_RIGHT, 24, "settingsValue"))
        return row, value_label

    def _toggle_theme(self):
        self._theme = "light" if self._theme == "dark" else "dark"
        self.theme_value.setText(THEME_LABELS[self._theme])
        self.theme_changed.emit(self._theme)

    def _cycle_sleep(self):
        self._sleep = _next_option(SLEEP_OPTIONS, self._sleep)
        self.sleep_value.setText(SLEEP_LABELS[self._sleep])
        self.sleep_delay_changed.emit(self._sleep)

    def _cycle_dim(self):
        self._dim = _next_option(DIM_OPTIONS, self._dim)
        self.dim_value.setText(DIM_LABELS[self._dim])
        self.evening_brightness_changed.emit(self._dim)

    def _check_update(self):
        if self._update_in_progress:
            return
        self._update_in_progress = True
        self.update_value.setText("Vérification...")
        self._run_task(system.update_app, self._on_update_result)

    def _on_update_result(self, updated: bool, error):
        if updated:
            self.update_value.setText("Mise à jour installée, redémarrage...")
            self.update_installed.emit()
            return
        self.update_value.setText(str(error) if error else "Déjà à jour")
        self._update_in_progress = False
        QTimer.singleShot(3000, lambda: self.update_value.setText("Vérifier"))

    def open(self):
        """Called when the screen is shown."""
        self._show_main()
        self._run_task(system.current_wifi, self._show_current_wifi)

    def _show_current_wifi(self, ssid: str, error=None):
        """Show which network the Pi is on, on the WiFi row."""
        if error:
            self.wifi_row_status.setText("Non disponible")
        else:
            self.wifi_row_status.setText(f"Connecté · {ssid}" if ssid else "Non connecté")
        set_state(self.wifi_row_status, "" if error else "ok" if ssid else "error")

    def _show_main(self):
        self.stack.setCurrentIndex(0)

    def _open_wifi(self):
        self._scan_wifi()
        self.stack.setCurrentIndex(1)

    def _open_api(self):
        self.api_input.clear()
        self.stack.setCurrentIndex(2)

    # ── Page 1: WiFi ──

    def _build_wifi_page(self):
        page, layout = make_page()

        h_layout, _title = make_header("WiFi", self._show_main, layout)
        h_layout.addWidget(make_icon_button(
            Icons.REFRESH, "headerBtn", 26, self._scan_wifi))

        # Status
        self.wifi_status = make_label("", "loadingLabel")
        layout.addWidget(self.wifi_status)

        # Password bar (hidden by default)
        self.wifi_pw_bar = QWidget()
        pw_layout = QHBoxLayout(self.wifi_pw_bar)
        pw_layout.setContentsMargins(8, 4, 8, 4)
        self.wifi_pw_input = QLineEdit()
        self.wifi_pw_input.setObjectName("settingsInput")
        self.wifi_pw_input.setPlaceholderText("Mot de passe...")
        self.wifi_pw_input.setEchoMode(QLineEdit.Password)
        pw_layout.addWidget(self.wifi_pw_input)
        # Typed blind on a touchscreen, a long password is easy to get wrong
        self.wifi_pw_show_btn = make_icon_button(
            Icons.VISIBILITY, "headerBtn", 26,
            lambda: self._show_password(self.wifi_pw_input.echoMode() == QLineEdit.Password))
        pw_layout.addWidget(self.wifi_pw_show_btn)
        self.wifi_connect_btn = QPushButton("Connecter")
        self.wifi_connect_btn.setObjectName("saveBtn")
        self.wifi_connect_btn.clicked.connect(self._connect_wifi)
        pw_layout.addWidget(self.wifi_connect_btn)
        self.wifi_pw_bar.hide()
        layout.addWidget(self.wifi_pw_bar)

        _scroll, self.wifi_list_layout = make_scroll_list(layout, margin=4)
        self.stack.addWidget(page)

    def _show_password(self, visible: bool):
        self.wifi_pw_input.setEchoMode(
            QLineEdit.Normal if visible else QLineEdit.Password)
        set_state(self.wifi_pw_show_btn, "active" if visible else "")

    def _scan_wifi(self):
        self.wifi_status.setText("Recherche...")
        self.wifi_pw_bar.hide()
        self._selected_ssid = ""
        self._run_task(system.scan_wifi, self._on_wifi_networks)

    def _on_wifi_networks(self, networks: list, error=None):
        if error:
            # The scan failed: that says nothing about the networks.
            self.wifi_status.setText(str(error))
            fill_list(self.wifi_list_layout, [])
            return
        current = next((n["ssid"] for n in networks if n["in_use"]), "")
        self.wifi_status.setText(f"Connecté à {current}" if current
                                 else "Non connecté - choisissez un réseau")
        if networks:
            self._show_current_wifi(current)
        fill_list(self.wifi_list_layout, [self._make_wifi_row(n) for n in networks]
                  or [make_placeholder("Aucun réseau trouvé")])

    def _make_wifi_row(self, net: dict):
        row = TappableFrame()
        row.setObjectName("wifiItem")
        layout = QHBoxLayout(row)
        layout.setContentsMargins(10, 6, 10, 6)

        def add(label, connected=False):
            set_state(label, "ok" if connected else "")
            layout.addWidget(label)

        if net["in_use"]:
            add(make_icon_label(Icons.CHECK, 22, "wifiSignal"), connected=True)
        layout.addWidget(make_label(net["ssid"], "settingsLabel"), stretch=1)
        if net["in_use"]:
            add(make_label("Connecté", "wifiSignal"), connected=True)
        if net["security"]:
            add(make_icon_label(Icons.LOCK, 18, "wifiSignal"))
        add(make_label(f"{net['signal']}%", "wifiSignal"))

        row.tapped.connect(partial(self._on_wifi_selected, net))
        return row

    def _on_wifi_selected(self, network: dict):
        self._selected_ssid = network["ssid"]
        self.wifi_pw_input.clear()
        self._show_password(False)
        if network["security"] and not network["in_use"]:
            self.wifi_pw_bar.show()
            self.wifi_pw_input.setFocus()
        else:  # open network, or already connected
            self.wifi_pw_bar.hide()
            self._connect_wifi()

    def _connect_wifi(self):
        if not self._selected_ssid:
            return
        self.wifi_status.setText("Connexion...")
        self._run_task(partial(system.connect_wifi, self._selected_ssid,
                               self.wifi_pw_input.text()), self._on_wifi_connected)

    def _on_wifi_connected(self, _result, error):
        self.wifi_status.setText(str(error) if error else "Connecté")
        if not error:
            self.wifi_pw_bar.hide()
            # Re-scan to update the list
            QTimer.singleShot(1000, self._scan_wifi)

    # ── Page 2: API key ──

    def _build_api_page(self):
        page, layout = make_page()

        make_header("Clé API", self._show_main, layout)

        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(16, 24, 16, 16)
        content_layout.setSpacing(12)

        # Current key (masked)
        current_label = make_label("Clé actuelle", "settingsLabel")
        content_layout.addWidget(current_label)

        self.api_current = make_label(self._mask_token(), "settingsValue")
        content_layout.addWidget(self.api_current)

        # New key input
        new_label = make_label("Nouvelle clé", "settingsLabel")
        content_layout.addWidget(new_label)

        self.api_input = QLineEdit()
        self.api_input.setObjectName("settingsInput")
        self.api_input.setPlaceholderText("Saisir la clé API...")
        content_layout.addWidget(self.api_input)

        save_btn = QPushButton("Enregistrer")
        save_btn.setObjectName("saveBtn")
        save_btn.clicked.connect(self._on_save_api)
        content_layout.addWidget(save_btn)

        hint = make_label("Plus simple depuis un ordinateur : en SSH, dans le "
                          "fichier /home/pi/app/.env, puis redémarrer.", "settingsValue")
        hint.setWordWrap(True)
        content_layout.addWidget(hint)
        content_layout.addStretch()
        layout.addWidget(content, stretch=1)

        self.stack.addWidget(page)

    def _mask_token(self):
        """The current API token, masked for display."""
        token = get_api_token()
        if not token or token == "your-api-token-here":
            return "Non configurée"
        if len(token) <= 8:
            return "•" * len(token)
        return f"{token[:4]}••••{token[-4:]}"

    def _on_save_api(self):
        token = self.api_input.text().strip()
        if token:
            self.api_token_saved.emit(token)
            self.api_current.setText(self._mask_token())
            self.api_input.clear()
