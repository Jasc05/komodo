"""Ventana principal de KOMODO basada en FluentWindow."""

from __future__ import annotations

from PySide6.QtCore import QTimer
from PySide6.QtGui import QCloseEvent, QCursor, QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import QWidget
from qfluentwidgets import (
    FluentIcon,
    FluentWindow,
    MessageBox,
    NavigationItemPosition,
    qconfig,
)

from komodo.config.constants import (
    APP_NAME,
    WINDOW_DEFAULT_HEIGHT,
    WINDOW_DEFAULT_WIDTH,
    WINDOW_MIN_HEIGHT,
    WINDOW_MIN_WIDTH,
)
from komodo.config.paths import is_dev_environment
from komodo.core.controller import AppController
from komodo.ui.actions import UiActions
from komodo.ui.pages.about_page import AboutPage
from komodo.ui.pages.dashboard_page import DashboardPage
from komodo.ui.pages.devices_page import DevicesPage
from komodo.ui.pages.files_page import FilesPage
from komodo.ui.pages.history_page import HistoryPage
from komodo.ui.pages.maintenance_page import MaintenancePage
from komodo.ui.pages.monitoring_page import MonitoringPage
from komodo.ui.pages.network_page import NetworkPage
from komodo.ui.pages.remote_admin_page import RemoteAdminPage
from komodo.ui.pages.settings_page import SettingsPage
from komodo.ui.theme.icons import KomodoIcons
from komodo.ui.theme.theme_manager import ThemeManager


class MainWindow(FluentWindow):
    """Ventana principal que aloja las ocho secciones y la navegación de KOMODO."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("mainWindow")

        # Configurar dimensiones
        self.setMinimumSize(WINDOW_MIN_WIDTH, WINDOW_MIN_HEIGHT)
        self.resize(WINDOW_DEFAULT_WIDTH, WINDOW_DEFAULT_HEIGHT)

        # Título e icono
        title_text = f"{APP_NAME} — Diagnóstico y Administración LAN"
        if is_dev_environment():
            title_text += " [ENTORNO DE PRUEBAS]"
        self.setWindowTitle(title_text)
        self.setWindowIcon(KomodoIcons.app_icon())

        # Aplicar estilos y fondo
        ThemeManager.apply_window_style(self)

        # Controlador y coordinador de diálogos (antes de crear las páginas)
        self.controller = AppController.instance()
        self.ui_actions = UiActions(self, self.controller)

        # Crear e insertar las subinterfaces
        self._init_sub_interfaces()
        for name, page in (
            ("dashboard", self.dashboard_page),
            ("devices", self.devices_page),
            ("monitoring", self.monitoring_page),
            ("settings", self.settings_page),
        ):
            self.ui_actions.register_route(name, page)
        self._closing_confirmed = False
        qconfig.themeChanged.connect(self._schedule_restyle)

        # Configurar atajos de teclado globales
        self._setup_shortcuts()

    def center_on_screen(self) -> None:
        """Centra la ventana en el área útil de la pantalla donde está el cursor (o la principal).

        Si la pantalla es más pequeña que el tamaño por defecto, la ventana se ajusta para que quepa entera.
        """
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        if screen is None:
            return
        area = screen.availableGeometry()
        max_w, max_h = int(area.width() * 0.98), int(area.height() * 0.94)   # margen para el borde y la barra de título
        self.setMinimumSize(min(WINDOW_MIN_WIDTH, max_w), min(WINDOW_MIN_HEIGHT, max_h))
        width, height = min(self.width(), max_w), min(self.height(), max_h)
        self.resize(width, height)
        self.move(area.x() + (area.width() - width) // 2, area.y() + (area.height() - height) // 2)

    def _init_sub_interfaces(self) -> None:
        """Crea las 8 secciones principales y las páginas de pie de navegación."""
        # 1. Panel principal
        self.dashboard_page = DashboardPage(self)
        self.addSubInterface(
            self.dashboard_page,
            FluentIcon.HOME,
            "Panel principal",
            NavigationItemPosition.TOP,
        )

        # 2. Equipos y conexiones
        self.devices_page = DevicesPage(self)
        self.addSubInterface(
            self.devices_page,
            FluentIcon.IOT,
            "Equipos y conexiones",
            NavigationItemPosition.TOP,
        )

        # 3. Monitoreo
        self.monitoring_page = MonitoringPage(self)
        self.addSubInterface(
            self.monitoring_page,
            FluentIcon.SPEED_HIGH,
            "Monitoreo",
            NavigationItemPosition.TOP,
        )

        # 4. Red y diagnóstico
        self.network_page = NetworkPage(self)
        self.addSubInterface(
            self.network_page,
            FluentIcon.WIFI,
            "Red y diagnóstico",
            NavigationItemPosition.TOP,
        )

        # 5. Administración remota
        self.remote_admin_page = RemoteAdminPage(self)
        self.addSubInterface(
            self.remote_admin_page,
            FluentIcon.COMMAND_PROMPT,
            "Administración remota",
            NavigationItemPosition.TOP,
        )

        # 6. Archivos y recuperación
        self.files_page = FilesPage(self)
        self.addSubInterface(
            self.files_page,
            FluentIcon.FOLDER,
            "Archivos y recuperación",
            NavigationItemPosition.TOP,
        )

        # 7. Mantenimiento
        self.maintenance_page = MaintenancePage(self)
        self.addSubInterface(
            self.maintenance_page,
            FluentIcon.BROOM,
            "Mantenimiento",
            NavigationItemPosition.TOP,
        )

        # 8. Historial e informes
        self.history_page = HistoryPage(self)
        self.addSubInterface(
            self.history_page,
            FluentIcon.HISTORY,
            "Historial e informes",
            NavigationItemPosition.TOP,
        )

        # Separador inferior
        self.navigationInterface.addSeparator(NavigationItemPosition.BOTTOM)

        # Ajustes y Acerca de en la parte inferior
        self.settings_page = SettingsPage(self)
        self.settings_page.theme_changed_requested.connect(
            ThemeManager.set_theme_mode
        )
        self.addSubInterface(
            self.settings_page,
            FluentIcon.SETTING,
            "Ajustes",
            NavigationItemPosition.BOTTOM,
        )

        self.about_page = AboutPage(self)
        self.addSubInterface(
            self.about_page,
            FluentIcon.INFO,
            "Acerca de",
            NavigationItemPosition.BOTTOM,
        )

    def _setup_shortcuts(self) -> None:
        """Configura los atajos de teclado Ctrl+1 a Ctrl+8 y Ctrl+,"""
        pages = [
            self.dashboard_page,
            self.devices_page,
            self.monitoring_page,
            self.network_page,
            self.remote_admin_page,
            self.files_page,
            self.maintenance_page,
            self.history_page,
        ]

        for i, page in enumerate(pages, start=1):
            sc = QShortcut(QKeySequence(f"Ctrl+{i}"), self)
            sc.activated.connect(lambda p=page: self.switchTo(p))

        sc_settings = QShortcut(QKeySequence("Ctrl+,"), self)
        sc_settings.activated.connect(lambda: self.switchTo(self.settings_page))

    def _schedule_restyle(self, *_args: object) -> None:
        # Se difiere para que qfluentwidgets termine primero de aplicar su propio tema
        QTimer.singleShot(0, self._restyle)

    def _restyle(self) -> None:
        """Vuelve a pintar los componentes propios que usan colores de tokens.py."""
        widgets = [w for w in self.findChildren(QWidget) if type(w).__module__.startswith("komodo.ui")]
        for w in widgets:
            fn = getattr(w, "update_style", None)
            if callable(fn):
                fn()
        for w in widgets:
            fn = getattr(w, "refresh", None)
            if callable(fn):
                fn()

    def boot(self) -> None:
        """Carga ajustes e inventario y arranca los sondeos (se llama una vez mostrada la ventana)."""
        self.controller.start()
        self.settings_page.bind(self.controller)

    def closeEvent(self, event: QCloseEvent) -> None:
        """Cierre ordenado: confirma si hay operaciones en curso, cierra sesiones y detiene tareas."""
        state = self.controller.state
        busy = [d.name for d in state.devices if self.controller.is_busy(d.id)]
        if busy and not self._closing_confirmed:
            box = MessageBox(
                "Operaciones en curso",
                f"Hay operaciones en curso con: {', '.join(busy)}. Si cierras ahora se cancelarán. ¿Cerrar KOMODO?",
                self,
            )
            box.yesButton.setText("Cerrar")
            box.cancelButton.setText("Seguir aquí")
            if not box.exec():
                event.ignore()
                return
        self._closing_confirmed = True
        self.controller.shutdown()
        event.accept()
