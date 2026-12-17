"""Formato de cifras para la interfaz: unidades siempre explícitas (GiB, MiB, ms, %)."""

from __future__ import annotations

GIB = 1024**3
MIB = 1024**2
KIB = 1024


def fmt_bytes(value: int | None) -> str:
    """Bytes en la unidad binaria más legible (GiB, MiB, KiB o B)."""
    if value is None:
        return "No disponible"
    if value >= GIB:
        return f"{value / GIB:.2f} GiB"
    if value >= MIB:
        return f"{value / MIB:.1f} MiB"
    if value >= KIB:
        return f"{value / KIB:.0f} KiB"
    return f"{value} B"


def exact_bytes(value: int | None) -> str:
    """Bytes exactos con separador de miles (para tooltips)."""
    return "" if value is None else f"{value:,} bytes".replace(",", " ")


def fmt_percent(value: float | None) -> str:
    return "No disponible" if value is None else f"{value:.1f} %"


def fmt_ms(value: float | None) -> str:
    """Milisegundos: 1 decimal si es menor a 10 ms, entero si no."""
    if value is None:
        return "—"
    return f"{value:.1f} ms" if value < 10 else f"{value:.0f} ms"
