"""Cargador de iconos de KOMODO."""

from __future__ import annotations

from typing import ClassVar

from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from qfluentwidgets import FluentIcon

from komodo.config.paths import resource_path


class KomodoIcons:
    """Acceso centralizado a iconos personalizados y FluentIcon."""

    _emblem_cache: ClassVar[dict[int, QIcon]] = {}
    _svg_cache: ClassVar[dict[str, QIcon]] = {}

    @classmethod
    def app_icon(cls) -> QIcon:
        """Devuelve el icono principal de la aplicación (.ico)."""
        ico_path = resource_path("assets/komodo.ico")
        if ico_path.exists():
            return QIcon(str(ico_path))
        return cls.emblem(64)

    @classmethod
    def emblem(cls, size: int = 64) -> QIcon:
        """Devuelve el emblema recortado del dragón en el tamaño solicitado."""
        if size in cls._emblem_cache:
            return cls._emblem_cache[size]

        valid_sizes = [32, 48, 64, 128, 256]
        closest_size = min(valid_sizes, key=lambda s: abs(s - size))
        emblem_path = resource_path(f"assets/logo/komodo-emblem-{closest_size}.png")

        if emblem_path.exists():
            icon = QIcon(str(emblem_path))
            cls._emblem_cache[size] = icon
            return icon

        # Si aún no existe el recorte, recurrir al logo completo
        full_logo = resource_path("assets/logo/komodo-logo.png")
        if full_logo.exists():
            icon = QIcon(str(full_logo))
            cls._emblem_cache[size] = icon
            return icon

        return FluentIcon.IOT.icon()

    @classmethod
    def full_logo_pixmap(cls) -> QPixmap:
        """Devuelve el logo completo como QPixmap."""
        logo_path = resource_path("assets/logo/komodo-logo.png")
        if logo_path.exists():
            return QPixmap(str(logo_path))
        return QPixmap()

    @classmethod
    def svg_icon(cls, name: str) -> QIcon:
        """Devuelve un icono SVG vectorial personalizado."""
        if name in cls._svg_cache:
            return cls._svg_cache[name]

        svg_path = resource_path(f"assets/icons/{name}.svg")
        if svg_path.exists():
            icon = QIcon(str(svg_path))
            cls._svg_cache[name] = icon
            return icon

        return FluentIcon.INFO.icon()

    @classmethod
    def os_icon(cls, os_kind: str) -> QIcon:
        """Devuelve el icono adecuado según el sistema operativo."""
        if os_kind.lower() == "windows":
            return cls.svg_icon("windows")
        return cls.svg_icon("linux")

    @classmethod
    def os_pixmap(cls, os_kind: str, size: int, color: str) -> QPixmap:
        """Icono del sistema teñido con `color` (legible tanto en tema claro como oscuro)."""
        pix = cls.os_icon(os_kind).pixmap(size, size)
        painter = QPainter(pix)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
        painter.fillRect(pix.rect(), QColor(color))
        painter.end()
        return pix
