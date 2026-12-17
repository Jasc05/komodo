"""Reglas de qué servicios puede tocar la aplicación (acciones 16 a 19). Funciones puras.

Solo se pueden iniciar, detener o reiniciar los servicios de práctica que el docente autorizó
en Ajustes. Además hay una lista de servicios protegidos que NUNCA se tocan, aunque alguien los
escriba en esa lista: el acceso remoto (SSH en Linux; WinRM y SMB en Windows, según el manual no se deben
detener) y los servicios básicos del sistema.
"""

from __future__ import annotations

from komodo.config.constants import SERVICE_CATALOG_LINUX, SERVICE_CATALOG_WINDOWS
from komodo.core.models import OSKind
from komodo.core.validators import validate_service_name

_PROTECTED_LINUX = {
    "ssh", "sshd", "openssh-server", "dbus", "networkmanager", "networking", "wpa_supplicant",
    "polkit", "rsyslog", "cron", "avahi-daemon", "ifupdown", "dhcpcd", "init", "rc-local",
}
_PROTECTED_LINUX_PREFIXES = ("systemd-", "getty", "serial-getty", "user@", "user-runtime-dir@", "dbus-")

_PROTECTED_WINDOWS = {
    "winrm", "wsmsvc", "sshd", "ssh-agent", "rpcss", "rpceptmapper", "dcomlaunch", "eventlog", "winmgmt", "mpssvc",
    "bfe", "dhcp", "dnscache", "lanmanworkstation", "lanmanserver", "samss", "lsm", "profsvc",
    "schedule", "termservice", "trustedinstaller", "wuauserv", "bits", "w32time", "spooler",
}


def normalize(name: str, os_kind: OSKind) -> str:
    """Forma comparable: sin espacios, sin «.service» (Linux) y sin distinguir mayúsculas."""
    text = name.strip()
    if os_kind == OSKind.LINUX and text.lower().endswith(".service"):
        text = text[: -len(".service")]
    return text.casefold()


def is_protected(name: str, os_kind: OSKind) -> bool:
    key = normalize(name, os_kind)
    if os_kind == OSKind.WINDOWS:
        return key in _PROTECTED_WINDOWS
    return key in _PROTECTED_LINUX or key.startswith(_PROTECTED_LINUX_PREFIXES)


def parse_authorized(text: str, os_kind: OSKind) -> list[str]:
    """Lista de Ajustes (separada por comas) → nombres válidos, sin repetir y sin protegidos."""
    result: list[str] = []
    seen: set[str] = set()
    for raw in text.split(","):
        name = raw.strip()
        if not name or not validate_service_name(name)[0] or is_protected(name, os_kind):
            continue
        key = normalize(name, os_kind)
        if key not in seen:
            seen.add(key)
            result.append(name)
    return result


def authorize(name: str, os_kind: OSKind, authorized: list[str]) -> tuple[bool, str]:
    """¿Puede la aplicación iniciar/detener/reiniciar este servicio? Devuelve (sí/no, motivo)."""
    ok, msg = validate_service_name(name)
    if not ok:
        return False, msg
    if is_protected(name, os_kind):
        return False, (
            f"«{name}» es un servicio protegido (acceso remoto o base del sistema): "
            "KOMODO nunca lo inicia, detiene ni reinicia."
        )
    key = normalize(name, os_kind)
    if key not in {normalize(a, os_kind) for a in authorized}:
        return False, (
            f"«{name}» no está en la lista de servicios de práctica autorizados. "
            "Pide al docente el nombre exacto y agrégalo en Ajustes."
        )
    return True, ""


def names_to_query(os_kind: OSKind, practice: list[str]) -> list[str]:
    """Los 10 servicios habituales del sistema más los de práctica (sin repetir)."""
    catalog = SERVICE_CATALOG_WINDOWS if os_kind == OSKind.WINDOWS else SERVICE_CATALOG_LINUX
    seen = {normalize(n, os_kind) for n in catalog}
    extra = [n for n in practice if normalize(n, os_kind) not in seen]
    return [*catalog, *extra]
