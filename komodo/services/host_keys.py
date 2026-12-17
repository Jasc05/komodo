"""Gestión de claves de host y política TOFU (Trust On First Use)."""

from __future__ import annotations

import base64
import hashlib
from pathlib import Path

import paramiko
from paramiko.client import MissingHostKeyPolicy

from komodo.config.paths import get_known_hosts_file


class UnknownHostKeyError(Exception):
    """Excepción lanzada cuando un equipo se conecta por primera vez y su clave no está registrada."""

    def __init__(self, hostname: str, key: paramiko.PKey, fingerprint: str) -> None:
        super().__init__(f"Clave de host desconocida para {hostname} ({fingerprint})")
        self.hostname = hostname
        self.key = key
        self.fingerprint = fingerprint


def calculate_fingerprint(key: paramiko.PKey) -> str:
    """Calcula la huella digital SHA256 estandarizada en formato SHA256:... sin relleno."""
    raw_digest = hashlib.sha256(key.asbytes()).digest()
    b64 = base64.b64encode(raw_digest).decode("ascii").rstrip("=")
    return f"SHA256:{b64}"


class TofuHostKeyPolicy(MissingHostKeyPolicy):
    """Política de comprobación de claves que rechaza silencios automáticos y delega la decisión."""

    def missing_host_key(self, client: paramiko.SSHClient, hostname: str, key: paramiko.PKey) -> None:
        fp = calculate_fingerprint(key)
        raise UnknownHostKeyError(hostname, key, fp)


class HostKeyManager:
    """Administrador del archivo known_hosts de KOMODO."""

    @classmethod
    def ensure_known_hosts_file(cls) -> Path:
        """Crea el archivo known_hosts si aún no existe."""
        kh_file = get_known_hosts_file()
        if not kh_file.exists():
            kh_file.touch(mode=0o600, exist_ok=True)
        return kh_file

    @classmethod
    def save_host_key(cls, hostname: str, key: paramiko.PKey, port: int = 22) -> None:
        """Agrega de forma permanente una clave de host aceptada al archivo known_hosts."""
        kh_file = cls.ensure_known_hosts_file()
        host_keys = paramiko.HostKeys()
        try:
            host_keys.load(str(kh_file))
        except Exception:
            pass

        # Si el puerto no es 22 y el hostname no viene en formato [host]:port
        entry_name = hostname
        if port != 22 and not hostname.startswith("["):
            entry_name = f"[{hostname}]:{port}"

        host_keys.add(entry_name, key.get_name(), key)
        host_keys.save(str(kh_file))
