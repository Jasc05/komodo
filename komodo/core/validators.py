"""Validadores de entrada del usuario y seguridad en rutas e identificadores."""

from __future__ import annotations

import ipaddress
import re

# Nombres de dispositivos reservados por Windows (no permitidos como carpetas)
WINDOWS_RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    "COM1", "COM2", "COM3", "COM4", "COM5", "COM6", "COM7", "COM8", "COM9",
    "LPT1", "LPT2", "LPT3", "LPT4", "LPT5", "LPT6", "LPT7", "LPT8", "LPT9",
}

# Expresiones regulares para validación de formato
STUDENT_ID_REGEX = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{2,31}$")
DEVICE_NAME_REGEX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$")
HOSTNAME_LABEL_REGEX = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")


def validate_student_id(identifier: str) -> tuple[bool, str]:
    """Valida el identificador del estudiante que se usará como nombre de carpeta.

    Reglas:
    - Longitud entre 3 y 32 caracteres.
    - Comienza con una letra.
    - Solo caracteres alfanuméricos ASCII, guion y guion bajo.
    - No permite nombres reservados de Windows (CON, AUX, NUL, COM1...).
    - No permite rutas relativas ('..'), barras ('/', '\\'), dos puntos ni espacios.
    - No puede terminar en punto ni espacio.
    """
    if not identifier:
        return False, "El identificador no puede estar vacío."

    val = identifier.strip()
    if val != identifier:
        return False, "El identificador no puede contener espacios al inicio o al final."

    if val.endswith(".") or val.endswith(" "):
        return False, "El identificador no puede terminar en punto ni espacio."

    # Comprobar nombres reservados de Windows (sin importar mayúsculas)
    base_name = val.split(".")[0].upper()
    if base_name in WINDOWS_RESERVED_NAMES:
        return False, f"'{val}' es un nombre reservado del sistema operativo."

    if ".." in val or "/" in val or "\\" in val or ":" in val:
        return False, "El identificador no puede contener separadores de ruta ni '..'."

    if not STUDENT_ID_REGEX.match(val):
        return (
            False,
            "Debe iniciar con una letra y tener entre 3 y 32 caracteres "
            "(letras, números, guion y guion bajo). Ejemplo: AMartinez",
        )

    return True, ""


def validate_device_name(name: str) -> tuple[bool, str]:
    """Valida el nombre representativo del equipo en el inventario."""
    if not name:
        return False, "El nombre del equipo no puede estar vacío."

    val = name.strip()
    if len(val) > 63:
        return False, "El nombre del equipo no puede exceder 63 caracteres."

    if not DEVICE_NAME_REGEX.match(val):
        return (
            False,
            "El nombre debe iniciar con letra o número y contener solo "
            "letras, números, puntos, guiones o guiones bajos.",
        )

    return True, ""


def validate_ip_or_host(address: str) -> tuple[bool, str]:
    """Valida que la dirección sea una IPv4, IPv6 o un nombre DNS válido."""
    if not address:
        return False, "La dirección IP o nombre no puede estar vacía."

    val = address.strip()

    # 1. Intentar validar como dirección IP
    try:
        ipaddress.ip_address(val)
        return True, ""
    except ValueError:
        # Si contiene solo dígitos y puntos, era una IPv4 mal formada
        if re.match(r"^[\d.]+$", val):
            return False, "La dirección IPv4 no es válida (los octetos deben estar entre 0 y 255)."

    # 2. Intentar validar como nombre de host DNS
    if len(val) > 253:
        return False, "El nombre de host supera los 253 caracteres."

    labels = val.split(".")
    for label in labels:
        if not label:
            return False, "El nombre de host no puede contener etiquetas vacías."
        if not HOSTNAME_LABEL_REGEX.match(label):
            return (
                False,
                f"La etiqueta '{label}' no es válida en un nombre de dominio DNS.",
            )

    return True, ""


def validate_port(port: int | str) -> tuple[bool, str]:
    """Valida que el puerto esté dentro del rango TCP válido (1..65535)."""
    try:
        p = int(port)
        if 1 <= p <= 65535:
            return True, ""
        return False, "El puerto TCP debe estar entre 1 y 65535."
    except (ValueError, TypeError):
        return False, "El puerto debe ser un número entero válido."


def validate_username(username: str) -> tuple[bool, str]:
    """Valida el nombre de usuario propuesto para la sesión."""
    if not username:
        return False, "El nombre de usuario no puede estar vacío."

    val = username.strip()
    if len(val) > 64:
        return False, "El nombre de usuario no puede superar 64 caracteres."

    # Prevenir caracteres de control
    if any(ord(c) < 32 for c in val):
        return False, "El nombre de usuario contiene caracteres de control no permitidos."

    return True, ""


def validate_remote_base(path: str, windows: bool) -> tuple[bool, str]:
    """Valida la carpeta raíz remota: absoluta, sin caracteres de control ni comillas."""
    p = path.strip()
    if not p:
        return False, "La ruta no puede estar vacía."
    forbidden = set("'\"`$;&|<>\r\n\0")
    if any(c in forbidden for c in p):
        return False, "La ruta contiene caracteres no permitidos."
    if ".." in p.replace("\\", "/").split("/"):
        return False, "La ruta no puede contener «..»."
    if windows:
        if not re.match(r"^[A-Za-z]:\\[^:*?]+$", p):
            return False, "Usa una ruta de Windows como C:\\Laboratorio."
    elif not p.startswith("/") or len(p) < 2:
        return False, "Usa una ruta absoluta de Linux como /srv/laboratorio."
    return True, ""


# --- Servicios (acciones 16 a 19) y rutas dentro del espacio del estudiante (acción 20) ---------

SERVICE_NAME_REGEX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9@_.-]{0,62}$")
MAX_PATH_SEGMENT = 100
MAX_PATH_DEPTH = 6
_FORBIDDEN_SEGMENT_CHARS = set('<>:"/\\|?*')


def validate_service_name(name: str) -> tuple[bool, str]:
    """Nombre de servicio seguro para insertarlo en un comando: letras, números, `@ _ . -`."""
    if not name or not name.strip():
        return False, "Escribe el nombre del servicio."
    if name != name.strip():
        return False, "El nombre del servicio no puede empezar ni terminar con espacios."
    if not SERVICE_NAME_REGEX.match(name):
        return False, "El nombre del servicio solo admite letras, números, punto, guion, guion bajo y @ (máx. 63)."
    return True, ""


def validate_path_segment(segment: str) -> tuple[bool, str]:
    """Un nivel de carpeta dentro del espacio del estudiante (nunca una ruta completa).

    Rechaza `.` y `..`, separadores, `:` (flujos alternos de Windows), caracteres de control,
    nombres reservados de Windows y finales en punto o espacio.
    """
    if not segment:
        return False, "El nombre de la carpeta está vacío."
    if segment in (".", ".."):
        return False, "No se permiten rutas relativas («.» o «..»)."
    if len(segment) > MAX_PATH_SEGMENT:
        return False, f"El nombre supera los {MAX_PATH_SEGMENT} caracteres."
    if any(ord(c) < 32 or ord(c) == 127 for c in segment):
        return False, "El nombre contiene caracteres de control."
    bad = sorted(c for c in set(segment) if c in _FORBIDDEN_SEGMENT_CHARS)
    if bad:
        return False, f"El nombre contiene caracteres no permitidos: {' '.join(bad)}"
    if segment.endswith((".", " ")):
        return False, "El nombre no puede terminar en punto o espacio."
    if segment.split(".")[0].upper() in WINDOWS_RESERVED_NAMES:
        return False, "Ese nombre está reservado por Windows."
    return True, ""


def validate_relative_parts(parts: list[str]) -> tuple[bool, str]:
    """Valida la lista de niveles que se añaden debajo de la carpeta raíz asignada."""
    if len(parts) > MAX_PATH_DEPTH:
        return False, f"La ruta es demasiado profunda (máx. {MAX_PATH_DEPTH} niveles)."
    for part in parts:
        ok, msg = validate_path_segment(part)
        if not ok:
            return False, msg
    return True, ""


_REVEAL_FORBIDDEN = set('<>"|?*')
MAX_REVEAL_PATH = 260


def _reveal_parts_ok(parts: list[str]) -> tuple[bool, str]:
    if any(p in (".", "..") for p in parts):
        return False, "No se permiten «.» ni «..» en la ruta."
    if any(p != p.strip() or p.endswith(".") for p in parts):
        return False, "Un nombre de la ruta termina en espacio o punto, lo cual Windows no admite."
    return True, ""


def validate_reveal_path(
    text: str, hosts: tuple[str, ...] = (), shares: tuple[str, ...] = ()
) -> tuple[bool, str, str]:
    """Carpeta que entrega el docente (acción 31) → (ok, mensaje, ruta normalizada de Windows).

    Formas admitidas:
    - `D:\\Entrega docente\\Prueba`: ruta absoluta con letra de unidad;
    - `\\\\<equipo>\\<recurso>\\carpeta`: ruta UNC, SOLO si `<equipo>` es el equipo autorizado (`hosts`), para que
      nunca se envíen credenciales a otro servidor;
    - `<recurso>\\carpeta`: ruta relativa a un recurso compartido conocido (`shares`, p. ej. EvaluacionSemestral).

    Se rechazan rutas de dispositivo (`\\\\?\\`), comodines, caracteres de control, «..» y rutas demasiado largas.
    Los espacios dentro de la ruta SON válidos.
    """
    raw = text.strip().strip('"').strip()
    if not raw:
        return False, "Escribe o pega la carpeta de origen que entregó el docente.", ""
    if any(ord(c) < 32 or ord(c) == 127 for c in raw):
        return False, "La ruta contiene caracteres de control (saltos de línea o tabulaciones).", ""
    path = raw.replace("/", "\\")
    if path.startswith("\\\\?\\") or path.startswith("\\\\.\\"):
        return False, "No se admiten rutas de dispositivo (\\\\?\\).", ""
    if any(c in _REVEAL_FORBIDDEN for c in path):
        return False, "La ruta contiene caracteres no permitidos (< > \" | ? * o «:» fuera de la unidad).", ""

    if path.startswith("\\\\"):  # UNC
        parts = [p for p in path[2:].split("\\") if p]
        allowed = {h.casefold() for h in hosts}
        if len(parts) < 2 or not allowed:
            return False, (
                "No se admiten rutas de red a otros equipos; usa una ruta con letra de unidad (D:\\Entrega) "
                "o la ruta del recurso en el equipo autorizado."
            ), ""
        if parts[0].casefold() not in allowed:
            return False, f"El equipo «{parts[0]}» no es el equipo autorizado; no se envían credenciales a otros equipos.", ""
        if ":" in "".join(parts):
            return False, "La ruta contiene caracteres no permitidos (« : » fuera de la unidad).", ""
        ok, msg = _reveal_parts_ok(parts[1:])
        if not ok:
            return False, msg, ""
        normalized = "\\\\" + parts[0] + "\\" + "\\".join(parts[1:])
    elif len(path) >= 2 and path[0].isalpha() and path[1] == ":":
        if len(path) < 3 or path[2] != "\\":
            return False, "La ruta debe ser absoluta y empezar con una unidad, por ejemplo D:\\Entrega docente.", ""
        if ":" in path[2:]:
            return False, "La ruta contiene caracteres no permitidos (« : » fuera de la unidad).", ""
        parts = [p for p in path[3:].split("\\") if p]
        ok, msg = _reveal_parts_ok(parts)
        if not ok:
            return False, msg, ""
        normalized = path[:3] + "\\".join(parts)
        normalized = normalized[0].upper() + normalized[1:]
    else:
        parts = [p for p in path.split("\\") if p]
        known = {x.casefold() for x in shares}
        if not parts or parts[0].casefold() not in known or ":" in path:
            return False, "La ruta debe ser absoluta y empezar con una unidad, por ejemplo D:\\Entrega docente.", ""
        ok, msg = _reveal_parts_ok(parts[1:])
        if not ok:
            return False, msg, ""
        normalized = "\\".join(parts)
    if len(normalized) > MAX_REVEAL_PATH:
        return False, f"La ruta es demasiado larga (máximo {MAX_REVEAL_PATH} caracteres).", ""
    return True, "", normalized


def is_unc_or_share_path(path: str) -> bool:
    """True si la ruta normalizada NO es de unidad local (UNC o relativa a un recurso compartido)."""
    return not (len(path) >= 2 and path[0].isalpha() and path[1] == ":")
