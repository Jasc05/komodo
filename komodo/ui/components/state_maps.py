"""Traducción de estados del dominio a texto y variante visual de las píldoras."""

from __future__ import annotations

from komodo.core.models import Device, InventoryState, NetState, SessionState


def inventory_state(device: Device) -> InventoryState:
    return InventoryState.REGISTERED if device.ip.strip() else InventoryState.INCOMPLETE


def inventory_pill(device: Device) -> tuple[str, str, bool]:
    """(texto, variante, late)"""
    if inventory_state(device) == InventoryState.REGISTERED:
        return "Registrado", "info", False
    return "Sin IP", "warning", False


def net_pill(state: NetState, latency_ms: int = 0) -> tuple[str, str, bool]:
    if state == NetState.REACHABLE:
        return f"Alcanzable · {latency_ms} ms", "success", False
    if state == NetState.PORT_CLOSED:
        return "Puerto cerrado", "warning", False
    if state == NetState.NO_RESPONSE:
        return "Sin respuesta", "error", False
    if state == NetState.UNRESOLVED:
        return "No se resuelve", "warning", False
    if state == NetState.PROBING:
        return "Verificando…", "info", True
    return "Sin verificar", "neutral", False


def session_pill(state: SessionState) -> tuple[str, str, bool]:
    if state == SessionState.AUTHENTICATED:
        return "Autenticada", "success", False
    if state == SessionState.CONNECTING:
        return "Conectando…", "info", True
    if state == SessionState.AUTH_ERROR:
        return "Error de acceso", "error", False
    if state == SessionState.SESSION_LOST:
        return "Sesión perdida", "warning", False
    return "No autenticada", "neutral", False


def relative_time(seconds: float) -> str:
    """Texto relativo corto: «hace 5 s», «hace 2 min»."""
    s = max(0, int(seconds))
    if s < 5:
        return "ahora mismo"
    if s < 60:
        return f"hace {s} s"
    if s < 3600:
        return f"hace {s // 60} min"
    return f"hace {s // 3600} h"
