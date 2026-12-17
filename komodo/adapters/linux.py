"""Adaptador para sistemas operativos Linux (Raspberry Pi OS, Debian, Ubuntu)."""

from __future__ import annotations

import base64
import re
import shlex
import time
from typing import Any

from komodo.adapters.base import (
    ControlResponse,
    CpuReading,
    DeleteResult,
    DiskInfo,
    EntryKind,
    FileEntry,
    FileHash,
    FileOpResponse,
    FolderListing,
    FolderPrepResult,
    MemoryReading,
    NetAddress,
    NetInterface,
    NetworkConfig,
    OSAdapter,
    ProcessInfo,
    ProcessSnapshot,
    ResourceSnapshot,
    ServiceInfo,
    ServiceState,
    SystemInfoData,
    VolumeInfo,
)
from komodo.adapters.linux_files import (
    linux_copy_command,
    linux_delete_command,
    linux_hash_command,
    linux_mkdir_command,
    linux_move_command,
    parse_deletes,
    parse_file_op,
    parse_hashes,
)
from komodo.core.validators import validate_path_segment, validate_service_name


def parse_linux_system_info(raw: str) -> SystemInfoData:
    """Función pura para parsear la salida estructurada de información en Linux."""
    sections: dict[str, list[str]] = {}
    current_sec = "DEFAULT"

    for line in raw.splitlines():
        line_str = line.strip()
        if line_str.startswith("##"):
            current_sec = line_str[2:]
            sections[current_sec] = []
        else:
            sections.setdefault(current_sec, []).append(line)

    info = SystemInfoData()

    # 1. Hostname
    if "HOSTNAME" in sections and sections["HOSTNAME"]:
        h = sections["HOSTNAME"][0].strip()
        if h:
            info.hostname = h

    # 2. OS Release
    if "OSREL" in sections:
        for line_item in sections["OSREL"]:
            if line_item.startswith("PRETTY_NAME="):
                info.os_name = line_item.split("=", 1)[1].strip('"\';')
            elif line_item.startswith("VERSION=") and info.os_version == "No disponible":
                info.os_version = line_item.split("=", 1)[1].strip('"\';')

    # 3. Kernel
    if "KERNEL" in sections and sections["KERNEL"]:
        k = sections["KERNEL"][0].strip()
        if k:
            if info.os_version == "No disponible":
                info.os_version = f"Kernel {k}"
            else:
                info.os_version += f" ({k})"

    # 4. Arquitectura
    if "ARCH" in sections and sections["ARCH"]:
        arch = sections["ARCH"][0].strip()
        if arch in ("aarch64", "arm64"):
            info.architecture = "ARM64 (aarch64)"
        elif arch in ("x86_64", "amd64"):
            info.architecture = "x86_64 (64-bit)"
        elif arch:
            info.architecture = arch

    # 5. CPU y núcleos
    cpu_name = ""
    cores = None
    if "LSCPU" in sections:
        for line_item in sections["LSCPU"]:
            if "Model name:" in line_item:
                cpu_name = line_item.split(":", 1)[1].strip()
            elif "CPU(s):" in line_item and cores is None:
                try:
                    cores = int(line_item.split(":", 1)[1].strip())
                except ValueError:
                    pass

    if not cpu_name and "CPUINFO" in sections:
        for line_item in sections["CPUINFO"]:
            if ":" in line_item:
                k, v = line_item.split(":", 1)
                k_clean = k.strip().lower()
                if "model name" in k_clean or "hardware" in k_clean or "model" in k_clean:
                    cpu_name = v.strip()
                    break

    info.cpu_model = cpu_name if cpu_name else "No disponible"
    info.cpu_cores = cores

    # 6. Modelo de placa (típico en Raspberry Pi)
    if "BOARD" in sections and sections["BOARD"]:
        board = sections["BOARD"][0].strip()
        if board:
            info.board_model = board

    # 7. Memoria RAM instalada
    if "MEM" in sections:
        for line_item in sections["MEM"]:
            if line_item.startswith("MemTotal:"):
                parts = line_item.split()
                if len(parts) >= 2:
                    try:
                        kb = int(parts[1])
                        bytes_total = kb * 1024
                        info.installed_ram_bytes = bytes_total
                        info.installed_ram_gib = round(bytes_total / (1024**3), 1)
                    except ValueError:
                        pass

    return info


def parse_linux_resources(raw: str) -> ResourceSnapshot:
    """Función pura para parsear la salida de CPU, RAM y disco en Linux."""
    lines = raw.splitlines()

    stat_lines: list[str] = []
    mem_lines: list[str] = []
    df_lines: list[str] = []
    mode = "STAT"

    for line_item in lines:
        l_str = line_item.strip()
        if l_str == "##MEM":
            mode = "MEM"
        elif l_str == "##DF":
            mode = "DF"
        elif mode == "STAT" and l_str.startswith("cpu "):
            stat_lines.append(l_str)
        elif mode == "MEM":
            mem_lines.append(l_str)
        elif mode == "DF":
            df_lines.append(l_str)

    # 1. Calcular CPU % a partir de Δ(idle + iowait) / Δtotal
    cpu_percent = None
    if len(stat_lines) >= 2:
        try:
            parts1 = [int(x) for x in stat_lines[0].split()[1:]]
            parts2 = [int(x) for x in stat_lines[1].split()[1:]]

            total1 = sum(parts1)
            total2 = sum(parts2)
            idle1 = parts1[3] + (parts1[4] if len(parts1) > 4 else 0)  # idle + iowait
            idle2 = parts2[3] + (parts2[4] if len(parts2) > 4 else 0)

            delta_total = total2 - total1
            delta_idle = idle2 - idle1

            if delta_total > 0:
                cpu_percent = max(0.0, min(100.0, round((1.0 - (delta_idle / delta_total)) * 100.0, 1)))
        except (ValueError, IndexError):
            pass

    # 2. Memoria RAM
    ram_total_b = None
    ram_avail_b = None
    for line_item in mem_lines:
        if line_item.startswith("MemTotal:"):
            parts = line_item.split()
            if len(parts) >= 2:
                try:
                    ram_total_b = int(parts[1]) * 1024
                except ValueError:
                    pass
        elif line_item.startswith("MemAvailable:"):
            parts = line_item.split()
            if len(parts) >= 2:
                try:
                    ram_avail_b = int(parts[1]) * 1024
                except ValueError:
                    pass

    ram_used_b = None
    if ram_total_b is not None and ram_avail_b is not None:
        ram_used_b = max(0, ram_total_b - ram_avail_b)

    # 3. Disco principal (df -P -B1 /)
    disks: list[DiskInfo] = []
    for line_item in df_lines:
        parts = line_item.split()
        if len(parts) >= 6 and parts[1].isdigit():
            try:
                tot = int(parts[1])
                usd = int(parts[2])
                free = int(parts[3])
                mp = parts[5]
                disks.append(DiskInfo(mount_point=mp, total_bytes=tot, used_bytes=usd, free_bytes=free))
            except ValueError:
                pass

    return ResourceSnapshot(
        cpu_percent=cpu_percent,
        ram_total_b=ram_total_b,
        ram_used_b=ram_used_b,
        ram_available_b=ram_avail_b,
        disks=disks,
        collected_at=time.strftime("%H:%M:%S"),
    )


# ----------------------------------------------------------------------------------------
# Acciones 9 a 13: comandos (texto de `sh`) y parsers puros. Los parsers no tocan la red:
# reciben el texto que devolvió el equipo, así se prueban con salidas de ejemplo.
# ----------------------------------------------------------------------------------------

KIB = 1024


def _clamp_percent(value: float) -> float:
    return max(0.0, min(100.0, round(value, 1)))


def _split_blocks(raw: str, marker: str) -> list[list[str]]:
    """Separa el texto en bloques de líneas; cada `marker` abre un bloque nuevo."""
    blocks: list[list[str]] = []
    for line in raw.splitlines():
        if line.strip() == marker:
            blocks.append([])
        elif blocks:
            blocks[-1].append(line)
    return blocks


# --- Acción 9: uso de CPU ---------------------------------------------------------------

LINUX_CPU_SOURCE = (
    "/proc/stat: porcentaje = 1 − Δ(inactivo + E/S pendiente) / Δ(tiempo total) entre la primera y la última lectura"
)


def linux_cpu_command(window_s: int) -> str:
    """Lee /proc/stat una vez por segundo durante `window_s` s (valor entero validado)."""
    n = int(window_s)
    return (
        f"i=0; while [ $i -le {n} ]; do "
        "echo '##T'; grep '^cpu' /proc/stat; "
        f"if [ $i -lt {n} ]; then sleep 1; fi; "
        "i=$((i+1)); done; "
        "echo '##LOAD'; cat /proc/loadavg 2>/dev/null"
    )


def _cpu_times(line: str) -> tuple[str, int, int] | None:
    """(nombre, total, inactivo) de una línea `cpu…` de /proc/stat; None si no se entiende."""
    parts = line.split()
    if len(parts) < 5 or not parts[0].startswith("cpu"):
        return None
    try:
        nums = [int(x) for x in parts[1:9]]  # user nice system idle iowait irq softirq steal
    except ValueError:
        return None
    idle = nums[3] + (nums[4] if len(nums) > 4 else 0)
    return parts[0], sum(nums), idle


def _busy_percent(first: tuple[int, int], last: tuple[int, int]) -> float | None:
    """% ocupado entre dos lecturas (total, inactivo); None si el contador no avanzó."""
    delta_total = last[0] - first[0]
    delta_idle = last[1] - first[1]
    if delta_total <= 0:
        return None
    return _clamp_percent((1.0 - delta_idle / delta_total) * 100.0)


def parse_linux_cpu(raw: str, window_s: int) -> CpuReading:
    """Convierte las lecturas de /proc/stat en porcentaje total, por segundo y por núcleo."""
    head, _, tail = raw.partition("##LOAD")
    reads: list[dict[str, tuple[int, int]]] = []
    for block in _split_blocks(head, "##T"):
        times = {}
        for line in block:
            parsed = _cpu_times(line.strip())
            if parsed:
                times[parsed[0]] = (parsed[1], parsed[2])
        if "cpu" in times:
            reads.append(times)

    reading = CpuReading(
        percent=None, window_s=window_s, source=LINUX_CPU_SOURCE, collected_at=time.strftime("%H:%M:%S")
    )
    if len(reads) >= 2:
        reading.percent = _busy_percent(reads[0]["cpu"], reads[-1]["cpu"])
        for before, after in zip(reads, reads[1:]):
            value = _busy_percent(before["cpu"], after["cpu"])
            if value is not None:
                reading.samples.append(value)
        cores = sorted((n for n in reads[0] if n != "cpu" and n in reads[-1]), key=lambda n: int(n[3:] or 0))
        for name in cores:
            value = _busy_percent(reads[0][name], reads[-1][name])
            if value is not None:
                reading.per_core.append(value)
        reading.logical_cores = len(cores) or None

    load = tail.split()[:3]
    if len(load) == 3:
        try:
            reading.load_avg = (float(load[0]), float(load[1]), float(load[2]))
        except ValueError:
            pass
    return reading


# --- Acción 10: memoria RAM -------------------------------------------------------------

LINUX_MEMORY_COMMAND = "echo '##MEM'; cat /proc/meminfo 2>/dev/null"

LINUX_AVAILABLE_SOURCE = (
    "MemAvailable (/proc/meminfo): estimación del kernel de la memoria que puede asignarse a "
    "programas nuevos sin usar swap; incluye la caché que se puede liberar."
)
LINUX_AVAILABLE_ESTIMATE = (
    "Este kernel no ofrece MemAvailable: se estimó como MemFree + Buffers + Cached."
)


def parse_linux_memory(raw: str) -> MemoryReading:
    """Interpreta /proc/meminfo. Usada = total − disponible (igual que la columna `used` de `free`)."""
    kib: dict[str, int] = {}
    for line in raw.splitlines():
        match = re.match(r"^(\w+):\s+(\d+)", line.strip())
        if match:
            kib[match.group(1)] = int(match.group(2))

    reading = MemoryReading(collected_at=time.strftime("%H:%M:%S"))
    total = kib.get("MemTotal")
    if total is None:
        return reading

    free = kib.get("MemFree")
    cache = kib.get("Buffers", 0) + kib.get("Cached", 0) + kib.get("SReclaimable", 0)
    available = kib.get("MemAvailable")
    reading.available_source = LINUX_AVAILABLE_SOURCE
    if available is None and free is not None:
        available = free + kib.get("Buffers", 0) + kib.get("Cached", 0)
        reading.available_is_estimate = True
        reading.available_source = LINUX_AVAILABLE_ESTIMATE

    reading.total_b = total * KIB
    reading.free_b = free * KIB if free is not None else None
    reading.cache_b = cache * KIB if ("Cached" in kib or "Buffers" in kib) else None
    if available is not None:
        available = min(available, total)
        reading.available_b = available * KIB
        reading.used_b = (total - available) * KIB
    if "SwapTotal" in kib:
        reading.swap_total_b = kib["SwapTotal"] * KIB
        if "SwapFree" in kib:
            reading.swap_used_b = (kib["SwapTotal"] - kib["SwapFree"]) * KIB
    return reading


# --- Acción 11: almacenamiento ----------------------------------------------------------

# GNU df con tipo de sistema de archivos; si no lo soporta (BusyBox) se usa la forma básica.
LINUX_STORAGE_COMMAND = (
    "out=$(df -P -T -B1 -x tmpfs -x devtmpfs -x squashfs -x overlay -x efivarfs 2>/dev/null); "
    'if [ -n "$out" ]; then echo "$out"; else df -P -B1 2>/dev/null; fi'
)

_NETWORK_FS = {"nfs", "nfs4", "cifs", "smbfs", "smb3", "fuse.sshfs"}


def parse_linux_storage(raw: str) -> list[VolumeInfo]:
    """Interpreta `df -P [-T] -B1`. «Libre» es la columna Available (lo que puede usar un usuario)."""
    volumes: list[VolumeInfo] = []
    seen: set[tuple[str, str]] = set()
    has_type = False
    for line in raw.splitlines():
        text = line.strip()
        if not text:
            continue
        if text.startswith("Filesystem"):
            has_type = bool(re.match(r"^Filesystem\s+Type\s", text))
            continue
        parts = text.split(None, 6 if has_type else 5)
        if len(parts) < (7 if has_type else 6):
            continue
        device = parts[0]
        fs_type = parts[1] if has_type else ""
        numbers, mount = (parts[2:5], parts[6]) if has_type else (parts[1:4], parts[5])
        if not all(n.isdigit() for n in numbers):
            continue
        total, used, avail = (int(n) for n in numbers)
        if total <= 0 or (device, mount) in seen:
            continue
        seen.add((device, mount))
        if fs_type in _NETWORK_FS:
            kind = "Red"
        elif device.startswith("/dev/"):
            kind = "Local"
        else:
            kind = "Otro"
        volumes.append(
            VolumeInfo(
                mount_point=mount, total_bytes=total, used_bytes=used, free_bytes=avail,
                device=device, fs_type=fs_type, kind=kind,
            )
        )
    # La raíz primero y el resto por punto de montaje
    volumes.sort(key=lambda v: (v.mount_point != "/", v.mount_point))
    return volumes


# --- Acción 12: procesos ----------------------------------------------------------------

LINUX_PROCESS_SOURCE = (
    "/proc/<pid>/stat leído dos veces con 1 s de diferencia: CPU % = Δ(utime + stime) / CLK_TCK / Δtiempo / núcleos"
)

LINUX_PROCESS_COMMAND = (
    "export LC_ALL=C; "
    'echo "clk=$(getconf CLK_TCK 2>/dev/null)"; '
    'echo "page=$(getconf PAGESIZE 2>/dev/null)"; '
    'echo "cores=$(nproc 2>/dev/null)"; '
    "echo '##S1'; cut -d' ' -f1 /proc/uptime; cat /proc/[0-9]*/stat 2>/dev/null; "
    "sleep 1; "
    "echo '##S2'; cut -d' ' -f1 /proc/uptime; cat /proc/[0-9]*/stat 2>/dev/null"
)


def _parse_proc_stat_line(line: str) -> tuple[int, str, int, int, int] | None:
    """(pid, nombre, ticks de CPU, hilos, páginas residentes) de una línea de /proc/<pid>/stat."""
    start, end = line.find("("), line.rfind(")")
    if start < 1 or end < start:
        return None
    try:
        pid = int(line[:start].strip())
        rest = line[end + 1:].split()
        # Tras «)» el primer campo es el estado (campo 3 del manual proc(5))
        utime, stime, threads, rss = int(rest[11]), int(rest[12]), int(rest[17]), int(rest[21])
    except (ValueError, IndexError):
        return None
    return pid, line[start + 1:end], utime + stime, threads, rss


def parse_linux_processes(raw: str) -> ProcessSnapshot:
    """Calcula el % de CPU de cada proceso con dos lecturas y arma la lista ordenada por CPU."""
    snapshot = ProcessSnapshot(source=LINUX_PROCESS_SOURCE, collected_at=time.strftime("%H:%M:%S"))
    info: dict[str, int] = {}
    for line in raw.split("##S1", 1)[0].splitlines():
        match = re.match(r"^(clk|page|cores)=(\d+)$", line.strip())
        if match:
            info[match.group(1)] = int(match.group(2))
    clk = info.get("clk") or 100
    page = info.get("page") or 4096
    cores = info.get("cores") or None
    snapshot.logical_cores = cores
    if "clk" not in info or "page" not in info:
        snapshot.notes.append("No se pudo leer CLK_TCK o el tamaño de página; se usaron 100 Hz y 4096 B.")

    if "##S1" not in raw or "##S2" not in raw:
        return snapshot
    first_text, _, last_text = raw.split("##S1", 1)[1].partition("##S2")
    first_uptime, first = _read_snapshot(first_text)
    last_uptime, last = _read_snapshot(last_text)
    if not last:
        return snapshot

    window = (last_uptime - first_uptime) if (first_uptime is not None and last_uptime is not None) else None
    if window is not None and window > 0:
        snapshot.window_s = round(window, 2)
    divisor_cores = cores or 1
    for pid, (name, ticks, threads, rss) in last.items():
        cpu = None
        if pid in first and snapshot.window_s:
            delta = max(0, ticks - first[pid][1])
            cpu = _clamp_percent(delta / clk / snapshot.window_s / divisor_cores * 100.0)
        snapshot.items.append(
            ProcessInfo(
                pid=pid, name=name, cpu_percent=cpu, memory_b=rss * page, threads=threads,
                cpu_time_s=round(ticks / clk, 2),
            )
        )
    if not cores:
        snapshot.notes.append("No se pudo leer el número de núcleos: el % de CPU es relativo a un solo núcleo.")
    if any(p.memory_b == 0 for p in snapshot.items):
        snapshot.notes.append(
            "Los hilos del kernel (kworker, ksoftirqd…) no tienen memoria residente propia: aparecen con 0 B."
        )
    snapshot.items.sort(key=lambda p: (-(p.cpu_percent or 0.0), -(p.memory_b or 0), p.pid))
    return snapshot


def _read_snapshot(text: str) -> tuple[float | None, dict[int, tuple[str, int, int, int]]]:
    """(uptime, {pid: (nombre, ticks, hilos, rss)}) de un bloque ##S1 / ##S2."""
    lines = [ln for ln in text.splitlines() if ln.strip()]
    uptime: float | None = None
    if lines:
        try:
            uptime = float(lines[0].strip())
            lines = lines[1:]
        except ValueError:
            uptime = None
    procs: dict[int, tuple[str, int, int, int]] = {}
    for line in lines:
        parsed = _parse_proc_stat_line(line)
        if parsed:
            procs[parsed[0]] = (parsed[1], parsed[2], parsed[3], parsed[4])
    return uptime, procs


# --- Acción 13: configuración de red ----------------------------------------------------

LINUX_NETWORK_SOURCE = "ip -o link / ip -o addr / ip route (iproute2) y resolv.conf"

LINUX_NETWORK_COMMAND = (
    "command -v ip >/dev/null 2>&1 || echo '##NOIP'; "
    "echo '##LINK'; ip -o link show 2>/dev/null; "
    "echo '##ADDR'; ip -o addr show 2>/dev/null; "
    "echo '##ROUTE'; ip route show default 2>/dev/null; ip -6 route show default 2>/dev/null; "
    "echo '##DNS'; cat /run/systemd/resolve/resolv.conf 2>/dev/null || cat /etc/resolv.conf 2>/dev/null"
)

_LINK_RE = re.compile(r"^\d+:\s+([^\s:@]+)(?:@\S+)?:\s+<([^>]*)>.*?\bstate\s+(\w+)")
_MAC_RE = re.compile(r"link/\w+\s+([0-9a-fA-F]{2}(?::[0-9a-fA-F]{2}){5})")
_ADDR_RE = re.compile(r"^\d+:\s+([^\s@]+)(?:@\S+)?\s+(inet6?)\s+(\S+)")
_ROUTE_RE = re.compile(r"^default\s+via\s+(\S+)\s+dev\s+(\S+)")


def _link_state(flags: str, state: str) -> str | None:
    if "UP" in flags.split(",") and state.upper() == "UP":
        return "Activa"
    if state.upper() == "DOWN":
        return "Inactiva"
    if state.upper() == "UNKNOWN" and "LOWER_UP" in flags:
        return "Activa"
    return None


def parse_linux_network(raw: str) -> NetworkConfig:
    """Une `ip link`, `ip addr`, rutas por defecto y resolv.conf en una lista de interfaces."""
    config = NetworkConfig(source=LINUX_NETWORK_SOURCE, collected_at=time.strftime("%H:%M:%S"))
    if "##NOIP" in raw:
        config.notes.append("El comando `ip` (paquete iproute2) no está instalado en este equipo.")

    sections: dict[str, list[str]] = {}
    current = ""
    for line in raw.splitlines():
        text = line.strip()
        if text in ("##LINK", "##ADDR", "##ROUTE", "##DNS"):
            current = text[2:]
            sections[current] = []
        elif current and text:
            sections[current].append(text)

    interfaces: dict[str, NetInterface] = {}
    order: list[str] = []
    for line in sections.get("LINK", []):
        match = _LINK_RE.match(line)
        if not match or match.group(1) == "lo":
            continue
        name = match.group(1)
        mac = _MAC_RE.search(line)
        interfaces[name] = NetInterface(
            name=name, mac=mac.group(1).lower() if mac else None, state=_link_state(match.group(2), match.group(3))
        )
        order.append(name)

    for line in sections.get("ADDR", []):
        match = _ADDR_RE.match(line)
        if not match or match.group(1) == "lo":
            continue
        name, _family, cidr = match.groups()
        iface = interfaces.get(name)
        if iface is None:  # dirección de una interfaz que `ip link` no listó
            iface = interfaces[name] = NetInterface(name=name)
            order.append(name)
        address, _, prefix = cidr.partition("/")
        iface.addresses.append(NetAddress(address, int(prefix) if prefix.isdigit() else None))

    for line in sections.get("ROUTE", []):
        match = _ROUTE_RE.match(line)
        if match and match.group(2) in interfaces:
            interfaces[match.group(2)].gateways.append(match.group(1))

    for line in sections.get("DNS", []):
        match = re.match(r"^nameserver\s+(\S+)", line)
        if match and match.group(1) not in config.global_dns:
            config.global_dns.append(match.group(1))

    config.interfaces = [interfaces[n] for n in order]
    return config


# --- Acciones 16 a 19: servicios (systemd) ---------------------------------------------------

LINUX_SERVICE_SOURCE = "systemctl show (systemd): ActiveState, SubState, UnitFileState y MainPID de cada servicio"

_PERMISSION_HINTS = (
    "access denied", "interactive authentication required", "a password is required",
    "permission denied", "not in the sudoers", "no tty present", "authentication is required",
    "must be root", "operation not permitted",
)


def linux_service_status_command(names: list[str]) -> str:
    """Un solo comando que consulta todos los servicios; nombres ya validados y entrecomillados."""
    for name in names:
        ok, msg = validate_service_name(name)
        if not ok:
            raise ValueError(msg)
    units = " ".join(shlex.quote(n) for n in names)
    return (
        "export LC_ALL=C; "
        "command -v systemctl >/dev/null 2>&1 || { echo '##NOSYSTEMD'; exit 0; }; "
        f"for u in {units}; do echo \"##SVC $u\"; "
        "systemctl show -p Id -p Description -p LoadState -p ActiveState -p SubState "
        "-p UnitFileState -p MainPID -p ActiveEnterTimestampMonotonic -- \"$u\" 2>&1; done"
    )


def parse_linux_services(raw: str, names: list[str]) -> list[ServiceInfo]:
    """Interpreta `systemctl show`: la verdad es ActiveState/SubState, no el código de salida."""
    if "##NOSYSTEMD" in raw:
        return [ServiceInfo(name=n, state=ServiceState.UNKNOWN, state_raw="systemctl no disponible") for n in names]
    blocks: dict[str, dict[str, str]] = {}
    current: dict[str, str] | None = None
    for line in raw.splitlines():
        if line.startswith("##SVC "):
            current = blocks.setdefault(line[6:].strip(), {})
        elif current is not None and "=" in line:
            key, _, value = line.partition("=")
            current[key.strip()] = value.strip()
        elif current is not None and line.strip():
            current.setdefault("_error", line.strip())
    result: list[ServiceInfo] = []
    for name in names:
        data = blocks.get(name)
        if not data or "ActiveState" not in data:
            note = (data or {}).get("_error", "sin respuesta")
            result.append(ServiceInfo(name=name, state=ServiceState.UNKNOWN, state_raw=note[:80]))
            continue
        load, active, sub = data.get("LoadState", ""), data.get("ActiveState", ""), data.get("SubState", "")
        if load == "not-found":
            state, raw_text = ServiceState.NOT_FOUND, "no instalado"
        else:
            state = {
                "active": ServiceState.ACTIVE,
                "inactive": ServiceState.INACTIVE,
                "failed": ServiceState.FAILED,
                "activating": ServiceState.TRANSITION,
                "deactivating": ServiceState.TRANSITION,
                "reloading": ServiceState.TRANSITION,
            }.get(active, ServiceState.UNKNOWN)
            raw_text = f"{active} ({sub})" if sub else active
        try:
            pid = int(data.get("MainPID", "0")) or None
        except ValueError:
            pid = None
        token = data.get("ActiveEnterTimestampMonotonic", "")
        result.append(
            ServiceInfo(
                name=name,
                display=data.get("Description", "") if load != "not-found" else "",
                state=state,
                state_raw=raw_text,
                start_mode=(data.get("UnitFileState") or None) if load != "not-found" else None,
                pid=pid,
                since_token=token if token not in ("", "0") else None,
            )
        )
    return result


def linux_control_text(action: str, name: str, use_sudo: bool) -> str:
    prefix = "sudo -n " if use_sudo else ""
    return f"{prefix}systemctl {action} -- {shlex.quote(name)}"


# --- Acción 20: explorar carpeta -------------------------------------------------------------


def linux_list_command(root: str, relative: list[str]) -> str:
    """Resuelve la ruta real (sigue enlaces) y solo lista si queda DENTRO de la raíz asignada."""
    target = root.rstrip("/") + "".join("/" + part for part in relative)
    return (
        "export LC_ALL=C; "
        'rp() { realpath -e -- "$1" 2>/dev/null || { [ -e "$1" ] && readlink -f -- "$1" 2>/dev/null; }; }; '
        f"r=$(rp {shlex.quote(root)}) || {{ echo '##ERR no-root'; exit 0; }}; "
        f"t=$(rp {shlex.quote(target)}) || {{ echo '##ERR not-found'; echo \"##ROOT $r\"; exit 0; }}; "
        'case "$t/" in "$r"/*) ;; *) echo \'##ERR outside\'; echo "##ROOT $r"; echo "##REAL $t"; exit 0;; esac; '
        '[ -d "$t" ] || { echo \'##ERR not-dir\'; echo "##ROOT $r"; exit 0; }; '
        'echo "##ROOT $r"; echo "##REAL $t"; echo \'##LIST\'; '
        "find \"$t\" -mindepth 1 -maxdepth 1 "
        "-printf '%y\\t%s\\t%TY-%Tm-%Td %TH:%TM\\t%l\\t%f\\0' 2>/dev/null; "
        "echo; echo '##END'"
    )


_LIST_ERRORS = {
    "no-root": "La carpeta asignada al estudiante no existe en este equipo (usa «Preparar carpetas»).",
    "not-found": "La carpeta pedida no existe.",
    "outside": "La ruta real queda fuera del espacio asignado (por «..» o por un enlace): no se lista.",
    "not-dir": "Esa ruta no es una carpeta.",
}


def parse_linux_listing(raw: str, relative: list[str]) -> FolderListing:
    """Convierte la salida de `linux_list_command` en un listado o en un bloqueo explicado."""
    listing = FolderListing(relative=list(relative), source="realpath + find (no sigue enlaces)",
                            collected_at=time.strftime("%H:%M:%S"))
    head, _, rest = raw.partition("##LIST\n")
    for line in head.splitlines():
        if line.startswith("##ROOT "):
            listing.root = line[7:]
        elif line.startswith("##REAL "):
            listing.path = line[7:]
        elif line.startswith("##ERR "):
            code = line[6:].strip()
            listing.blocked_code = code
            listing.blocked = _LIST_ERRORS.get(code, "No se pudo listar la carpeta.")
    if listing.blocked_code or not rest:
        if not listing.blocked_code:
            listing.blocked_code, listing.blocked = "error", "El equipo no devolvió un listado interpretable."
        return listing
    body, sep, _ = rest.rpartition("\n##END")
    listing.truncated = not sep
    for record in body.split("\0"):
        record = record.strip("\n")
        if not record:
            continue
        fields = record.split("\t", 4)
        if len(fields) < 5:
            continue
        kind_code, size, modified, link, name = fields
        kind = {"d": EntryKind.FOLDER, "f": EntryKind.FILE, "l": EntryKind.SYMLINK}.get(kind_code, EntryKind.OTHER)
        try:
            size_b = int(size) if kind == EntryKind.FILE else None
        except ValueError:
            size_b = None
        listing.entries.append(
            FileEntry(name=name, kind=kind, size_b=size_b, modified=modified or None,
                      link_target=link or None if kind == EntryKind.SYMLINK else None)
        )
    return listing


class LinuxAdapter(OSAdapter):
    """Adaptador de operaciones para distribuciones Linux."""

    def detect_hostname(self) -> str:
        res = self.runner.run("hostname 2>/dev/null", timeout=5.0)
        return res.stdout.strip() if res.exit_code == 0 else ""

    def detect_os(self) -> str:
        res = self.runner.run("uname -s 2>/dev/null", timeout=5.0)
        return "linux" if "linux" in res.stdout.lower() else "desconocido"

    def system_info(self) -> SystemInfoData:
        cmd = (
            "echo '##HOSTNAME'; hostname 2>/dev/null; "
            "echo '##OSREL'; cat /etc/os-release 2>/dev/null; "
            "echo '##KERNEL'; uname -r 2>/dev/null; "
            "echo '##ARCH'; uname -m 2>/dev/null; "
            "echo '##LSCPU'; lscpu 2>/dev/null; "
            "echo '##CPUINFO'; grep -m4 -E 'model name|Model|Hardware' /proc/cpuinfo 2>/dev/null; "
            "echo '##BOARD'; tr -d '\\0' < /proc/device-tree/model 2>/dev/null; "
            "echo '##MEM'; grep -E '^(MemTotal|MemAvailable)' /proc/meminfo 2>/dev/null"
        )
        res = self.runner.run(cmd, timeout=10.0)
        return parse_linux_system_info(res.stdout)

    def resource_snapshot(self) -> ResourceSnapshot:
        cmd = (
            "head -n1 /proc/stat; sleep 1; head -n1 /proc/stat; "
            "echo '##MEM'; grep -E '^(MemTotal|MemAvailable)' /proc/meminfo 2>/dev/null; "
            "echo '##DF'; df -P -B1 / 2>/dev/null"
        )
        res = self.runner.run(cmd, timeout=12.0)
        return parse_linux_resources(res.stdout)

    def cpu_usage(self, window_s: int) -> CpuReading:
        res = self.runner.run(linux_cpu_command(window_s), timeout=window_s + 12.0)
        return parse_linux_cpu(res.stdout, window_s)

    def memory_info(self) -> MemoryReading:
        res = self.runner.run(LINUX_MEMORY_COMMAND, timeout=10.0)
        return parse_linux_memory(res.stdout)

    def storage_info(self) -> list[VolumeInfo]:
        res = self.runner.run(LINUX_STORAGE_COMMAND, timeout=15.0)
        return parse_linux_storage(res.stdout)

    def process_list(self) -> ProcessSnapshot:
        res = self.runner.run(LINUX_PROCESS_COMMAND, timeout=20.0)
        return parse_linux_processes(res.stdout)

    def network_config(self) -> NetworkConfig:
        res = self.runner.run(LINUX_NETWORK_COMMAND, timeout=12.0)
        return parse_linux_network(res.stdout)

    def service_status(self, names: list[str]) -> list[ServiceInfo]:
        res = self.runner.run(linux_service_status_command(names), timeout=15.0)
        return parse_linux_services(res.stdout, names)

    def describe_service_control(self, action: str, name: str, use_sudo: bool = False) -> str:
        return linux_control_text(action, name, use_sudo)

    def service_control(self, action: str, name: str, use_sudo: bool = False) -> ControlResponse:
        if action not in ("start", "stop", "restart"):
            raise ValueError(f"Acción de servicio no permitida: {action}")
        ok, msg = validate_service_name(name)
        if not ok:
            raise ValueError(msg)
        text = linux_control_text(action, name, use_sudo)
        res = self.runner.run(f"export LC_ALL=C; {text}", timeout=45.0)
        blob = f"{res.stderr}\n{res.stdout}".lower()
        denied = res.exit_code != 0 and any(h in blob for h in _PERMISSION_HINTS)
        return ControlResponse(
            command=text, exit_code=res.exit_code, stdout=res.stdout.strip(), stderr=res.stderr.strip(),
            permission_denied=denied,
        )


    def list_folder(self, root: str, relative: list[str]) -> FolderListing:
        for part in relative:
            ok, msg = validate_path_segment(part)
            if not ok:
                raise ValueError(msg)
        res = self.runner.run(linux_list_command(root, relative), timeout=20.0)
        return parse_linux_listing(res.stdout, relative)

    def file_hashes(self, paths: list[str]) -> dict[str, FileHash]:
        result: dict[str, FileHash] = {}
        for start in range(0, len(paths), 40):  # lotes: cada orden se mantiene corta
            chunk = paths[start:start + 40]
            res = self.runner.run(linux_hash_command(chunk), timeout=120.0)
            result.update(parse_hashes(res.stdout, chunk))
        return result

    def make_dirs(self, paths: list[str]) -> FileOpResponse:
        out = FileOpResponse(ok=True, command="mkdir -p")
        for start in range(0, len(paths), 40):
            cmd = linux_mkdir_command(paths[start:start + 40])
            res = self.runner.run(cmd, timeout=30.0)
            out = parse_file_op("mkdir -p", res.stdout, res.stderr, res.exit_code)
            if not out.ok:
                return out
        return out

    def copy_files(self, pairs: list[tuple[str, str]], overwrite: bool = False) -> FileOpResponse:
        out = FileOpResponse(ok=True, command="cp -p")
        for start in range(0, len(pairs), 20):
            cmd = linux_copy_command(pairs[start:start + 20], overwrite)
            res = self.runner.run(cmd, timeout=300.0)
            out = parse_file_op("cp -p", res.stdout, res.stderr, res.exit_code)
            if not out.ok:
                return out
        return out

    def delete_paths(self, items: list[tuple[str, str]]) -> dict[str, DeleteResult]:
        result: dict[str, DeleteResult] = {}
        for start in range(0, len(items), 20):
            chunk = items[start:start + 20]
            res = self.runner.run(linux_delete_command(chunk), timeout=60.0)
            result.update(parse_deletes(res.stdout, chunk))
        return result

    def move_file(self, source: str, target: str, overwrite: bool = False) -> FileOpResponse:
        res = self.runner.run(linux_move_command(source, target, overwrite), timeout=30.0)
        return parse_file_op("mv", res.stdout, res.stderr, res.exit_code)

    def privilege_level(self) -> str:
        res = self.runner.run("id -u 2>/dev/null; id -nG 2>/dev/null", timeout=5.0)
        lines = res.stdout.splitlines()
        if len(lines) >= 1 and lines[0].strip() == "0":
            return "administrador (root)"
        if len(lines) >= 2:
            groups = lines[1].split()
            if "sudo" in groups or "wheel" in groups or "admin" in groups:
                return "administrador (sudo)"
        return "usuario estándar"

    def prepare_student_folder(
        self,
        base_dir: str,
        student_id: str,
        id_txt_content: str,
        subfolders: list[str],
    ) -> FolderPrepResult:
        """Crea la estructura física en Linux respetando la existencia previa."""
        clean_base = base_dir.rstrip("/")
        student_path = f"{clean_base}/{student_id}"

        # Preparar cargas Base64
        b64_id_txt = base64.b64encode(id_txt_content.encode("utf-8")).decode("ascii")
        csv_header = "id_sesion,id_operacion,estudiante,equipo,fecha_hora,zona_horaria,accion,origen,destino,resultado,error,evidencia\n"
        b64_csv = base64.b64encode(csv_header.encode("utf-8")).decode("ascii")

        # Script sh con verificación física por elemento
        mkdir_parts = " ".join([shlex.quote(f"{student_path}/{sf}") for sf in subfolders])
        pre_check = " ".join(
            [shlex.quote(f"{student_path}/{sf}") for sf in subfolders]
            + [shlex.quote(student_path + "/identificacion.txt"), shlex.quote(student_path + "/actividad.csv")]
        )
        sh_script = f"""
for d in {pre_check}; do
    if [ -e "$d" ]; then echo "PRE:$d"; fi
done
mkdir -p {mkdir_parts} 2>/dev/null
if [ ! -d {shlex.quote(student_path)} ]; then
    echo "ERROR_PERM"; exit 1
fi

ID_FILE={shlex.quote(student_path + "/identificacion.txt")}
if [ -f "$ID_FILE" ]; then
    echo "---" >> "$ID_FILE"
fi
printf '%s' '{b64_id_txt}' | base64 -d >> "$ID_FILE"

CSV_FILE={shlex.quote(student_path + "/actividad.csv")}
if [ ! -f "$CSV_FILE" ]; then
    printf '%s' '{b64_csv}' | base64 -d > "$CSV_FILE"
fi

# Verificación física
for d in {mkdir_parts}; do
    if [ -d "$d" ]; then echo "DIR_OK:$d"; else echo "DIR_FAIL:$d"; fi
done
if [ -f "$ID_FILE" ]; then echo "FILE_OK:$ID_FILE"; else echo "FILE_FAIL:$ID_FILE"; fi
if [ -f "$CSV_FILE" ]; then echo "FILE_OK:$CSV_FILE"; else echo "FILE_FAIL:$CSV_FILE"; fi
"""
        res = self.runner.run(sh_script, timeout=15.0)
        items: list[dict[str, Any]] = []

        if "ERROR_PERM" in res.stdout or res.exit_code != 0:
            return FolderPrepResult(
                target="Linux",
                base_path=base_dir,
                student_folder=student_path,
                all_verified=False,
                error=f"Permisos insuficientes en {clean_base}: solicite permisos para la cuenta.",
            )

        all_ok = True
        for sf in subfolders:
            p = f"{student_path}/{sf}"
            ok = f"DIR_OK:{p}" in res.stdout
            items.append({"path": p, "type": "dir", "verified": ok, "existed": f"PRE:{p}" in res.stdout})
            if not ok:
                all_ok = False

        id_p = f"{student_path}/identificacion.txt"
        id_ok = f"FILE_OK:{id_p}" in res.stdout
        items.append({"path": id_p, "type": "file", "verified": id_ok, "existed": f"PRE:{id_p}" in res.stdout})
        if not id_ok:
            all_ok = False

        csv_p = f"{student_path}/actividad.csv"
        csv_ok = f"FILE_OK:{csv_p}" in res.stdout
        items.append({"path": csv_p, "type": "file", "verified": csv_ok, "existed": f"PRE:{csv_p}" in res.stdout})
        if not csv_ok:
            all_ok = False

        return FolderPrepResult(
            target="Linux",
            base_path=base_dir,
            student_folder=student_path,
            items=items,
            all_verified=all_ok,
        )
