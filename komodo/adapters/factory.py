"""Fábrica de adaptadores de sistema operativo."""

from __future__ import annotations

from komodo.adapters.base import OSAdapter
from komodo.adapters.linux import LinuxAdapter
from komodo.adapters.windows import WindowsAdapter
from komodo.core.models import OSKind
from komodo.services.ssh_backend import CommandRunner


def adapter_for(os_kind: OSKind | str, runner: CommandRunner) -> OSAdapter:
    """Devuelve la instancia adecuada de OSAdapter según el sistema operativo."""
    kind_str = os_kind.value if isinstance(os_kind, OSKind) else str(os_kind)
    if kind_str.lower() == "windows":
        return WindowsAdapter(runner)
    return LinuxAdapter(runner)
