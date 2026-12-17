"""Acción 13: configuración de red por interfaz (IP, MAC, máscara/prefijo, puerta de enlace, DNS)."""

from __future__ import annotations

from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget
from qfluentwidgets import CaptionLabel, SimpleCardWidget, StrongBodyLabel

from komodo.adapters.base import NetInterface, NetworkConfig
from komodo.core.controller import AppController
from komodo.core.models import Device, OSKind
from komodo.ui.components.info_row import InfoRow
from komodo.ui.components.metric_panel import MetricPanel
from komodo.ui.components.status_pill import StatusPill
from komodo.ui.theme import tokens


class InterfaceCard(SimpleCardWidget):
    """Una interfaz con sus campos; lo que no existe se muestra como «No disponible»."""

    FIELDS = (
        ("mac", "Dirección MAC"),
        ("ipv4", "IPv4"),
        ("mask", "Máscara / prefijo"),
        ("ipv6", "IPv6"),
        ("gateway", "Puerta de enlace"),
        ("dns", "DNS"),
    )

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(4)
        head = QHBoxLayout()
        self.name_label = StrongBodyLabel("", self)
        self.desc_label = CaptionLabel("", self)
        self.desc_label.setTextColor(tokens.LIGHT_PALETTE.text_secondary, tokens.DARK_PALETTE.text_secondary)
        self.pill = StatusPill("Desconocido", "neutral", self)
        head.addWidget(self.name_label)
        head.addWidget(self.desc_label, 1)
        head.addWidget(self.pill)
        lay.addLayout(head)
        self.rows: dict[str, InfoRow] = {}
        for key, label in self.FIELDS:
            row = InfoRow(label, self, mono=True)
            self.rows[key] = row
            lay.addWidget(row)

    def set_interface(self, iface: NetInterface, global_dns: list[str]) -> None:
        self.name_label.setText(iface.name)
        self.desc_label.setText(iface.description)
        if iface.state == "Activa":
            self.pill.set_status("Activa", "success")
        elif iface.state == "Inactiva":
            self.pill.set_status("Inactiva", "warning")
        else:
            self.pill.set_status("Estado desconocido", "neutral")
        v4 = [a for a in iface.addresses if not a.is_ipv6]
        v6 = [a for a in iface.addresses if a.is_ipv6]
        dns = list(iface.dns)
        dns_tip = ""
        if not dns and global_dns:
            dns, dns_tip = list(global_dns), "DNS global del sistema (en Linux no se asigna por interfaz)."
            dns = [*dns, "(DNS global del sistema)"]
        masks = [f"{a.mask} (/{a.prefix})" for a in v4 if a.mask] + [f"/{a.prefix} (IPv6)" for a in v6 if a.prefix is not None]
        values = {
            "mac": iface.mac,
            "ipv4": "\n".join(a.address for a in v4) or None,
            "mask": "\n".join(masks) or None,
            "ipv6": "\n".join(a.address for a in v6) or None,
            "gateway": "\n".join(iface.gateways) or None,
            "dns": "\n".join(dns) or None,
        }
        tips = {
            "mac": "Esta interfaz no informa dirección MAC.",
            "ipv4": "La interfaz no tiene dirección IPv4.",
            "mask": "Sin máscara porque no hay dirección.",
            "ipv6": "La interfaz no tiene dirección IPv6.",
            "gateway": "Sin puerta de enlace por defecto en esta interfaz.",
            "dns": "Sin servidores DNS configurados.",
        }
        for key, row in self.rows.items():
            row.set_value(values[key], dns_tip if key == "dns" and values[key] else tips[key])

    def update_style(self) -> None:
        self.desc_label.setTextColor(tokens.LIGHT_PALETTE.text_secondary, tokens.DARK_PALETTE.text_secondary)


class NetworkConfigPanel(MetricPanel):
    def __init__(self, controller: AppController, on_connect, parent: QWidget | None = None) -> None:
        super().__init__(controller, 13, on_connect, "Conecta {name} para consultar su configuración de red.", parent)
        self.toolbar.addStretch(1)
        self._cards: list[InterfaceCard] = []
        self.header_label = CaptionLabel("", self.body)
        self.body_layout.addWidget(self.header_label)
        self.refresh()

    def run_query(self, device_id: str) -> None:
        self._ctl.query_network_config(device_id)

    def render(self, device: Device, data: NetworkConfig) -> None:
        count = len(data.interfaces)
        self.header_label.setText(
            f"{count} {'interfaces' if count != 1 else 'interfaz'} (se omite la interfaz de loopback). "
            + (" ".join(data.notes) if data.notes else "")
        )
        while len(self._cards) < count:
            card = InterfaceCard(self.body)
            self._cards.append(card)
            self.body_layout.addWidget(card)
        for index, card in enumerate(self._cards):
            card.setVisible(index < count)
            if index < count:
                card.set_interface(data.interfaces[index], data.global_dns)

    def interpretation(self, device: Device) -> str:
        data = self._state.get_metric(13, device.id)
        source = f"Fuente: {data.source}. " if data is not None and data.source else ""
        if device.os_kind == OSKind.WINDOWS:
            how = "Cómo contrastarlo: `ipconfig /all`."
        else:
            how = "Cómo contrastarlo: `ip addr`, `ip route` y `cat /etc/resolv.conf`."
        return source + how

    def update_style(self) -> None:
        super().update_style()
        for card in self._cards:
            card.update_style()
