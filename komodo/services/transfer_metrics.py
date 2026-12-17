"""Indicadores de una transferencia (acciones 22, 23 y 31), calculados con las fórmulas del enunciado.

`TransferMonitor` lo actualiza el hilo de trabajo (solo suma bytes y cambia el estado) y la interfaz
lo lee cada pocos cientos de milisegundos con `snapshot()`. Así no se inunda de señales a la interfaz
y los cálculos viven en un único lugar, sin depender de Qt y fáciles de probar con un reloj falso.

Unidades: «MB/s» son millones de bytes por segundo (1 MB = 1 000 000 bytes), no MiB/s.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum

CURRENT_WINDOW_S = 1.5  # ventana reciente para la velocidad actual
MIN_ETA_BYTES = 1       # bytes mínimos transferidos antes de estimar el tiempo restante


class TransferState(Enum):
    CONNECTING = "Conectando"
    TRANSFERRING = "Transfiriendo"
    VERIFYING = "Verificando"
    COMPLETED = "Completado"
    CANCELLED = "Cancelado"
    ERROR = "Error"

    @property
    def is_final(self) -> bool:
        return self in (TransferState.COMPLETED, TransferState.CANCELLED, TransferState.ERROR)


@dataclass(frozen=True)
class TransferSnapshot:
    """Lectura coherente de todos los indicadores en un instante."""

    state: TransferState
    total_bytes: int | None        # None si aún no se conoce
    done_bytes: int
    percent: float | None          # None si el total no se conoce todavía
    speed_now_bps: float | None    # bytes/s en la ventana reciente; None sin medición válida
    speed_avg_bps: float | None    # bytes totales / tiempo de transferencia; None sin medición válida
    elapsed_s: float               # desde el inicio efectivo de la transferencia
    eta_s: float | None            # None = «calculando…»
    verify_s: float                # tiempo de verificación, separado del de transferencia
    connect_s: float               # tiempo de preparación (conexión, hash de origen), separado


def percent_of(done: int, total: int | None, finished: bool = False) -> float | None:
    """Porcentaje = bytes transferidos / total × 100, sin dividir entre cero en archivos vacíos."""
    if total is None:
        return None
    if total <= 0:
        return 100.0 if finished else 0.0
    return min(100.0, done * 100.0 / total)


def rate_of(delta_bytes: int, delta_s: float) -> float | None:
    """Bytes por segundo; None si el intervalo no permite una medición válida."""
    if delta_s <= 0 or delta_bytes < 0:
        return None
    return delta_bytes / delta_s


def eta_of(pending_bytes: int, speed_bps: float | None) -> float | None:
    """Tiempo restante = bytes pendientes / velocidad; None («calculando») sin velocidad válida."""
    if speed_bps is None or speed_bps <= 0:
        return None
    return max(0.0, pending_bytes / speed_bps)


class TransferMonitor:
    """Acumulador seguro entre hilos de los datos de una transferencia."""

    def __init__(self, clock: Callable[[], float] = time.perf_counter, window_s: float = CURRENT_WINDOW_S) -> None:
        self._clock = clock
        self._window_s = window_s
        self._lock = threading.Lock()
        self._state = TransferState.CONNECTING
        self._total: int | None = None
        self._done = 0
        self._created = clock()
        self._started: float | None = None      # inicio efectivo de la transferencia de datos
        self._ended: float | None = None        # fin de la transferencia de datos
        self._verify_started: float | None = None
        self._verify_ended: float | None = None
        self._samples: deque[tuple[float, int]] = deque()
        self.file_name = ""
        self.source = ""
        self.destination = ""
        self.message = ""

    # ------------------------------------------------------------------ escritura (hilo de trabajo)

    def set_state(self, state: TransferState, message: str = "") -> None:
        with self._lock:
            now = self._clock()
            if state == TransferState.VERIFYING:
                self._ended = self._ended or now
                self._verify_started = self._verify_started or now
            elif state.is_final:
                self._ended = self._ended or now
                if self._verify_started is not None:
                    self._verify_ended = self._verify_ended or now
            self._state = state
            if message:
                self.message = message

    def describe(self, file_name: str, source: str, destination: str, total: int | None) -> None:
        with self._lock:
            self.file_name, self.source, self.destination = file_name, source, destination
            self._total = total

    def start_transfer(self, total: int | None = None) -> None:
        """Marca el inicio efectivo de los datos (después de conectar y calcular sumas de origen)."""
        with self._lock:
            now = self._clock()
            self._started = now
            self._samples.clear()
            self._samples.append((now, 0))
            if total is not None:
                self._total = total
            self._state = TransferState.TRANSFERRING

    def add_bytes(self, count: int) -> None:
        with self._lock:
            self._done += max(0, count)
            now = self._clock()
            self._samples.append((now, self._done))
            while len(self._samples) > 2 and now - self._samples[1][0] > self._window_s:
                self._samples.popleft()

    # ------------------------------------------------------------------ lectura (hilo de interfaz)

    @property
    def state(self) -> TransferState:
        with self._lock:
            return self._state

    def snapshot(self) -> TransferSnapshot:
        with self._lock:
            now = self._clock()
            started = self._started
            transfer_end = self._ended or now
            elapsed = max(0.0, transfer_end - started) if started is not None else 0.0
            connect = (started - self._created) if started is not None else max(0.0, now - self._created)
            speed_avg = rate_of(self._done, elapsed) if started is not None and self._done > 0 else None
            speed_now: float | None = None
            if started is not None and self._state == TransferState.TRANSFERRING and len(self._samples) >= 2:
                t0, b0 = self._samples[0]
                t1, b1 = self._samples[-1]
                if now - t1 > self._window_s:      # sin datos recientes: la velocidad actual es 0
                    speed_now = 0.0
                else:
                    speed_now = rate_of(b1 - b0, t1 - t0)
            finished = self._state == TransferState.COMPLETED
            pending = (self._total - self._done) if self._total is not None else 0
            eta = None
            if self._state == TransferState.TRANSFERRING and self._total is not None and self._done >= MIN_ETA_BYTES:
                eta = eta_of(pending, speed_now if speed_now else speed_avg)
            if self._state == TransferState.COMPLETED:
                eta = 0.0
            verify = 0.0
            if self._verify_started is not None:
                verify = max(0.0, (self._verify_ended or now) - self._verify_started)
            return TransferSnapshot(
                state=self._state, total_bytes=self._total, done_bytes=self._done,
                percent=percent_of(self._done, self._total, finished), speed_now_bps=speed_now,
                speed_avg_bps=speed_avg, elapsed_s=elapsed, eta_s=eta, verify_s=verify, connect_s=max(0.0, connect),
            )


# ---------------------------------------------------------------------------------------------
# Formato para mostrar (unidades explícitas y consistentes)
# ---------------------------------------------------------------------------------------------


def format_bytes(value: int | float | None) -> str:
    """Tamaño con unidades decimales (1 KB = 1000 B), coherentes con MB/s."""
    if value is None:
        return "No disponible"
    size = float(value)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(size) < 1000 or unit == "TB":
            return f"{int(size)} B" if unit == "B" else f"{size:.2f} {unit}"
        size /= 1000
    return f"{size:.2f} TB"


def format_rate(bps: float | None) -> str:
    """Velocidad en MB/s (millones de bytes por segundo); «—» si no hay medición válida."""
    if bps is None:
        return "—"
    return f"{bps / 1_000_000:.2f} MB/s"


def format_duration(seconds: float | None) -> str:
    """Duración legible; None → «Calculando…» (tiempo restante aún sin medición válida)."""
    if seconds is None:
        return "Calculando…"
    if seconds < 1:
        return f"{seconds * 1000:.0f} ms"
    if seconds < 60:
        return f"{seconds:.1f} s"
    minutes, secs = divmod(int(round(seconds)), 60)
    if minutes < 60:
        return f"{minutes} min {secs:02d} s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours} h {minutes:02d} min"
