"""Servicios simulados del laboratorio local (acciones 16 a 19). SOLO para pruebas: vive en dev_lab.

Cada equipo tiene una tabla de servicios con estado que cambia de verdad al iniciar, detener o
reiniciar. El servicio de práctica abre un puerto TCP real en 127.0.0.1 mientras está activo, así
la comprobación de puerto asociada (acción 15) ve «Abierto» y «Cerrado» de verdad.

Variables de entorno para inyectar fallos o lentitud (se leen en cada orden):
  DEVLAB_SERVICE_DELAY=1.5        el servicio tarda N s en quedar activo/detenido (se ve «activating»)
  DEVLAB_FAULT_SERVICE_NOSTART=1  start/restart responden código 0 pero el estado NO cambia
  DEVLAB_FAULT_SERVICE_DENIED=1   toda orden se rechaza por permisos
  DEVLAB_SERVICE_NEEDS_SUDO=1     Linux: sin `sudo -n` la orden se rechaza
"""

from __future__ import annotations

import json
import os
import re
import shlex
import socket
import threading
import time
from dataclasses import dataclass

PRACTICE_PORTS = {"raspi01": 2311, "raspi02": 2312, "raspi03": 2313, "bossgame": 2314}
PRACTICE_LINUX = "semestral-tcp"
PRACTICE_WINDOWS = "SemestralTCP"

_LINUX_TABLE = [
    # nombre pedido, Id real, descripción, activo, habilitado
    ("ssh", "ssh.service", "OpenBSD Secure Shell server", True, "enabled"),
    ("cron", "cron.service", "Regular background program processing daemon", True, "enabled"),
    ("NetworkManager", "NetworkManager.service", "Network Manager", True, "enabled"),
    ("dbus", "dbus.service", "D-Bus System Message Bus", True, "static"),
    ("systemd-journald", "systemd-journald.service", "Journal Service", True, "static"),
    ("systemd-timesyncd", "systemd-timesyncd.service", "Network Time Synchronization", True, "enabled"),
    ("systemd-logind", "systemd-logind.service", "User Login Management", True, "static"),
    ("avahi-daemon", "avahi-daemon.service", "Avahi mDNS/DNS-SD Stack", False, "enabled"),
    ("rsyslog", "rsyslog.service", "System Logging Service", True, "enabled"),
    ("wpa_supplicant", "wpa_supplicant.service", "WPA supplicant", True, "enabled"),
    (PRACTICE_LINUX, f"{PRACTICE_LINUX}.service", "Servicio TCP del semestral", True, "enabled"),
]
_WINDOWS_TABLE = [
    ("WinRM", "Windows Remote Management (WS-Management)", True, "Auto"),
    ("EventLog", "Windows Event Log", True, "Auto"),
    ("Dnscache", "DNS Client", True, "Auto"),
    ("W32Time", "Windows Time", True, "Manual"),
    ("Winmgmt", "Windows Management Instrumentation", True, "Auto"),
    ("LanmanServer", "Server", True, "Auto"),
    ("Spooler", "Print Spooler", False, "Manual"),
    ("BITS", "Background Intelligent Transfer Service", False, "Manual"),
    ("wuauserv", "Windows Update", False, "Manual"),
    ("mpssvc", "Windows Defender Firewall", True, "Auto"),
    (PRACTICE_WINDOWS, "Servicio TCP del semestral", True, "Auto"),
]


@dataclass
class _Svc:
    name: str
    unit: str
    desc: str
    mode: str
    active: bool
    pid: int = 0
    since: int = 0
    ready_at: float = 0.0        # hasta este instante el servicio está «activating/deactivating»
    pending_active: bool = True  # estado al que llegará cuando pase ready_at


_lock = threading.Lock()
_tables: dict[str, dict[str, _Svc]] = {}
_listeners: dict[str, "_Listener"] = {}
_next_pid = [3000]


class _Listener:
    """Puerto TCP real que está abierto solo mientras el servicio de práctica está activo."""

    def __init__(self, port: int) -> None:
        self.port = port
        self.thread: threading.Thread | None = None
        self._stop = threading.Event()

    @property
    def is_open(self) -> bool:
        return self.thread is not None and self.thread.is_alive()

    def open(self) -> None:
        if self.is_open:
            return
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("127.0.0.1", self.port))
        except OSError:
            sock.close()  # puerto ocupado: el servicio simulado funciona, solo sin puerto real
            return
        sock.listen(8)
        sock.settimeout(0.1)
        self._stop = threading.Event()
        self.thread = threading.Thread(target=self._serve, args=(sock, self._stop), daemon=True)
        self.thread.start()

    @staticmethod
    def _serve(sock: socket.socket, stop: threading.Event) -> None:
        try:
            while not stop.is_set():
                try:
                    conn, _ = sock.accept()
                except socket.timeout:
                    continue
                except OSError:
                    return
                conn.close()
        finally:
            sock.close()  # el hilo cierra su propio socket: el puerto queda libre al terminar

    def close(self) -> None:
        """Espera a que el hilo cierre el socket, para que el puerto esté realmente cerrado al volver."""
        self._stop.set()
        if self.thread is not None:
            self.thread.join(timeout=2.0)
            self.thread = None


def _new_pid() -> int:
    _next_pid[0] += 7
    return _next_pid[0]


def _table(target_id: str, windows: bool) -> dict[str, _Svc]:
    table = _tables.get(target_id)
    if table is None:
        table = {}
        if windows:
            for name, desc, active, mode in _WINDOWS_TABLE:
                table[name.lower()] = _Svc(name, name, desc, mode, active, _new_pid() if active else 0, 1)
        else:
            for name, unit, desc, active, mode in _LINUX_TABLE:
                table[name.lower()] = _Svc(name, unit, desc, mode, active, _new_pid() if active else 0, 1_000_000)
        _tables[target_id] = table
    return table


def _sync_listener(target_id: str, svc: _Svc) -> None:
    practice = svc.name in (PRACTICE_LINUX, PRACTICE_WINDOWS)
    port = PRACTICE_PORTS.get(target_id)
    if not practice or port is None:
        return
    listener = _listeners.setdefault(target_id, _Listener(port))
    if svc.active:
        listener.open()
    else:
        listener.close()


def start_all() -> None:
    """Crea las tablas y abre el puerto de práctica de cada equipo (servicio activo al inicio)."""
    with _lock:
        for target_id in PRACTICE_PORTS:
            table = _table(target_id, windows=target_id == "bossgame")
            for svc in table.values():
                _sync_listener(target_id, svc)


def stop_all() -> None:
    with _lock:
        for listener in _listeners.values():
            listener.close()
        _listeners.clear()
        _tables.clear()


def _settle(svc: _Svc, target_id: str) -> None:
    """Si ya pasó el retardo simulado, el servicio llega a su estado final."""
    if svc.ready_at and time.time() >= svc.ready_at:
        svc.ready_at = 0.0
        svc.active = svc.pending_active
        _sync_listener(target_id, svc)


def _delay() -> float:
    try:
        return max(0.0, float(os.environ.get("DEVLAB_SERVICE_DELAY", "0")))
    except ValueError:
        return 0.0


def _apply(target_id: str, svc: _Svc, action: str) -> None:
    """Ejecuta start/stop/restart sobre la tabla (con retardo opcional)."""
    if os.environ.get("DEVLAB_FAULT_SERVICE_NOSTART") == "1" and action in ("start", "restart"):
        return  # responde «bien» pero no hace nada: el código de salida no prueba el estado
    delay = _delay()
    if action == "stop":
        svc.pid, svc.pending_active = 0, False
        svc.active = False if not delay else True
    else:
        svc.pid, svc.pending_active = _new_pid(), True
        svc.since += 1
        svc.active = svc.active if delay else True
    svc.ready_at = time.time() + delay if delay else 0.0
    if not delay:
        _sync_listener(target_id, svc)


# ----------------------------------------------------------------------------- Linux


def linux_status(target_id: str, cmd: str) -> str:
    match = re.search(r"for u in (.*?); do", cmd)
    names = shlex.split(match.group(1)) if match else []
    out: list[str] = []
    with _lock:
        table = _table(target_id, windows=False)
        for name in names:
            out.append(f"##SVC {name}")
            svc = table.get(name.lower().removesuffix(".service"))
            if svc is None:
                out += [f"Id={name}.service", "LoadState=not-found", "ActiveState=inactive", "SubState=dead",
                        "UnitFileState=", "MainPID=0", "ActiveEnterTimestampMonotonic=0", "Description=" + name]
                continue
            _settle(svc, target_id)
            transitioning = svc.ready_at > 0
            if transitioning:
                active, sub = ("activating", "start") if svc.pending_active else ("deactivating", "stop-sigterm")
            else:
                active, sub = ("active", "running") if svc.active else ("inactive", "dead")
            out += [f"Id={svc.unit}", f"Description={svc.desc}", "LoadState=loaded", f"ActiveState={active}",
                    f"SubState={sub}", f"UnitFileState={svc.mode}", f"MainPID={svc.pid if svc.active or transitioning else 0}",
                    f"ActiveEnterTimestampMonotonic={svc.since if svc.active else 0}"]
    return "\n".join(out) + "\n"


def linux_control(target_id: str, cmd: str) -> tuple[str, str, int]:
    match = re.search(r"(sudo -n )?systemctl (start|stop|restart) -- (\S+)", cmd)
    if not match:
        return "", "", 0
    sudo, action, name = bool(match.group(1)), match.group(2), shlex.split(match.group(3))[0]
    if os.environ.get("DEVLAB_FAULT_SERVICE_DENIED") == "1":
        return "", f"Failed to {action} {name}.service: Access denied\n", 1
    if os.environ.get("DEVLAB_SERVICE_NEEDS_SUDO") == "1" and not sudo:
        return "", "Failed to " + action + f" {name}.service: Interactive authentication required.\n", 1
    with _lock:
        svc = _table(target_id, windows=False).get(name.lower().removesuffix(".service"))
        if svc is None:
            return "", f"Failed to {action} {name}.service: Unit {name}.service not found.\n", 5
        _apply(target_id, svc, action)
    return "", "", 0


# ----------------------------------------------------------------------------- Windows


def windows_status(target_id: str, script: str) -> str:
    match = re.search(r"\$n=@\((.*?)\);", script)
    names = re.findall(r"'((?:[^']|'')*)'", match.group(1)) if match else []
    wanted = {n.replace("''", "'").lower() for n in names}
    items = []
    with _lock:
        for key, svc in _table(target_id, windows=True).items():
            if key not in wanted:
                continue
            _settle(svc, target_id)
            if svc.ready_at > 0:
                state = "Start Pending" if svc.pending_active else "Stop Pending"
            else:
                state = "Running" if svc.active else "Stopped"
            items.append({"n": svc.name, "d": svc.desc, "s": state, "m": svc.mode, "p": svc.pid})
    return json.dumps({"services": items}) + "\n"


def windows_control(target_id: str, script: str) -> tuple[str, str, int]:
    match = re.search(r"(Start|Stop|Restart)-Service -Name '((?:[^']|'')*)'", script)
    if not match:
        return "", "", 0
    action, name = match.group(1).lower(), match.group(2).replace("''", "'")
    if os.environ.get("DEVLAB_FAULT_SERVICE_DENIED") == "1":
        return "ERR:5:Acceso denegado\n", "", 1
    with _lock:
        svc = _table(target_id, windows=True).get(name.lower())
        if svc is None:
            return f"ERR:0:No se encuentra ningún servicio con el nombre {name}\n", "", 1
        _apply(target_id, svc, action)
    return "OK\n", "", 0
