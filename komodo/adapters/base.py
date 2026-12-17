"""Interfaz base y modelos abstractos para los adaptadores de sistema operativo."""

from __future__ import annotations

import ipaddress
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from komodo.services.ssh_backend import CommandRunner


@dataclass
class DiskInfo:
    """Información de almacenamiento por volumen o partición."""

    mount_point: str
    total_bytes: int
    used_bytes: int
    free_bytes: int

    @property
    def total_gib(self) -> float:
        return self.total_bytes / (1024**3)

    @property
    def used_gib(self) -> float:
        return self.used_bytes / (1024**3)

    @property
    def percent_used(self) -> float:
        return (self.used_bytes / self.total_bytes * 100) if self.total_bytes > 0 else 0.0


@dataclass
class ResourceSnapshot:
    """Lectura instantánea de consumo de CPU, RAM y disco (Acción 2)."""

    cpu_percent: float | None
    ram_total_b: int | None
    ram_used_b: int | None
    ram_available_b: int | None
    disks: list[DiskInfo] = field(default_factory=list)
    collected_at: str = ""

    @property
    def ram_percent(self) -> float | None:
        if self.ram_total_b and self.ram_used_b is not None and self.ram_total_b > 0:
            return (self.ram_used_b / self.ram_total_b) * 100
        return None


# ----------------------------------------------------------------------------------------
# Modelos de las acciones 9 a 13 (Monitoreo y Red). Todos los campos que no se puedan
# obtener quedan en None / lista vacía: la interfaz los muestra como «No disponible».
# ----------------------------------------------------------------------------------------


@dataclass
class CpuReading:
    """Medición de uso de CPU durante una ventana de tiempo definida (Acción 9)."""

    percent: float | None                 # uso medio de toda la ventana (0..100)
    window_s: int                         # duración de la ventana pedida, en segundos
    samples: list[float] = field(default_factory=list)   # lecturas de 1 s dentro de la ventana
    per_core: list[float] = field(default_factory=list)  # % por núcleo (solo Linux)
    logical_cores: int | None = None
    load_avg: tuple[float, float, float] | None = None   # carga 1/5/15 min (solo Linux)
    source: str = ""                      # de dónde sale el dato (para explicarlo en la defensa)
    collected_at: str = ""


@dataclass
class MemoryReading:
    """Memoria física y de intercambio (Acción 10). Todas las cifras en bytes."""

    total_b: int | None = None
    used_b: int | None = None             # usada = total − disponible
    available_b: int | None = None
    free_b: int | None = None             # sin ningún uso (Linux: MemFree)
    cache_b: int | None = None            # búfer + caché (Linux); None en Windows
    swap_total_b: int | None = None       # swap (Linux) o archivo de paginación (Windows)
    swap_used_b: int | None = None
    available_source: str = ""            # significado de «disponible» según la fuente
    available_is_estimate: bool = False   # True si el kernel no ofrece MemAvailable
    collected_at: str = ""

    @property
    def percent_used(self) -> float | None:
        if self.total_b and self.used_b is not None:
            return self.used_b / self.total_b * 100
        return None


@dataclass
class VolumeInfo(DiskInfo):
    """Unidad o sistema de archivos con su ubicación explícita (Acción 11)."""

    device: str = ""        # Linux: /dev/mmcblk0p2 · Windows: etiqueta del volumen
    fs_type: str = ""       # ext4, vfat, NTFS…
    kind: str = ""          # «Fijo», «Extraíble»…

    @property
    def percent_used(self) -> float:
        """Mismo criterio que `df`: usado / (usado + disponible)."""
        base = self.used_bytes + self.free_bytes
        if base <= 0:
            base = self.total_bytes
        return (self.used_bytes / base * 100) if base > 0 else 0.0


@dataclass
class ProcessInfo:
    """Un proceso del equipo remoto (Acción 12)."""

    pid: int
    name: str
    cpu_percent: float | None = None      # % del total de CPU del equipo durante la ventana
    memory_b: int | None = None           # Linux: RSS · Windows: conjunto de trabajo
    threads: int | None = None
    cpu_time_s: float | None = None       # CPU acumulada desde que inició el proceso


@dataclass
class ProcessSnapshot:
    """Lista de procesos con los datos necesarios para interpretarla (Acción 12)."""

    items: list[ProcessInfo] = field(default_factory=list)
    logical_cores: int | None = None
    window_s: float | None = None         # ventana real usada para calcular el % de CPU
    source: str = ""
    notes: list[str] = field(default_factory=list)  # métricas que faltan y por qué
    collected_at: str = ""


@dataclass
class NetAddress:
    """Dirección IP con su prefijo (Acción 13)."""

    address: str
    prefix: int | None = None

    @property
    def is_ipv6(self) -> bool:
        return ":" in self.address

    @property
    def mask(self) -> str | None:
        """Máscara decimal (solo IPv4); None si no hay prefijo."""
        if self.is_ipv6 or self.prefix is None:
            return None
        try:
            return str(ipaddress.IPv4Network(f"0.0.0.0/{self.prefix}").netmask)
        except ValueError:
            return None

    def cidr(self) -> str:
        return f"{self.address}/{self.prefix}" if self.prefix is not None else self.address


@dataclass
class NetInterface:
    """Interfaz de red con los datos disponibles; el resto queda vacío (Acción 13)."""

    name: str
    description: str = ""
    mac: str | None = None
    state: str | None = None              # «Activa» / «Inactiva» / None si se desconoce
    addresses: list[NetAddress] = field(default_factory=list)
    gateways: list[str] = field(default_factory=list)
    dns: list[str] = field(default_factory=list)


@dataclass
class NetworkConfig:
    """Configuración de red completa del equipo (Acción 13)."""

    interfaces: list[NetInterface] = field(default_factory=list)
    global_dns: list[str] = field(default_factory=list)   # Linux: DNS del sistema (no por interfaz)
    notes: list[str] = field(default_factory=list)
    source: str = ""
    collected_at: str = ""


@dataclass
class SystemInfoData:
    """Ficha técnica con las especificaciones del equipo consultado (Acción 8)."""

    hostname: str = "No disponible"
    os_name: str = "No disponible"
    os_version: str = "No disponible"
    architecture: str = "No disponible"
    cpu_model: str = "No disponible"
    installed_ram_gib: float | None = None
    installed_ram_bytes: int | None = None
    board_model: str | None = None
    cpu_cores: int | None = None



# --- Acciones 16 a 19: servicios ------------------------------------------------------------


class ServiceState(str, Enum):
    """Estado normalizado de un servicio (el texto real del sistema se conserva aparte)."""

    ACTIVE = "active"
    INACTIVE = "inactive"
    FAILED = "failed"
    TRANSITION = "transition"      # iniciando, deteniéndose, reiniciando
    NOT_FOUND = "not_found"        # el sistema no conoce ese servicio
    UNKNOWN = "unknown"


@dataclass
class ServiceInfo:
    """Estado real de un servicio consultado en el equipo (nunca deducido por puerto)."""

    name: str                              # nombre pedido (p. ej. «ssh», «sshd»)
    display: str = ""                      # descripción que da el sistema
    state: ServiceState = ServiceState.UNKNOWN
    state_raw: str = ""                    # Linux «active (running)» · Windows «Running»
    start_mode: str | None = None          # Linux «enabled»/«disabled» · Windows «Auto»/«Manual»
    pid: int | None = None                 # proceso principal (None o 0 si no hay)
    since_token: str | None = None         # marca opaca que cambia al reiniciarse (Linux)


@dataclass
class ServiceList:
    """Servicios consultados con su origen y avisos (Acción 16)."""

    items: list[ServiceInfo] = field(default_factory=list)
    practice: list[str] = field(default_factory=list)   # nombres de práctica incluidos
    source: str = ""
    notes: list[str] = field(default_factory=list)
    collected_at: str = ""


@dataclass
class ControlResponse:
    """Respuesta cruda de una orden start/stop/restart (el código de salida NO prueba el estado)."""

    command: str                           # instrucción real enviada, para mostrarla
    exit_code: int
    stdout: str = ""
    stderr: str = ""
    permission_denied: bool = False


# --- Acción 20: explorar carpeta ------------------------------------------------------------


class EntryKind(str, Enum):
    FOLDER = "folder"
    FILE = "file"
    SYMLINK = "symlink"
    OTHER = "other"


@dataclass
class FileEntry:
    """Un elemento dentro de la carpeta listada."""

    name: str
    kind: EntryKind
    size_b: int | None = None              # solo archivos
    modified: str | None = None            # «2026-11-30 20:15» (hora del equipo)
    link_target: str | None = None         # solo enlaces: a dónde apuntan (texto)


@dataclass
class FolderListing:
    """Listado de una carpeta ya validada dentro del espacio asignado (Acción 20)."""

    root: str = ""                         # raíz asignada, ya resuelta
    path: str = ""                         # carpeta listada, ya resuelta
    relative: list[str] = field(default_factory=list)
    entries: list[FileEntry] = field(default_factory=list)
    blocked: str | None = None             # motivo si la ruta salía del espacio o no existe
    blocked_code: str | None = None        # outside / not_found / not_dir / no_root
    truncated: bool = False
    source: str = ""
    collected_at: str = ""

@dataclass
class FolderPrepResult:
    """Resultado físico de la preparación de la carpeta del estudiante (Acción 7)."""

    target: str
    base_path: str
    student_folder: str
    items: list[dict[str, Any]] = field(default_factory=list)  # item, status, verified, error
    all_verified: bool = False
    error: str | None = None


# ----------------------------------------------------------------------------------------
# Modelos de las acciones 21 a 25 (operaciones sobre archivos y carpetas del estudiante)
# ----------------------------------------------------------------------------------------


@dataclass
class FileHash:
    """Suma SHA-256 y tamaño de un archivo, calculados EN el equipo donde está el archivo."""

    path: str
    sha256: str | None = None
    size_b: int | None = None
    error: str | None = None       # not-found, not-file, denied o error


@dataclass
class FileOpResponse:
    """Respuesta de una orden de archivos (crear carpetas, copiar, mover)."""

    ok: bool
    code: str = ""                 # "" si ok; exists, not-found, denied, error
    message: str = ""
    command: str = ""              # instrucción real enviada (para evidencias; sin secretos)



@dataclass
class DeleteResult:
    """Resultado de borrar UN elemento (acción 28)."""

    path: str
    ok: bool = False
    error: str | None = None       # not-found, link, not-file, not-dir, not-empty, denied, error


class OSAdapter(ABC):
    """Adaptador abstracto de sistema operativo.

    Desacopla la lógica de negocio de los comandos y formatos concretos de Windows y Linux.
    """

    def __init__(self, runner: CommandRunner) -> None:
        self.runner = runner

    @abstractmethod
    def detect_hostname(self) -> str:
        """Obtiene el nombre de host configurado en el sistema remoto."""
        ...

    @abstractmethod
    def detect_os(self) -> str:
        """Determina si el sistema remoto es Windows o Linux."""
        ...

    @abstractmethod
    def system_info(self) -> SystemInfoData:
        """Consulta especificaciones completas del hardware y sistema (Acción 8)."""
        ...

    @abstractmethod
    def resource_snapshot(self) -> ResourceSnapshot:
        """Recopila CPU, RAM y almacenamiento en una consulta compuesta (Acción 2)."""
        ...

    @abstractmethod
    def cpu_usage(self, window_s: int) -> CpuReading:
        """Mide el uso de CPU durante `window_s` segundos (Acción 9)."""
        ...

    @abstractmethod
    def memory_info(self) -> MemoryReading:
        """Consulta memoria total, usada y disponible (Acción 10)."""
        ...

    @abstractmethod
    def storage_info(self) -> list[VolumeInfo]:
        """Lista unidades o sistemas de archivos con su capacidad (Acción 11)."""
        ...

    @abstractmethod
    def process_list(self) -> ProcessSnapshot:
        """Lista procesos con PID, nombre y consumo disponible (Acción 12)."""
        ...

    @abstractmethod
    def network_config(self) -> NetworkConfig:
        """Consulta interfaces, IP, MAC, prefijo, puerta de enlace y DNS (Acción 13)."""
        ...

    @abstractmethod
    def service_status(self, names: list[str]) -> list[ServiceInfo]:
        """Consulta el estado real de los servicios indicados (Acciones 16 a 19)."""
        ...

    @abstractmethod
    def service_control(self, action: str, name: str, use_sudo: bool = False) -> ControlResponse:
        """Envía `start`, `stop` o `restart` a un servicio ya validado (Acciones 17 a 19)."""
        ...

    @abstractmethod
    def describe_service_control(self, action: str, name: str, use_sudo: bool = False) -> str:
        """Texto de la instrucción real, para mostrarla antes de ejecutarla."""
        ...

    @abstractmethod
    def list_folder(self, root: str, relative: list[str]) -> FolderListing:
        """Lista una carpeta dentro de `root` validando su ruta efectiva (Acción 20)."""
        ...

    @abstractmethod
    def file_hashes(self, paths: list[str]) -> dict[str, FileHash]:
        """SHA-256 y tamaño de cada archivo, calculados en el equipo (Acciones 22 a 26)."""
        ...

    @abstractmethod
    def make_dirs(self, paths: list[str]) -> FileOpResponse:
        """Crea carpetas (y sus padres) ya validadas dentro del espacio del estudiante (Acciones 21 y 25)."""
        ...

    @abstractmethod
    def copy_files(self, pairs: list[tuple[str, str]], overwrite: bool = False) -> FileOpResponse:
        """Copia archivos dentro del equipo, conservando el original (Acciones 24 y 25)."""
        ...

    def list_reveal(self, path: str) -> FolderListing:
        """Acción 31: lista (solo lectura) una carpeta cualquiera. Solo lo implementa el adaptador de Windows."""
        return FolderListing(blocked="Esta función solo existe para el equipo Windows autorizado.",
                             blocked_code="unsupported", path=path)

    @abstractmethod
    def delete_paths(self, items: list[tuple[str, str]]) -> dict[str, DeleteResult]:
        """Borra archivos («f») o carpetas VACÍAS («d»); nunca sigue enlaces. Devuelve un resultado por ruta."""

    @abstractmethod
    def move_file(self, source: str, target: str, overwrite: bool = False) -> FileOpResponse:
        """Renombra/mueve un archivo dentro del equipo (cierre de copias y transferencias)."""
        ...


    @abstractmethod
    def privilege_level(self) -> str:
        """Determina de mejor esfuerzo el nivel de privilegio del usuario actual."""
        ...

    @abstractmethod
    def prepare_student_folder(
        self,
        base_dir: str,
        student_id: str,
        id_txt_content: str,
        subfolders: list[str],
    ) -> FolderPrepResult:
        """Crea la estructura física de carpetas y archivos en el destino (Acción 7)."""
        ...
