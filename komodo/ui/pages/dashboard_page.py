"""Página: Panel principal (Acciones 1 y 2)."""

from __future__ import annotations

from PySide6.QtCore import Slot
from PySide6.QtWidgets import QHBoxLayout, QWidget
from qfluentwidgets import CaptionLabel, FluentIcon, SubtitleLabel

from komodo.core.controller import AppController
from komodo.core.models import NetState
from komodo.ui.actions import UiActions
from komodo.ui.components.device_card import DeviceCard
from komodo.ui.components.empty_state import EmptyState
from komodo.ui.components.hero_banner import HeroBanner
from komodo.ui.components.kpi_tile import KpiTile
from komodo.ui.components.resource_summary_card import ResourceSummaryCard
from komodo.ui.components.responsive_grid import ResponsiveGrid
from komodo.ui.components.side_panels import ActivityPanel, AlertsPanel
from komodo.ui.pages.base_page import BasePage
from komodo.ui.theme import tokens


class DashboardPage(BasePage):
    """Panel principal con KPI, tarjetas de equipos (1) y resumen de recursos (2)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(
            title="Panel principal",
            subtitle="Estado de la LAN del laboratorio: equipos, recursos y alertas",
            object_name="dashboardPage",
            parent=parent,
        )
        self._ctl = AppController.instance()
        self._state = self._ctl.state
        self._device_ids: list[str] = []

        # Héroe
        self.hero = HeroBanner(self.content_widget)
        self.hero.primary_btn.clicked.connect(self._connect_all)
        self.hero.secondary_btn.clicked.connect(lambda: self._ctl.refresh_network(manual=True))
        self.add_widget(self.hero)

        # KPI
        kpi_row = QHBoxLayout()
        kpi_row.setSpacing(16)
        self.kpi_total = KpiTile("Equipos registrados", FluentIcon.IOT, self)
        self.kpi_reach = KpiTile("Alcanzables por red", FluentIcon.WIFI, self)
        self.kpi_auth = KpiTile("Sesiones autenticadas", FluentIcon.CONNECT, self)
        self.kpi_alerts = KpiTile("Alertas activas", FluentIcon.INFO, self)
        for k in (self.kpi_total, self.kpi_reach, self.kpi_auth, self.kpi_alerts):
            kpi_row.addWidget(k, 1)
        holder = QWidget(self.content_widget)
        holder.setLayout(kpi_row)
        self.add_widget(holder)

        # Acción 1: equipos
        self.add_widget(self._section("Equipos del laboratorio", "Inventario, red y sesión de cada equipo, por separado"))
        self.devices_grid = ResponsiveGrid(min_item_width=330, parent=self.content_widget)
        self.add_widget(self.devices_grid)
        self.devices_empty = EmptyState(
            "Aún no hay equipos registrados",
            "Registra un equipo en Equipos y conexiones para empezar.",
            "Ir a Equipos y conexiones",
            self.content_widget,
        )
        self.devices_empty.actionClicked.connect(lambda: self._navigate("devices"))
        self.add_widget(self.devices_empty)

        # Acción 2: recursos
        self.add_widget(self._section("Resumen de recursos", "CPU, RAM y almacenamiento reales de los equipos con sesión"))
        self.resources_grid = ResponsiveGrid(min_item_width=340, parent=self.content_widget)
        self.add_widget(self.resources_grid)

        # Alertas y actividad
        bottom = QHBoxLayout()
        bottom.setSpacing(16)
        self.alerts_panel = AlertsPanel(self._ctl, self)
        self.activity_panel = ActivityPanel(self._ctl, self)
        bottom.addWidget(self.alerts_panel, 1)
        bottom.addWidget(self.activity_panel, 1)
        bottom_holder = QWidget(self.content_widget)
        bottom_holder.setLayout(bottom)
        self.add_widget(bottom_holder)

        s = self._state
        s.devicesChanged.connect(self._rebuild)
        s.deviceStateChanged.connect(self._refresh_kpis)
        s.sessionChanged.connect(self._refresh_kpis)
        s.alertsChanged.connect(self._refresh_kpis)
        s.identityChanged.connect(self._refresh_hero)
        s.sessionChanged.connect(self._refresh_hero)
        self._rebuild()
        self._refresh_hero()
        self._refresh_kpis()

    def _section(self, title: str, hint: str) -> QWidget:
        box = QWidget(self.content_widget)
        from PySide6.QtWidgets import QVBoxLayout

        lay = QVBoxLayout(box)
        lay.setContentsMargins(0, 8, 0, 0)
        lay.setSpacing(2)
        lay.addWidget(SubtitleLabel(title, box))
        cap = CaptionLabel(hint, box)
        cap.setTextColor(tokens.LIGHT_PALETTE.text_secondary, tokens.DARK_PALETTE.text_secondary)
        lay.addWidget(cap)
        return box

    # ------------------------------------------------------------------ acciones

    def _connect_all(self) -> None:
        ui = UiActions.instance()
        if not self._ctl.has_identity():
            self._ctl.identityRequired.emit()
            return
        if ui:
            ui.prompt_connect_all()

    def _navigate(self, name: str) -> None:
        ui = UiActions.instance()
        if ui:
            ui.navigate(name)

    # ------------------------------------------------------------------ reconstrucción

    @Slot()
    def _rebuild(self) -> None:
        ids = [d.id for d in self._state.devices]
        self.devices_empty.setVisible(not ids)
        if ids == self._device_ids:
            return
        self._device_ids = ids
        cards = []
        for did in ids:
            card = DeviceCard(did, self._ctl, self.devices_grid)
            card.selected.connect(self._state.set_active_device)
            card.connectRequested.connect(self._on_connect)
            card.disconnectRequested.connect(self._on_disconnect)
            card.detailsRequested.connect(self._on_details)
            cards.append(card)
        self.devices_grid.set_items(cards)
        self.resources_grid.set_items([ResourceSummaryCard(did, self._ctl, self.resources_grid) for did in ids])
        self.animate_sections(cards)
        self._refresh_kpis()

    def _on_connect(self, device_id: str) -> None:
        ui = UiActions.instance()
        if ui:
            ui.prompt_connect(device_id)

    def _on_disconnect(self, device_id: str) -> None:
        ui = UiActions.instance()
        if ui:
            ui.confirm_disconnect(device_id)

    def _on_details(self, device_id: str) -> None:
        self._state.set_active_device(device_id)
        self._navigate("monitoring")

    @Slot()
    def _refresh_kpis(self, *_args) -> None:
        devs = self._state.devices
        reach = sum(1 for d in devs if self._state.get_net_state(d.id)[0] == NetState.REACHABLE)
        self.kpi_total.set_value(len(devs))
        self.kpi_reach.set_value(reach, subtitle=f"de {len(devs)}")
        self.kpi_auth.set_value(self._state.authenticated_count, subtitle=f"de {len(devs)}")
        self.kpi_alerts.set_value(len(self._state.alerts))

    @Slot()
    def _refresh_hero(self, *_args) -> None:
        ident = self._state.identity
        if ident is None:
            self.hero.set_greeting(
                "Bienvenido a KOMODO",
                "Identifícate para empezar a operar sobre los equipos del laboratorio.",
            )
            self.hero.primary_btn.setEnabled(False)
            self.hero.primary_btn.setToolTip("Identifícate primero")
        else:
            first = ident.full_name.split()[0] if ident.full_name.split() else ident.full_name
            self.hero.set_greeting(
                f"Hola, {first}",
                f"{ident.student_id} · Grupo {ident.group} · Sesión {ident.session_id}",
            )
            self.hero.primary_btn.setEnabled(True)
            self.hero.primary_btn.setToolTip("")
