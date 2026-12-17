"""Tokens de diseño y paleta de colores para KOMODO.

Todos los colores de la aplicación deben provenir exclusivamente de este archivo.
Basado estrictamente en la identidad visual del logo (dragón de Komodo).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from qfluentwidgets import isDarkTheme

# Variante de color interactivo ("blue" recomendado o "red")
ACCENT_VARIANT: Literal["blue", "red"] = "blue"

# Colores de identidad de la marca
BRAND_RED = "#E82828"
BRAND_RED_DEEP = "#B82020"
BRAND_RED_WORDMARK = "#CA2124"
BRAND_BLUE = "#186BB0"
BRAND_BLUE_ON_DARK = "#5AAEF5"
BRAND_YELLOW = "#FFC313"
ON_BRAND = "#FFFFFF"  # texto sobre fondos de marca (héroe rojo)


def get_interactive_accent() -> str:
    """Devuelve el color de acento interactivo según la variante configurada."""
    if ACCENT_VARIANT == "red":
        return "#D92326"
    return BRAND_BLUE


@dataclass(frozen=True)
class ThemeColorPalette:
    """Conjunto de tokens de color según el modo (claro u oscuro)."""

    bg_window: str
    bg_surface: str
    bg_surface_alt: str
    bg_hover: str
    border: str
    text_primary: str
    text_secondary: str
    text_muted: str
    accent_text: str
    success: str
    warning: str
    error: str
    info: str


# Paleta para tema claro
LIGHT_PALETTE = ThemeColorPalette(
    bg_window="#F5F6F9",
    bg_surface="#FFFFFF",
    bg_surface_alt="#EEF0F5",
    bg_hover="#E8EBF2",
    border="#E1E5EC",
    text_primary="#161A22",
    text_secondary="#5A6275",
    text_muted="#6B7385",
    accent_text="#186BB0",
    success="#12805A",
    warning="#8A5A00",
    error="#C42B2B",
    info="#186BB0",
)

# Paleta para tema oscuro
DARK_PALETTE = ThemeColorPalette(
    bg_window="#11141B",
    bg_surface="#1A1E27",
    bg_surface_alt="#222736",
    bg_hover="#272D3D",
    border="#2C3341",
    text_primary="#F2F4F8",
    text_secondary="#A9B1C1",
    text_muted="#8B94A7",
    accent_text="#5AAEF5",
    success="#3DD68C",
    warning="#FFC313",
    error="#FF6B6B",
    info="#5AAEF5",
)


def current() -> ThemeColorPalette:
    """Devuelve la paleta activa correspondiente al tema actual de Qt."""
    return DARK_PALETTE if isDarkTheme() else LIGHT_PALETTE
