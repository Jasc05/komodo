"""Consultas de monitoreo: CPU, RAM, almacenamiento y procesos (acciones 9 a 12)."""

from __future__ import annotations

from komodo.adapters.base import CpuReading, MemoryReading, NetworkConfig, ProcessSnapshot
from komodo.core.models import Device
from komodo.core.results import OperationResult
from komodo.core.tasks import CancelToken
from komodo.services.remote_query import run_remote_query

# Ventana de medición de CPU permitida (segundos): una lectura por segundo
CPU_WINDOW_MIN_S = 1
CPU_WINDOW_MAX_S = 10


def clamp_cpu_window(window_s: int) -> int:
    """Limita la ventana a un entero seguro (el valor se inserta en el comando remoto)."""
    try:
        value = int(window_s)
    except (TypeError, ValueError):
        value = 2
    return max(CPU_WINDOW_MIN_S, min(CPU_WINDOW_MAX_S, value))


class MonitorService:
    """Una función por acción; todas devuelven OperationResult y nunca lanzan excepciones."""

    @classmethod
    def query_cpu(
        cls, device: Device, window_s: int = 2, cancel_token: CancelToken | None = None
    ) -> OperationResult:
        """Acción 9: mide el uso de CPU durante `window_s` segundos."""
        window = clamp_cpu_window(window_s)
        return run_remote_query(
            device, 9, lambda adapter: adapter.cpu_usage(window),
            is_usable=lambda r: isinstance(r, CpuReading) and r.percent is not None,
            unusable_hint="No se pudo leer el contador de CPU del sistema (/proc/stat o WMI).",
            cancel_token=cancel_token,
        )

    @classmethod
    def query_memory(cls, device: Device, cancel_token: CancelToken | None = None) -> OperationResult:
        """Acción 10: memoria total, usada y disponible."""
        return run_remote_query(
            device, 10, lambda adapter: adapter.memory_info(),
            is_usable=lambda r: isinstance(r, MemoryReading) and r.total_b is not None,
            unusable_hint="No se pudo leer /proc/meminfo ni Win32_OperatingSystem.",
            cancel_token=cancel_token,
        )

    @classmethod
    def query_storage(cls, device: Device, cancel_token: CancelToken | None = None) -> OperationResult:
        """Acción 11: capacidad, usado y libre de cada unidad."""
        return run_remote_query(
            device, 11, lambda adapter: adapter.storage_info(),
            is_usable=lambda r: bool(r),
            unusable_hint="No se encontraron unidades (df o Win32_LogicalDisk no devolvieron datos).",
            cancel_token=cancel_token,
        )

    @classmethod
    def query_processes(cls, device: Device, cancel_token: CancelToken | None = None) -> OperationResult:
        """Acción 12: lista de procesos con PID, nombre y consumo."""
        return run_remote_query(
            device, 12, lambda adapter: adapter.process_list(),
            is_usable=lambda r: isinstance(r, ProcessSnapshot) and bool(r.items),
            unusable_hint="No se pudo leer /proc ni Win32_Process.",
            cancel_token=cancel_token,
        )

    @classmethod
    def query_network_config(cls, device: Device, cancel_token: CancelToken | None = None) -> OperationResult:
        """Acción 13: interfaces, IP, MAC, prefijo, puerta de enlace y DNS."""
        return run_remote_query(
            device, 13, lambda adapter: adapter.network_config(),
            is_usable=lambda r: isinstance(r, NetworkConfig) and bool(r.interfaces),
            unusable_hint="No se pudo leer la configuración de red (comando ip o CIM).",
            cancel_token=cancel_token,
        )
