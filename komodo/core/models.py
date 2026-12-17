"""Modelos de datos y enumeraciones del dominio de KOMODO."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any


class OSKind(str, Enum):
    """Sistemas operativos soportados en el laboratorio."""

    WINDOWS = "windows"
    LINUX = "linux"


# Protocolo de administración remota de un equipo
PROTO_SSH = "ssh"      # Linux: OpenSSH (TCP 22) + SFTP
PROTO_PSRP = "psrp"    # Windows: PowerShell Remoting sobre WinRM (TCP 5985) + SMB (TCP 445) para archivos

DEFAULT_PORT_SSH = 22
DEFAULT_PORT_WINRM = 5985
DEFAULT_PORT_SMB = 445


class NetState(str, Enum):
    """Estado de disponibilidad de red (resultado de sonda TCP)."""

    REACHABLE = "reachable"          # Conexión aceptada (con latencia en ms)
    PORT_CLOSED = "port_closed"      # El equipo respondió pero el puerto rechazó
    NO_RESPONSE = "no_response"      # Tiempo agotado (NO significa apagado)
    UNRESOLVED = "unresolved"        # Falla de resolución DNS o nombre inválido
    UNVERIFIED = "unverified"        # Aún no se ha probado
    PROBING = "probing"              # Comprobación en curso


class SessionState(str, Enum):
    """Estado de la sesión autenticada (SSH o PSRP)."""

    AUTHENTICATED = "authenticated"          # Sesión SSH activa y destino verificado
    NOT_AUTHENTICATED = "not_authenticated"  # Sin sesión iniciada
    CONNECTING = "connecting"                # Negociando el protocolo o autenticando
    AUTH_ERROR = "auth_error"                # Credenciales o clave de host rechazadas
    SESSION_LOST = "session_lost"            # Se cayó la conexión establecida


class InventoryState(str, Enum):
    """Estado en el inventario de equipos."""

    REGISTERED = "registered"
    INCOMPLETE = "incomplete"


@dataclass
class Device:
    """Representación de un equipo del laboratorio en el inventario."""

    id: str
    name: str
    ip: str
    port: int = DEFAULT_PORT_SSH          # puerto de administración: SSH (22) o WinRM/PSRP (5985)
    os_kind: OSKind = OSKind.LINUX
    suggested_user: str = "semestral"
    description: str = ""
    is_seed: bool = False                 # Si es uno de los 4 equipos semilla protegidos
    protocol: str = ""                    # «ssh» o «psrp»; vacío = el habitual del sistema operativo
    smb_port: int = DEFAULT_PORT_SMB      # SMB para los archivos de Windows
    service_port: int = 0                 # puerto TCP del servicio de práctica (0 = no definido)

    @property
    def transport(self) -> str:
        """Protocolo efectivo: PSRP para Windows y SSH para Linux, salvo que el inventario diga otra cosa."""
        if self.protocol in (PROTO_SSH, PROTO_PSRP):
            return self.protocol
        return PROTO_PSRP if self.os_kind == OSKind.WINDOWS else PROTO_SSH

    @property
    def uses_psrp(self) -> bool:
        return self.transport == PROTO_PSRP

    @property
    def protocol_label(self) -> str:
        return "PSRP/WinRM" if self.uses_psrp else "SSH"

    def to_dict(self) -> dict[str, Any]:
        """Serializa a diccionario JSON seguro (sin credenciales)."""
        return {
            "id": self.id,
            "name": self.name,
            "ip": self.ip,
            "port": self.port,
            "os_kind": self.os_kind.value,
            "suggested_user": self.suggested_user,
            "description": self.description,
            "is_seed": self.is_seed,
            "protocol": self.transport,
            "smb_port": self.smb_port,
            "service_port": self.service_port,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Device:
        """Construye un Device a partir de un diccionario (acepta inventarios de versiones anteriores)."""
        os_raw = str(data.get("os_kind", "linux")).lower()
        os_kind = OSKind.WINDOWS if os_raw == "windows" else OSKind.LINUX
        default_port = DEFAULT_PORT_WINRM if os_kind == OSKind.WINDOWS else DEFAULT_PORT_SSH
        port = int(data.get("port", default_port))
        protocol = str(data.get("protocol", "") or "").lower()
        if protocol not in (PROTO_SSH, PROTO_PSRP):
            # Inventario antiguo sin protocolo: un Windows en el 22 se administraba por SSH; en 5985/5986, por PSRP
            if os_kind == OSKind.WINDOWS:
                protocol = PROTO_SSH if port == DEFAULT_PORT_SSH else PROTO_PSRP
            else:
                protocol = PROTO_SSH
        return cls(
            id=str(data.get("id", data.get("name", ""))),
            name=str(data.get("name", "")),
            ip=str(data.get("ip", "")),
            port=port,
            os_kind=os_kind,
            suggested_user=str(data.get("suggested_user", "semestral")),
            description=str(data.get("description", "")),
            is_seed=bool(data.get("is_seed", False)),
            protocol=protocol,
            smb_port=int(data.get("smb_port", DEFAULT_PORT_SMB) or DEFAULT_PORT_SMB),
            service_port=int(data.get("service_port", 0) or 0),
        )


@dataclass
class StudentIdentity:
    """Identidad del estudiante que opera el sistema en la sesión actual."""

    full_name: str
    group: str
    student_id: str
    validated_by_teacher: bool = False
    session_id: str = ""


@dataclass
class Credentials:
    """Contenedor de credenciales en memoria con limpieza segura."""

    username: str
    password: str | None

    def __repr__(self) -> str:
        # Prevenir que la contraseña se filtre en logs o trazas de depuración
        return f"Credentials(username={self.username!r}, password='***')"

    def wipe(self) -> None:
        """Limpia la contraseña de la memoria tan pronto como termina el uso."""
        self.password = None
