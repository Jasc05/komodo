"""Gestor de tema y estilos para KOMODO."""

from __future__ import annotations

from PySide6.QtGui import QColor
from qfluentwidgets import (
    FluentWindow,
    Theme,
    setTheme,
    setThemeColor,
)

from komodo.ui.theme import tokens


class ThemeManager:
    """Administrador centralizado de la apariencia de la aplicación."""

    @staticmethod
    def initialize() -> None:
        """Inicializa el color de acento y los estilos globales."""
        accent_color = QColor(tokens.get_interactive_accent())
        setThemeColor(accent_color, save=False, lazy=False)

    @staticmethod
    def apply_window_style(window: FluentWindow) -> None:
        """Aplica la configuración de fondo y desactiva efectos no portables."""
        # Desactivar Mica para asegurar consistencia idéntica en Windows y Linux
        window.setMicaEffectEnabled(False)
        window.setCustomBackgroundColor(
            light=tokens.LIGHT_PALETTE.bg_window,
            dark=tokens.DARK_PALETTE.bg_window,
        )

    @staticmethod
    def set_theme_mode(theme_mode: str) -> None:
        """Cambia el modo de tema ("auto", "light", "dark")."""
        mode_lower = theme_mode.lower()
        if mode_lower == "light":
            setTheme(Theme.LIGHT)
        elif mode_lower == "dark":
            setTheme(Theme.DARK)
        else:
            setTheme(Theme.AUTO)
