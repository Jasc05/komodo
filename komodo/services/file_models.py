"""Resultados tipados de las acciones 21 a 25 (la interfaz los muestra tal cual, sin inventar datos)."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from komodo.adapters.base import EntryKind, FileEntry


class Collision(Enum):
    """Qué hacer si el nombre de destino ya existe."""

    ASK = "ask"              # no se envía nada: se devuelve NEEDS_DECISION y la interfaz pregunta
    OVERWRITE = "overwrite"
    RENAME = "rename"        # se elige un nombre libre: «informe (1).txt»


class FileOutcome(Enum):
    COMPLETED = "completado"
    NEEDS_DECISION = "requiere decisión"
    CANCELLED = "cancelado"
    FAILED = "falló"
    INTEGRITY_FAILED = "integridad no coincide"


@dataclass
class FolderCreation:
    """Acción 21."""

    name: str
    path: str = ""                   # ruta real en el equipo
    created: bool = False
    existed: bool = False            # ya existía: no se tocó nada
    confirmed: bool = False          # se volvió a listar y la carpeta aparece
    command: str = ""


@dataclass
class TransferResult:
    """Acciones 22 y 23: resumen de transferencia con los indicadores del enunciado."""

    direction: str                   # "send", "receive" o "reveal" (acción 31)
    device: str
    file_name: str
    source: str
    destination: str
    outcome: FileOutcome
    size_b: int | None = None
    bytes_done: int = 0
    sha_source: str | None = None
    sha_destination: str | None = None
    verified: bool = False           # solo True si se compararon ambas sumas
    speed_avg_bps: float | None = None
    transfer_s: float = 0.0
    connect_s: float = 0.0
    verify_s: float = 0.0
    final_name: str = ""
    overwritten: bool = False
    renamed: bool = False
    existing: FileEntry | None = None    # elemento que ya ocupaba el nombre (NEEDS_DECISION)
    suggested_name: str = ""
    partial_left: str = ""               # ruta de un temporal que no se pudo borrar
    remote_logged: bool = False
    original_kept: bool | None = None    # acción 31: el original sigue igual tras la descarga (misma suma)
    origin_folder: str = ""              # acción 31: carpeta revelada por el docente
    notes: list[str] = field(default_factory=list)


@dataclass
class CopyResult:
    """Acción 24."""

    device: str
    source: str
    destination: str
    outcome: FileOutcome
    final_name: str = ""
    size_b: int | None = None
    sha_source_before: str | None = None
    sha_source_after: str | None = None
    sha_copy: str | None = None
    original_kept: bool = False
    verified: bool = False
    overwritten: bool = False
    renamed: bool = False
    existing: FileEntry | None = None
    suggested_name: str = ""
    notes: list[str] = field(default_factory=list)


@dataclass
class BackupItem:
    path: str                        # relativa a la carpeta respaldada, con «/»
    size_b: int
    sha_source: str | None = None
    sha_backup: str | None = None

    @property
    def matches(self) -> bool:
        return bool(self.sha_source) and self.sha_source == self.sha_backup


@dataclass
class BackupResult:
    """Acción 25."""

    device: str
    source_label: str                # carpeta respaldada, relativa al espacio del estudiante
    backup_name: str
    backup_path: str = ""
    manifest_path: str = ""
    created_at: str = ""
    items: list[BackupItem] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)   # enlaces, nombres no permitidos, el propio respaldo
    total_bytes: int = 0
    manifest_written: bool = False
    verified: bool = False           # todas las sumas del respaldo coinciden con las del origen
    outcome: FileOutcome = FileOutcome.COMPLETED
    notes: list[str] = field(default_factory=list)

    @property
    def mismatches(self) -> list[BackupItem]:
        return [i for i in self.items if not i.matches]


# ---------------------------------------------------------------------------------------------
# Acciones 26 a 28
# ---------------------------------------------------------------------------------------------


@dataclass
class TempItem:
    """Un elemento dentro de «Temporales» tal como lo vio el análisis (acción 27)."""

    path: str                        # relativo a Temporales, con «/»
    kind: EntryKind
    size_b: int = 0
    modified: str | None = None
    deletable: bool = True
    reason: str = ""                 # por qué no se puede borrar (enlace, nombre no permitido…)


@dataclass
class TempAnalysis:
    """Acción 27: listado de candidatos SIN modificar nada."""

    device: str
    folder: str = "Temporales"
    real_path: str = ""
    items: list[TempItem] = field(default_factory=list)
    truncated: bool = False
    collected_at: str = ""
    notes: list[str] = field(default_factory=list)

    @property
    def files(self) -> list[TempItem]:
        return [i for i in self.items if i.kind == EntryKind.FILE]

    @property
    def folders(self) -> list[TempItem]:
        return [i for i in self.items if i.kind == EntryKind.FOLDER]

    @property
    def total_bytes(self) -> int:
        return sum(i.size_b for i in self.files)


@dataclass
class TempFailure:
    path: str
    reason: str


@dataclass
class CleanupResult:
    """Acción 28: qué se pidió, qué se borró de verdad, qué falló y cuánto espacio se liberó."""

    device: str
    requested: int = 0
    deleted: list[str] = field(default_factory=list)
    failed: list[TempFailure] = field(default_factory=list)
    skipped: list[TempFailure] = field(default_factory=list)   # revalidación: ya no coincide con el análisis
    bytes_before: int = 0
    bytes_after: int = 0
    files_before: int = 0
    files_after: int = 0
    reported_deleted_bytes: int = 0
    collected_at: str = ""
    command: str = ""

    @property
    def freed_bytes(self) -> int:
        """Espacio efectivamente liberado: diferencia medida en «Temporales» antes y después."""
        return max(0, self.bytes_before - self.bytes_after)

    @property
    def all_ok(self) -> bool:
        return not self.failed and not self.skipped and len(self.deleted) == self.requested


@dataclass
class RestoreItem:
    """Acción 26: un archivo del respaldo y su comparación."""

    path: str                              # relativo a la carpeta respaldada
    size_b: int = 0
    sha_manifest: str | None = None        # SHA-256 del origen registrado en el manifiesto
    sha_backup: str | None = None          # SHA-256 actual del archivo dentro del respaldo
    sha_restored: str | None = None        # SHA-256 del archivo recuperado
    sha_original: str | None = None        # SHA-256 actual del original (si todavía existe)
    original: str = "no comparado"         # igual · modificado · no existe · no comparado
    in_manifest: bool = True

    @property
    def integrity_ok(self) -> bool:
        """Lo recuperado coincide con lo que hay en el respaldo Y con lo que el manifiesto registró."""
        return bool(self.sha_restored) and self.sha_restored == self.sha_backup and (
            not self.in_manifest or self.sha_restored == self.sha_manifest)


@dataclass
class RestoreResult:
    device: str
    backup_name: str
    restore_rel: str = ""                  # carpeta de restauración (relativa al espacio del estudiante)
    restore_path: str = ""
    origin_label: str = ""                 # carpeta que se respaldó, según el manifiesto
    backup_date: str = ""
    items: list[RestoreItem] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)   # en el manifiesto pero ausentes del respaldo
    extras: list[str] = field(default_factory=list)    # en el respaldo pero ausentes del manifiesto
    comparison_written: bool = False
    verified: bool = False
    originals_untouched: bool = True
    outcome: FileOutcome = FileOutcome.COMPLETED
    notes: list[str] = field(default_factory=list)

    @property
    def total_bytes(self) -> int:
        return sum(i.size_b for i in self.items)

    @property
    def mismatches(self) -> list[RestoreItem]:
        return [i for i in self.items if not i.integrity_ok]

    @property
    def changed_originals(self) -> list[RestoreItem]:
        return [i for i in self.items if i.original in ("modificado", "no existe")]
