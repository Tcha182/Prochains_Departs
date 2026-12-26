"""UI widgets, one module per screen.

Re-exported here so callers keep using `from widgets import HomeScreen`.
"""

from widgets.heating import HeatingScreen, RadiatorCard
from widgets.home import DepartureRow, FavouriteGroup, HomeScreen, SleepOverlay
from widgets.keyboard import VirtualKeyboard
from widgets.search import SearchScreen
from widgets.settings import SettingsScreen

__all__ = [
    "DepartureRow", "FavouriteGroup", "HeatingScreen", "HomeScreen",
    "RadiatorCard", "SearchScreen", "SettingsScreen", "SleepOverlay",
    "VirtualKeyboard",
]
