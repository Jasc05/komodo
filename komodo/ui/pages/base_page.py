"""Página base para todas las secciones de KOMODO."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QVBoxLayout, QWidget
from qfluentwidgets import SmoothScrollArea

from komodo.core.state import AppState
from komodo.ui.components.context_bar import ContextBar
from komodo.ui.components.page_header import PageHeader
from komodo.ui.theme import animations


class BasePage(SmoothScrollArea):
    """Página base con barra de contexto, encabezado y desplazamiento suave."""

    def __init__(
        self,
        title: str,
        subtitle: str,
        object_name: str,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName(object_name)
        self.enableTransparentBackground()
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        # Contenedor principal con margen centrado
        self.container = QWidget(self)
        self.container.setObjectName(f"{object_name}_container")
        self.setWidget(self.container)
        # Fondo transparente para que se vea el color de la ventana en claro y oscuro
        # (solo el contenedor: no se propaga a los hijos, que tienen sus propios estilos)
        self.container.setStyleSheet(f"QWidget#{object_name}_container {{ background: transparent; }}")
        self.viewport().setAutoFillBackground(False)

        self.main_layout = QVBoxLayout(self.container)
        self.main_layout.setContentsMargins(32, 24, 32, 32)
        self.main_layout.setSpacing(16)
        self.main_layout.setAlignment(Qt.AlignmentFlag.AlignTop)

        # 1. Encabezado de página
        self.header = PageHeader(title, subtitle, self.container)
        self.main_layout.addWidget(self.header)

        # 2. Barra de contexto obligatoria
        self.context_bar = ContextBar(self.container)
        self.main_layout.addWidget(self.context_bar)
        self.context_bar.bind(AppState.instance())
        self.context_bar.request_identity.connect(self._request_identity)

        # 3. Contenedor de contenido específico de cada página
        self.content_widget = QWidget(self.container)
        self.content_layout = QVBoxLayout(self.content_widget)
        self.content_layout.setContentsMargins(0, 8, 0, 0)
        self.content_layout.setSpacing(16)
        self.main_layout.addWidget(self.content_widget)

    def _request_identity(self) -> None:
        from komodo.ui.actions import UiActions

        actions = UiActions.instance()
        if actions is not None:
            actions.prompt_identity()

    def add_widget(self, widget: QWidget) -> None:
        """Agrega un widget al layout de contenido principal."""
        self.content_layout.addWidget(widget)

    def animate_sections(self, widgets: list[QWidget]) -> None:
        """Aparición escalonada de elementos recién creados (respeta «reducir animaciones»)."""
        animations.stagger_fade_in(widgets)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not getattr(self, "_shown_once", False):
            self._shown_once = True
        else:
            animations.fade_in(self.content_widget, animations.DURATION_PAGE)
