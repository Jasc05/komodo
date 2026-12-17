"""Página: Acerca de KOMODO."""

from __future__ import annotations

import platform
import sys
from importlib import metadata

import paramiko
import PySide6
import qfluentwidgets
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    CardWidget,
    SimpleCardWidget,
    SubtitleLabel,
    TitleLabel,
)

from komodo.config.constants import (
    APP_AUTHOR,
    APP_DESCRIPTION,
    APP_GROUP,
    APP_NAME,
    APP_VERSION,
)
from komodo.ui.pages.base_page import BasePage
from komodo.ui.theme import tokens
from komodo.ui.theme.icons import KomodoIcons


def _ver(package: str) -> str:
    try:
        return metadata.version(package)
    except metadata.PackageNotFoundError:
        return "no instalado"


class AboutPage(BasePage):
    """Información del producto, compatibilidad detectada y licencias."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(
            title="Acerca de",
            subtitle="Información institucional, especificaciones técnicas y créditos de la aplicación",
            object_name="aboutPage",
            parent=parent,
        )

        # 1. Tarjeta principal de identidad y autor
        hero_card = SimpleCardWidget(self)
        hero_layout = QHBoxLayout(hero_card)
        hero_layout.setContentsMargins(24, 20, 24, 20)
        hero_layout.setSpacing(24)

        logo_label = QLabel(hero_card)
        logo_label.setPixmap(KomodoIcons.emblem(128).pixmap(96, 96))
        logo_label.setFixedSize(96, 96)
        logo_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        info_layout = QVBoxLayout()
        info_layout.setSpacing(4)

        app_title = TitleLabel(f"{APP_NAME} v{APP_VERSION}", hero_card)
        app_sub = BodyLabel(APP_DESCRIPTION, hero_card)
        author_label = CaptionLabel(
            f"Desarrollado por: {APP_AUTHOR} · Grupo: {APP_GROUP}", hero_card
        )
        author_label.setTextColor(
            tokens.LIGHT_PALETTE.text_secondary,
            tokens.DARK_PALETTE.text_secondary,
        )

        info_layout.addWidget(app_title)
        info_layout.addWidget(app_sub)
        info_layout.addWidget(author_label)

        hero_layout.addWidget(logo_label)
        hero_layout.addLayout(info_layout, 1)
        self.add_widget(hero_card)

        # 2. Especificaciones de compatibilidad detectadas en tiempo real
        tech_title = SubtitleLabel("Entorno de ejecución detectado", self)
        self.add_widget(tech_title)

        tech_card = CardWidget(self)
        tech_layout = QVBoxLayout(tech_card)
        tech_layout.setContentsMargins(20, 16, 20, 16)
        tech_layout.setSpacing(10)

        specs = [
            ("Sistema operativo", f"{platform.system()} {platform.release()} ({platform.machine()})"),
            ("Intérprete Python", sys.version.split()[0]),
            ("Biblioteca Qt / GUI", f"PySide6 {PySide6.__version__} (Qt 6)"),
            ("Componentes Fluent", f"PySide6-Fluent-Widgets {qfluentwidgets.__version__}"),
            ("Linux: SSH / SFTP", f"Paramiko {paramiko.__version__}"),
            ("Windows: PSRP / WinRM", f"pypsrp {_ver('pypsrp')} (NTLM, HTTP 5985, cifrado obligatorio)"),
            ("Windows: archivos SMB", f"smbprotocol {_ver('smbprotocol')} (TCP 445)"),
            ("Alcance de entrega", "31 acciones evaluables (1-31) · 8 secciones"),
        ]

        for label, val in specs:
            row = QHBoxLayout()
            lbl = CaptionLabel(label, tech_card)
            lbl.setTextColor(
                tokens.LIGHT_PALETTE.text_secondary,
                tokens.DARK_PALETTE.text_secondary,
            )
            lbl.setFixedWidth(200)

            val_lbl = BodyLabel(val, tech_card)
            val_lbl.setStyleSheet("font-family: monospace;" if "." in val else "")

            row.addWidget(lbl)
            row.addWidget(val_lbl, 1)
            tech_layout.addLayout(row)

        self.add_widget(tech_card)

        # 3. Licencias y créditos
        lic_title = SubtitleLabel("Licencias y créditos", self)
        self.add_widget(lic_title)

        lic_card = CardWidget(self)
        lic_layout = QVBoxLayout(lic_card)
        lic_layout.setContentsMargins(20, 16, 20, 16)
        lic_layout.setSpacing(8)

        lic_texts = [
            "• PySide6: Distribuido bajo licencia LGPLv3 (The Qt Company).",
            "• PySide6-Fluent-Widgets: Distribuido bajo licencia GPLv3 por Zhiyi Yo.",
            "• Paramiko: Distribuido bajo licencia LGPLv2.1.",
            "• pypsrp (Jordan Borean): licencia MIT · smbprotocol (Jordan Borean): licencia MIT.",
            "• Iconos del sistema: Fluent Icons provistos por Microsoft / QFluentWidgets.",
        ]

        for text in lic_texts:
            row_lbl = CaptionLabel(text, lic_card)
            row_lbl.setTextColor(
                tokens.LIGHT_PALETTE.text_secondary,
                tokens.DARK_PALETTE.text_secondary,
            )
            lic_layout.addWidget(row_lbl)

        self.add_widget(lic_card)
