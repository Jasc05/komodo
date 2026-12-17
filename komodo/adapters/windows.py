"""Adaptador para sistemas operativos Windows (mini PC BOSGAME, Windows 10/11)."""

from __future__ import annotations

import base64
import ipaddress
import json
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
from komodo.adapters.windows_files import (
    parse_windows_deletes,
    parse_windows_file_op,
    parse_windows_hashes,
    windows_copy_script,
    windows_delete_script,
    windows_hash_script,
    windows_mkdir_script,
    windows_move_script,
)
from komodo.core.validators import validate_path_segment, validate_service_name

# Prefijo para suprimir barras de progreso molestas y fijar salida UTF-8
PS_PREFIX = (
    "$ProgressPreference='SilentlyContinue';$ErrorActionPreference='Stop';"
    "try{[Console]::OutputEncoding=New-Object System.Text.UTF8Encoding($false)}catch{};"
)


# cmd.exe (shell por defecto de OpenSSH en Windows) rechaza líneas de más de 8191 caracteres
MAX_COMMAND_CHARS = 8000


def _minify_ps(script: str) -> str:
    """Quita comentarios de línea completa, sangrías y líneas vacías para acortar el comando."""
    lines = []
    for raw in script.splitlines():
        line = raw.strip()
        if line and not line.startswith("#"):
            lines.append(line)
    return "\n".join(lines)


def ps_command(script: str) -> str:
    """Empaqueta un script de PowerShell como comando seguro para cmd.exe mediante Base64 UTF-16LE."""
    body = PS_PREFIX + _minify_ps(script)
    payload = base64.b64encode(body.encode("utf-16-le")).decode("ascii")
    return (
        "powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass "
        f"-EncodedCommand {payload}"
    )


def parse_windows_system_info(raw: str) -> SystemInfoData:
    """Función pura para parsear la respuesta JSON de información del equipo en Windows."""
    info = SystemInfoData()
    clean_raw = raw.strip()

    # Si hay mensajes antes o después del JSON, localizar llaves
    start_idx = clean_raw.find("{")
    end_idx = clean_raw.rfind("}")
    if start_idx == -1 or end_idx == -1:
        return info

    try:
        data = json.loads(clean_raw[start_idx : end_idx + 1])
    except json.JSONDecodeError:
        return info

    info.hostname = str(data.get("hostname", "No disponible"))
    info.os_name = str(data.get("os", "Microsoft Windows"))
    ver = str(data.get("version", ""))
    build = str(data.get("build", ""))
    info.os_version = f"{ver} (Compilación {build})" if build else (ver or "No disponible")

    arch = str(data.get("arch") or "").strip()
    raw = str(data.get("arch_raw") or "").strip().upper()
    names = {"AMD64": "64 bits (x64)", "ARM64": "64 bits (ARM64)", "X86": "32 bits (x86)"}
    # OSArchitecture cambia según el idioma de Windows («64-bit» / «64 bits»): se prefiere la variable de entorno
    info.architecture = names.get(raw) or arch or raw or "No disponible"

    info.cpu_model = str(data.get("cpu", "No disponible"))
    info.cpu_cores = data.get("cores")

    ram_bytes = data.get("ram_bytes")
    if ram_bytes:
        try:
            b = int(ram_bytes)
            info.installed_ram_bytes = b
            info.installed_ram_gib = round(b / (1024**3), 1)
        except (ValueError, TypeError):
            pass

    return info


def parse_windows_resources(raw: str) -> ResourceSnapshot:
    """Función pura para parsear la respuesta JSON de recursos en Windows."""
    clean_raw = raw.strip()
    start_idx = clean_raw.find("{")
    end_idx = clean_raw.rfind("}")
    if start_idx == -1 or end_idx == -1:
        return ResourceSnapshot(None, None, None, None, [], time.strftime("%H:%M:%S"))

    try:
        data = json.loads(clean_raw[start_idx : end_idx + 1])
    except json.JSONDecodeError:
        return ResourceSnapshot(None, None, None, None, [], time.strftime("%H:%M:%S"))

    # CPU
    cpu_val = data.get("cpu")
    cpu_percent = round(float(cpu_val), 1) if cpu_val is not None else None

    # RAM (desde kB a bytes)
    ram_total_kb = data.get("ram_total_kb")
    ram_free_kb = data.get("ram_free_kb")
    ram_total_b = int(ram_total_kb) * 1024 if ram_total_kb is not None else None
    ram_avail_b = int(ram_free_kb) * 1024 if ram_free_kb is not None else None
    ram_used_b = (ram_total_b - ram_avail_b) if (ram_total_b and ram_avail_b) else None

    # Disco principal
    disks: list[DiskInfo] = []
    disk_id = str(data.get("disk", "C:"))
    d_size = data.get("disk_size")
    d_free = data.get("disk_free")
    if d_size is not None and d_free is not None:
        try:
            tot = int(d_size)
            fr = int(d_free)
            usd = max(0, tot - fr)
            disks.append(DiskInfo(mount_point=disk_id, total_bytes=tot, used_bytes=usd, free_bytes=fr))
        except (ValueError, TypeError):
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
# Acciones 9 a 13: scripts de PowerShell (siempre CIM, que no depende del idioma de Windows)
# y parsers puros de su salida JSON. Cada script debe caber en ~2500 caracteres.
# ----------------------------------------------------------------------------------------

KIB = 1024
MIB = 1024 * 1024


def _load_json(raw: str):
    """Extrae el primer objeto o lista JSON de la salida (tolera BOM y texto antes o después)."""
    text = raw.strip().lstrip("\ufeff")
    starts = [(text.find(ch), ch) for ch in "{[" if text.find(ch) != -1]
    if not starts:
        return None
    pos, opener = min(starts)
    closer = "}" if opener == "{" else "]"
    end = text.rfind(closer)
    if end < pos:
        return None
    try:
        return json.loads(text[pos : end + 1])
    except json.JSONDecodeError:
        return None


def _as_list(value) -> list:
    """PowerShell devuelve un escalar cuando hay un solo elemento: se normaliza a lista."""
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _num(value) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


# --- Acción 9: uso de CPU ---

WINDOWS_CPU_SOURCE = (
    "Win32_Processor.LoadPercentage (WMI: media del último segundo), una muestra por segundo; "
    "el porcentaje es el promedio de las muestras"
)


def windows_cpu_script(window_s: int) -> str:
    n = int(window_s)
    return (
        f"$s=@();1..{n}|%{{Start-Sleep -Seconds 1;"
        "$v=(Get-CimInstance Win32_Processor|Measure-Object LoadPercentage -Average).Average;"
        "if($v -ne $null){$s+=[double]$v}};"
        "$c=(Get-CimInstance Win32_ComputerSystem).NumberOfLogicalProcessors;"
        "[pscustomobject]@{samples=@($s);cores=$c}|ConvertTo-Json -Compress"
    )


def parse_windows_cpu(raw: str, window_s: int) -> CpuReading:
    reading = CpuReading(
        percent=None, window_s=window_s, source=WINDOWS_CPU_SOURCE, collected_at=time.strftime("%H:%M:%S")
    )
    data = _load_json(raw)
    if not isinstance(data, dict):
        return reading
    samples = [max(0.0, min(100.0, v)) for v in (_num(x) for x in _as_list(data.get("samples"))) if v is not None]
    reading.samples = [round(v, 1) for v in samples]
    if samples:
        reading.percent = round(sum(samples) / len(samples), 1)
    cores = _num(data.get("cores"))
    reading.logical_cores = int(cores) if cores else None
    return reading


# --- Acción 10: memoria RAM ---

WINDOWS_AVAILABLE_SOURCE = (
    "FreePhysicalMemory (Win32_OperatingSystem): memoria física libre y disponible según WMI. "
    "El Administrador de tareas puede mostrar un valor distinto en «Disponible» porque cuenta la lista de espera."
)

WINDOWS_MEMORY_SCRIPT = (
    "$o=Get-CimInstance Win32_OperatingSystem;$p=@(Get-CimInstance Win32_PageFileUsage);"
    "[pscustomobject]@{total_kb=$o.TotalVisibleMemorySize;free_kb=$o.FreePhysicalMemory;"
    "pf_total_mb=($p|Measure-Object AllocatedBaseSize -Sum).Sum;"
    "pf_used_mb=($p|Measure-Object CurrentUsage -Sum).Sum}|ConvertTo-Json -Compress"
)


def parse_windows_memory(raw: str) -> MemoryReading:
    reading = MemoryReading(collected_at=time.strftime("%H:%M:%S"))
    data = _load_json(raw)
    if not isinstance(data, dict):
        return reading
    total_kb, free_kb = _num(data.get("total_kb")), _num(data.get("free_kb"))
    if total_kb:
        reading.total_b = int(total_kb * KIB)
        if free_kb is not None:
            free_kb = min(free_kb, total_kb)
            reading.available_b = reading.free_b = int(free_kb * KIB)
            reading.used_b = int((total_kb - free_kb) * KIB)
            reading.available_source = WINDOWS_AVAILABLE_SOURCE
    pf_total, pf_used = _num(data.get("pf_total_mb")), _num(data.get("pf_used_mb"))
    if pf_total is not None:
        reading.swap_total_b = int(pf_total * MIB)
        reading.swap_used_b = int(pf_used * MIB) if pf_used is not None else None
    return reading


# --- Acción 11: almacenamiento ---

WINDOWS_STORAGE_SCRIPT = (
    '$r=foreach($d in Get-CimInstance Win32_LogicalDisk -Filter "DriveType=2 OR DriveType=3"){'
    "if($d.Size){[pscustomobject]@{id=$d.DeviceID;label=$d.VolumeName;fs=$d.FileSystem;"
    "type=[int]$d.DriveType;size=[int64]$d.Size;free=[int64]$d.FreeSpace}}};"
    "ConvertTo-Json -Compress -InputObject @($r)"
)

_WINDOWS_DRIVE_KIND = {2: "Extraíble", 3: "Fijo"}


def parse_windows_storage(raw: str) -> list[VolumeInfo]:
    volumes: list[VolumeInfo] = []
    for entry in _as_list(_load_json(raw)):
        if not isinstance(entry, dict):
            continue
        size, free = _num(entry.get("size")), _num(entry.get("free"))
        drive = str(entry.get("id") or "").strip()
        if not drive or not size or size <= 0 or free is None:
            continue
        total, free_b = int(size), int(min(free, size))
        volumes.append(
            VolumeInfo(
                mount_point=drive, total_bytes=total, used_bytes=total - free_b, free_bytes=free_b,
                device=str(entry.get("label") or "").strip(), fs_type=str(entry.get("fs") or "").strip(),
                kind=_WINDOWS_DRIVE_KIND.get(int(_num(entry.get("type")) or 0), "Otro"),
            )
        )
    volumes.sort(key=lambda v: v.mount_point)
    return volumes


# --- Acción 12: procesos ---

WINDOWS_PROCESS_SOURCE = (
    "Win32_Process leído dos veces con ~1 s de diferencia: CPU % = Δ(KernelModeTime + UserModeTime) / Δtiempo / núcleos"
)

WINDOWS_PROCESS_SCRIPT = (
    "$n=[Environment]::ProcessorCount;$a=@{};$w=[Diagnostics.Stopwatch]::StartNew();"
    "foreach($p in Get-CimInstance Win32_Process){$a[[int]$p.ProcessId]=[int64]$p.KernelModeTime+[int64]$p.UserModeTime};"
    "$t1=$w.Elapsed.TotalSeconds;Start-Sleep -Milliseconds 1000;"
    "$b=@(Get-CimInstance Win32_Process);$dt=$w.Elapsed.TotalSeconds-$t1;"
    "$r=foreach($p in $b){$i=[int]$p.ProcessId;if($i -eq 0){continue};"
    "$t=[int64]$p.KernelModeTime+[int64]$p.UserModeTime;$c=$null;"
    "if($a.ContainsKey($i)){$c=[math]::Round(($t-$a[$i])/1e7/$dt/$n*100,1)};"
    "[pscustomobject]@{pid=$i;name=$p.Name;cpu=$c;cpu_s=[math]::Round($t/1e7,1);"
    "mem=[int64]$p.WorkingSetSize;threads=[int]$p.ThreadCount}};"
    "[pscustomobject]@{cores=$n;window=[math]::Round($dt,2);procs=@($r)}|ConvertTo-Json -Compress -Depth 3"
)


def parse_windows_processes(raw: str) -> ProcessSnapshot:
    snapshot = ProcessSnapshot(source=WINDOWS_PROCESS_SOURCE, collected_at=time.strftime("%H:%M:%S"))
    data = _load_json(raw)
    if not isinstance(data, dict):
        return snapshot
    cores, window = _num(data.get("cores")), _num(data.get("window"))
    snapshot.logical_cores = int(cores) if cores else None
    snapshot.window_s = window if window and window > 0 else None
    for entry in _as_list(data.get("procs")):
        if not isinstance(entry, dict) or _num(entry.get("pid")) is None:
            continue
        cpu = _num(entry.get("cpu"))
        mem, threads = _num(entry.get("mem")), _num(entry.get("threads"))
        snapshot.items.append(
            ProcessInfo(
                pid=int(entry["pid"]),
                name=str(entry.get("name") or "(sin nombre)"),
                cpu_percent=max(0.0, min(100.0, cpu)) if cpu is not None else None,
                memory_b=int(mem) if mem is not None else None,
                threads=int(threads) if threads is not None else None,
                cpu_time_s=_num(entry.get("cpu_s")),
            )
        )
    snapshot.notes.append("Se omite «System Idle Process» (PID 0): representa tiempo ocioso, no un programa.")
    snapshot.notes.append("La memoria es el conjunto de trabajo (WorkingSetSize): memoria física en uso por el proceso.")
    snapshot.items.sort(key=lambda p: (-(p.cpu_percent or 0.0), -(p.memory_b or 0), p.pid))
    return snapshot


# --- Acción 13: configuración de red ---

WINDOWS_NETWORK_SOURCE = "Win32_NetworkAdapterConfiguration + Win32_NetworkAdapter (CIM)"

WINDOWS_NETWORK_SCRIPT = (
    "$ad=@{};foreach($x in Get-CimInstance Win32_NetworkAdapter){$ad[[int]$x.Index]=$x};"
    "$r=foreach($c in Get-CimInstance Win32_NetworkAdapterConfiguration -Filter 'IPEnabled=True'){"
    "$a=$ad[[int]$c.Index];$up=$null;if($a){$up=($a.NetConnectionStatus -eq 2)};"
    "[pscustomobject]@{name=$a.NetConnectionID;desc=$c.Description;mac=$c.MACAddress;up=$up;"
    "ip=@($c.IPAddress);mask=@($c.IPSubnet);gw=@($c.DefaultIPGateway);dns=@($c.DNSServerSearchOrder)}};"
    "ConvertTo-Json -Compress -Depth 4 -InputObject @($r)"
)


def _prefix_from_mask(address: str, mask: str | None) -> int | None:
    """IPv4: máscara decimal → prefijo. IPv6: PowerShell ya entrega el prefijo como número."""
    if not mask:
        return None
    try:
        if ":" in address:
            return int(mask)
        return bin(int(ipaddress.IPv4Address(mask))).count("1")
    except ValueError:
        return None


def parse_windows_network(raw: str) -> NetworkConfig:
    config = NetworkConfig(source=WINDOWS_NETWORK_SOURCE, collected_at=time.strftime("%H:%M:%S"))
    for entry in _as_list(_load_json(raw)):
        if not isinstance(entry, dict):
            continue
        ips = [str(x) for x in _as_list(entry.get("ip")) if x]
        masks = [str(x) if x else None for x in _as_list(entry.get("mask"))]
        up = entry.get("up")
        config.interfaces.append(
            NetInterface(
                name=str(entry.get("name") or entry.get("desc") or "(sin nombre)"),
                description=str(entry.get("desc") or ""),
                mac=str(entry.get("mac")).lower() if entry.get("mac") else None,
                state=("Activa" if up else "Inactiva") if isinstance(up, bool) else None,
                addresses=[
                    NetAddress(ip, _prefix_from_mask(ip, masks[i] if i < len(masks) else None))
                    for i, ip in enumerate(ips)
                ],
                gateways=[str(x) for x in _as_list(entry.get("gw")) if x],
                dns=[str(x) for x in _as_list(entry.get("dns")) if x],
            )
        )
    return config


# --- Acciones 16 a 19: servicios (CIM Win32_Service) -----------------------------------------

WINDOWS_SERVICE_SOURCE = "Win32_Service (CIM): State, StartMode y ProcessId de cada servicio"


def _ps_quote(text: str) -> str:
    """Literal de PowerShell entre comillas simples (las comillas se duplican)."""
    return "'" + text.replace("'", "''") + "'"


def windows_service_status_script(names: list[str]) -> str:
    for name in names:
        ok, msg = validate_service_name(name)
        if not ok:
            raise ValueError(msg)
    listed = ",".join(_ps_quote(n) for n in names)
    return (
        f"$n=@({listed});"
        "$r=@(Get-CimInstance Win32_Service|Where-Object{$n -contains $_.Name}|"
        "ForEach-Object{[pscustomobject]@{n=$_.Name;d=$_.DisplayName;s=$_.State;m=$_.StartMode;p=[int]$_.ProcessId}});"
        "ConvertTo-Json -Compress -InputObject @{services=$r}"
    )


def parse_windows_services(raw: str, names: list[str]) -> list[ServiceInfo]:
    """Win32_Service solo devuelve los servicios que existen: los ausentes son «no instalado»."""
    data = _load_json(raw)
    found: dict[str, dict] = {}
    if isinstance(data, dict):
        for item in _as_list(data.get("services")):
            if isinstance(item, dict) and item.get("n"):
                found[str(item["n"]).lower()] = item
    elif data is None:
        return [ServiceInfo(name=n, state=ServiceState.UNKNOWN, state_raw="sin respuesta interpretable") for n in names]
    result: list[ServiceInfo] = []
    for name in names:
        item = found.get(name.lower())
        if item is None:
            result.append(ServiceInfo(name=name, state=ServiceState.NOT_FOUND, state_raw="no instalado"))
            continue
        raw_state = str(item.get("s") or "")
        state = {
            "Running": ServiceState.ACTIVE,
            "Stopped": ServiceState.INACTIVE,
            "Start Pending": ServiceState.TRANSITION,
            "Stop Pending": ServiceState.TRANSITION,
            "Continue Pending": ServiceState.TRANSITION,
            "Pause Pending": ServiceState.TRANSITION,
            "Paused": ServiceState.INACTIVE,
        }.get(raw_state, ServiceState.UNKNOWN)
        pid = item.get("p")
        result.append(
            ServiceInfo(
                name=str(item.get("n")), display=str(item.get("d") or ""), state=state, state_raw=raw_state,
                start_mode=str(item.get("m")) if item.get("m") else None,
                pid=int(pid) if isinstance(pid, (int, float)) and pid else None,
            )
        )
    return result


_WINDOWS_VERBS = {"start": "Start-Service", "stop": "Stop-Service", "restart": "Restart-Service"}


def windows_control_text(action: str, name: str) -> str:
    return f"{_WINDOWS_VERBS[action]} -Name {_ps_quote(name)}"


def windows_control_script(action: str, name: str) -> str:
    """Orden única; ante error devuelve el código nativo (5 = acceso denegado) sin depender del idioma."""
    return (
        "try{" + windows_control_text(action, name) + " -ErrorAction Stop;'OK'}"
        "catch{$c=0;$i=$_.Exception;while($i){if($i -is [System.ComponentModel.Win32Exception]){$c=$i.NativeErrorCode};"
        "$i=$i.InnerException};'ERR:'+$c+':'+$_.Exception.Message;exit 1}"
    )


# --- Acción 20: explorar carpeta -------------------------------------------------------------


def windows_list_script(root: str, relative: list[str]) -> str:
    """Recorre nivel por nivel: cualquier punto de reanálisis (enlace o unión) bloquea la salida."""
    rel = ",".join(_ps_quote(part) for part in relative)
    return (
        f"$root={_ps_quote(root)};$rel=@({rel});"
        "$res=@{err=$null;root=$null;real=$null;entries=@()};"
        "try{"
        "if(-not(Test-Path -LiteralPath $root -PathType Container)){$res.err='no-root'}else{"
        "$rf=[IO.Path]::GetFullPath($root).TrimEnd('\\');$res.root=$rf;$p=$rf;"
        "foreach($seg in $rel){$p=Join-Path $p $seg;"
        "if(-not(Test-Path -LiteralPath $p)){$res.err='not-found';break};"
        "if((Get-Item -LiteralPath $p -Force).Attributes -band [IO.FileAttributes]::ReparsePoint){$res.err='outside';break}};"
        "if(-not $res.err){$f=[IO.Path]::GetFullPath($p);"
        "if(-not(($f.TrimEnd('\\')+'\\').StartsWith($rf+'\\',[StringComparison]::OrdinalIgnoreCase))){$res.err='outside'}"
        "elseif(-not(Test-Path -LiteralPath $f -PathType Container)){$res.err='not-dir'}"
        "else{$res.real=$f;$res.entries=@(Get-ChildItem -LiteralPath $f -Force|ForEach-Object{"
        "[pscustomobject]@{n=$_.Name;d=[bool]$_.PSIsContainer;s=$(if($_.PSIsContainer){$null}else{[int64]$_.Length});"
        "m=$_.LastWriteTime.ToString('yyyy-MM-dd HH:mm');"
        "l=[bool]($_.Attributes -band [IO.FileAttributes]::ReparsePoint);t=($_.Target -join ';')}})}}}"
        "}catch{$res.err='error:'+$_.Exception.Message};"
        "ConvertTo-Json -Compress -Depth 4 -InputObject $res"
    )


def windows_reveal_script(path: str, max_entries: int) -> str:
    """Lista UNA carpeta cualquiera sin modificar nada (acción 31). No sigue enlaces: los marca."""
    return (
        f"$p={_ps_quote(path)};$rev=@{{err=$null;real=$null;trunc=$false;entries=@()}};"
        "try{"
        "if(-not(Test-Path -LiteralPath $p)){$rev.err='not-found'}"
        "elseif(-not(Test-Path -LiteralPath $p -PathType Container)){$rev.err='not-dir'}"
        "else{$f=[IO.Path]::GetFullPath($p);$rev.real=$f;"
        f"$all=@(Get-ChildItem -LiteralPath $f -Force -ErrorAction Stop|Select-Object -First {max_entries + 1});"
        f"if($all.Count -gt {max_entries}){{$rev.trunc=$true;$all=@($all|Select-Object -First {max_entries})}};"
        "$rev.entries=@($all|ForEach-Object{"
        "[pscustomobject]@{n=$_.Name;d=[bool]$_.PSIsContainer;s=$(if($_.PSIsContainer){$null}else{[int64]$_.Length});"
        "m=$_.LastWriteTime.ToString('yyyy-MM-dd HH:mm');"
        "l=[bool]($_.Attributes -band [IO.FileAttributes]::ReparsePoint);t=($_.Target -join ';')}})}"
        "}catch{if($_.CategoryInfo.Category -eq 'PermissionDenied' -or $_.Exception -is [UnauthorizedAccessException]){$rev.err='denied'}"
        "else{$rev.err='error:'+$_.Exception.Message}};"
        "ConvertTo-Json -Compress -Depth 4 -InputObject $rev"
    )


REVEAL_ERRORS = {
    "not-found": "La carpeta no existe en el equipo. Revisa la ruta que entregó el docente (mayúsculas, espacios y unidad).",
    "not-dir": "Esa ruta es un archivo, no una carpeta.",
    "denied": "El equipo negó el permiso para leer esa carpeta con esta cuenta. Pide al docente que la autorice.",
}


def parse_reveal_listing(raw: str, path: str) -> FolderListing:
    listing = parse_windows_listing(raw, [])
    data = _load_json(raw)
    listing.source = "Get-ChildItem (solo lectura, sin seguir enlaces)"
    if not isinstance(data, dict):
        return listing
    err = data.get("err")
    if err:
        err = str(err)
        listing.blocked_code = "error" if err.startswith("error:") else err
        listing.blocked = REVEAL_ERRORS.get(err, f"No se pudo leer la carpeta ({err[6:]}).")
    listing.truncated = bool(data.get("trunc"))
    listing.path = str(data.get("real") or path)
    return listing


def parse_windows_listing(raw: str, relative: list[str]) -> FolderListing:
    from komodo.adapters.linux import _LIST_ERRORS  # mismos mensajes en ambos sistemas

    listing = FolderListing(relative=list(relative), source="GetFullPath + Get-ChildItem (sin seguir enlaces)",
                            collected_at=time.strftime("%H:%M:%S"))
    data = _load_json(raw)
    if not isinstance(data, dict):
        listing.blocked_code, listing.blocked = "error", "El equipo no devolvió un listado interpretable."
        return listing
    listing.root = str(data.get("root") or "")
    listing.path = str(data.get("real") or "")
    err = data.get("err")
    if err:
        err = str(err)
        listing.blocked_code = "error" if err.startswith("error:") else err
        listing.blocked = _LIST_ERRORS.get(err, f"No se pudo listar la carpeta ({err[6:]}).")
        return listing
    for item in _as_list(data.get("entries")):
        if not isinstance(item, dict) or not item.get("n"):
            continue
        if item.get("l"):
            kind = EntryKind.SYMLINK
        elif item.get("d"):
            kind = EntryKind.FOLDER
        else:
            kind = EntryKind.FILE
        size = item.get("s")
        listing.entries.append(
            FileEntry(
                name=str(item["n"]), kind=kind,
                size_b=int(size) if kind == EntryKind.FILE and isinstance(size, (int, float)) else None,
                modified=str(item.get("m")) or None,
                link_target=(str(item.get("t")) or None) if kind == EntryKind.SYMLINK else None,
            )
        )
    return listing


class WindowsAdapter(OSAdapter):
    """Adaptador de operaciones remotas para Windows usando PowerShell seguro."""

    def detect_hostname(self) -> str:
        cmd = ps_command("$env:COMPUTERNAME")
        res = self.runner.run(cmd, timeout=8.0)
        return res.stdout.strip() if res.exit_code == 0 else ""

    def detect_os(self) -> str:
        res = self.runner.run("cmd.exe /c ver", timeout=5.0)
        return "windows" if "windows" in res.stdout.lower() else "desconocido"

    def system_info(self) -> SystemInfoData:
        ps_script = """
$os = Get-CimInstance Win32_OperatingSystem -ErrorAction SilentlyContinue
$cs = Get-CimInstance Win32_ComputerSystem -ErrorAction SilentlyContinue
$cpu = Get-CimInstance Win32_Processor -ErrorAction SilentlyContinue | Select-Object -First 1
[pscustomobject]@{
    hostname = $env:COMPUTERNAME
    os = $os.Caption
    version = $os.Version
    build = $os.BuildNumber
    arch = $os.OSArchitecture
    arch_raw = $env:PROCESSOR_ARCHITECTURE
    cpu = if ($cpu) { $cpu.Name.Trim() } else { "Desconocido" }
    cores = if ($cpu) { $cpu.NumberOfCores } else { $null }
    ram_bytes = if ($cs) { [int64]$cs.TotalPhysicalMemory } else { $null }
} | ConvertTo-Json -Compress
"""
        cmd = ps_command(ps_script)
        res = self.runner.run(cmd, timeout=15.0)
        return parse_windows_system_info(res.stdout)

    def resource_snapshot(self) -> ResourceSnapshot:
        ps_script = """
$os = Get-CimInstance Win32_OperatingSystem -ErrorAction SilentlyContinue
$cpuMeas = Get-CimInstance Win32_Processor -ErrorAction SilentlyContinue | Measure-Object -Property LoadPercentage -Average
$sd = $env:SystemDrive
$d = Get-CimInstance Win32_LogicalDisk -Filter "DeviceID='$sd'" -ErrorAction SilentlyContinue
[pscustomobject]@{
    cpu = $cpuMeas.Average
    ram_total_kb = $os.TotalVisibleMemorySize
    ram_free_kb = $os.FreePhysicalMemory
    disk = $sd
    disk_size = if ($d) { [int64]$d.Size } else { $null }
    disk_free = if ($d) { [int64]$d.FreeSpace } else { $null }
} | ConvertTo-Json -Compress
"""
        cmd = ps_command(ps_script)
        res = self.runner.run(cmd, timeout=12.0)
        return parse_windows_resources(res.stdout)

    def cpu_usage(self, window_s: int) -> CpuReading:
        res = self.runner.run(ps_command(windows_cpu_script(window_s)), timeout=window_s + 20.0)
        return parse_windows_cpu(res.stdout, window_s)

    def memory_info(self) -> MemoryReading:
        res = self.runner.run(ps_command(WINDOWS_MEMORY_SCRIPT), timeout=15.0)
        return parse_windows_memory(res.stdout)

    def storage_info(self) -> list[VolumeInfo]:
        res = self.runner.run(ps_command(WINDOWS_STORAGE_SCRIPT), timeout=15.0)
        return parse_windows_storage(res.stdout)

    def process_list(self) -> ProcessSnapshot:
        res = self.runner.run(ps_command(WINDOWS_PROCESS_SCRIPT), timeout=30.0)
        return parse_windows_processes(res.stdout)

    def network_config(self) -> NetworkConfig:
        res = self.runner.run(ps_command(WINDOWS_NETWORK_SCRIPT), timeout=20.0)
        return parse_windows_network(res.stdout)

    def service_status(self, names: list[str]) -> list[ServiceInfo]:
        res = self.runner.run(ps_command(windows_service_status_script(names)), timeout=20.0)
        return parse_windows_services(res.stdout, names)

    def describe_service_control(self, action: str, name: str, use_sudo: bool = False) -> str:
        return windows_control_text(action, name)

    def service_control(self, action: str, name: str, use_sudo: bool = False) -> ControlResponse:
        if action not in _WINDOWS_VERBS:
            raise ValueError(f"Acción de servicio no permitida: {action}")
        ok, msg = validate_service_name(name)
        if not ok:
            raise ValueError(msg)
        res = self.runner.run(ps_command(windows_control_script(action, name)), timeout=60.0)
        out = res.stdout.strip()
        denied = res.exit_code != 0 and out.startswith("ERR:5:")
        return ControlResponse(
            command=windows_control_text(action, name), exit_code=res.exit_code, stdout=out,
            stderr=res.stderr.strip(), permission_denied=denied,
        )

    def list_folder(self, root: str, relative: list[str]) -> FolderListing:
        for part in relative:
            ok, msg = validate_path_segment(part)
            if not ok:
                raise ValueError(msg)
        res = self.runner.run(ps_command(windows_list_script(root, relative)), timeout=25.0)
        return parse_windows_listing(res.stdout, relative)

    def list_reveal(self, path: str) -> FolderListing:
        from komodo.config.constants import REVEAL_MAX_ENTRIES

        res = self.runner.run(ps_command(windows_reveal_script(path, REVEAL_MAX_ENTRIES)), timeout=25.0)
        return parse_reveal_listing(res.stdout, path)

    @staticmethod
    def _chunks(items: list, build) -> list[list]:
        """Parte la lista para que cada guion codificado quepa en el límite de la línea de comandos."""
        chunks: list[list] = []
        current: list = []
        for item in items:
            if current and len(ps_command(build([*current, item]))) > MAX_COMMAND_CHARS:
                chunks.append(current)
                current = []
            current.append(item)
        if current:
            chunks.append(current)
        return chunks

    def file_hashes(self, paths: list[str]) -> dict[str, FileHash]:
        result: dict[str, FileHash] = {}
        for chunk in self._chunks(paths, windows_hash_script):
            res = self.runner.run(ps_command(windows_hash_script(chunk)), timeout=180.0)
            result.update(parse_windows_hashes(res.stdout, chunk))
        return result

    def make_dirs(self, paths: list[str]) -> FileOpResponse:
        out = FileOpResponse(ok=True, command="[IO.Directory]::CreateDirectory")
        for chunk in self._chunks(paths, windows_mkdir_script):
            res = self.runner.run(ps_command(windows_mkdir_script(chunk)), timeout=30.0)
            out = parse_windows_file_op("[IO.Directory]::CreateDirectory", res.stdout, res.exit_code)
            if not out.ok:
                return out
        return out

    def copy_files(self, pairs: list[tuple[str, str]], overwrite: bool = False) -> FileOpResponse:
        out = FileOpResponse(ok=True, command="[IO.File]::Copy")

        def build(chunk: list) -> str:
            return windows_copy_script(chunk, overwrite)

        for chunk in self._chunks(pairs, build):
            res = self.runner.run(ps_command(build(chunk)), timeout=300.0)
            out = parse_windows_file_op("[IO.File]::Copy", res.stdout, res.exit_code)
            if not out.ok:
                return out
        return out

    def delete_paths(self, items: list[tuple[str, str]]) -> dict[str, DeleteResult]:
        result: dict[str, DeleteResult] = {}
        for chunk in self._chunks(items, windows_delete_script):
            res = self.runner.run(ps_command(windows_delete_script(chunk)), timeout=60.0)
            result.update(parse_windows_deletes(res.stdout, chunk))
        return result

    def move_file(self, source: str, target: str, overwrite: bool = False) -> FileOpResponse:
        res = self.runner.run(ps_command(windows_move_script(source, target, overwrite)), timeout=30.0)
        return parse_windows_file_op("[IO.File]::Move", res.stdout, res.exit_code)

    def privilege_level(self) -> str:
        ps_script = (
            "([Security.Principal.WindowsPrincipal]"
            "[Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole("
            "[Security.Principal.WindowsBuiltInRole]::Administrator)"
        )
        res = self.runner.run(ps_command(ps_script), timeout=6.0)
        return "administrador" if "true" in res.stdout.lower() else "usuario estándar"

    def prepare_student_folder(
        self,
        base_dir: str,
        student_id: str,
        id_txt_content: str,
        subfolders: list[str],
    ) -> FolderPrepResult:
        """Crea la estructura física en Windows asegurando codificación UTF-8 sin BOM."""
        clean_base = base_dir.rstrip("\\/")
        student_path = f"{clean_base}\\{student_id}"

        b64_id_txt = base64.b64encode(id_txt_content.encode("utf-8")).decode("ascii")
        csv_header = "id_sesion,id_operacion,estudiante,equipo,fecha_hora,zona_horaria,accion,origen,destino,resultado,error,evidencia\r\n"
        b64_csv = base64.b64encode(csv_header.encode("utf-8")).decode("ascii")
        subfolders_json = json.dumps(subfolders)

        ps_script = f"""
$base = '{student_path}'
$sfs = ConvertFrom-Json '{subfolders_json}'
$pre = @{{}}
foreach ($sf in $sfs) {{ $pre[$sf] = Test-Path (Join-Path $base $sf) }}
$pre['id'] = Test-Path (Join-Path $base 'identificacion.txt')
$pre['csv'] = Test-Path (Join-Path $base 'actividad.csv')

# 1. Crear carpetas
try {{
    New-Item -ItemType Directory -Path $base -Force | Out-Null
}} catch {{
    Write-Output "ERROR_PERM"; exit 1
}}

foreach ($sf in $sfs) {{
    $p = Join-Path $base $sf
    New-Item -ItemType Directory -Path $p -Force | Out-Null
}}

# 2. Escribir identificacion.txt (añadir si ya existía)
$idFile = Join-Path $base "identificacion.txt"
$bytesId = [System.Convert]::FromBase64String('{b64_id_txt}')
$textId = [System.Text.Encoding]::UTF8.GetString($bytesId)
if (Test-Path $idFile) {{
    [System.IO.File]::AppendAllText($idFile, "`r`n---`r`n" + $textId, (New-Object System.Text.UTF8Encoding($false)))
}} else {{
    [System.IO.File]::WriteAllText($idFile, $textId, (New-Object System.Text.UTF8Encoding($false)))
}}

# 3. Escribir actividad.csv (crear solo si no existe)
$csvFile = Join-Path $base "actividad.csv"
if (-not (Test-Path $csvFile)) {{
    $bytesCsv = [System.Convert]::FromBase64String('{b64_csv}')
    $textCsv = [System.Text.Encoding]::UTF8.GetString($bytesCsv)
    [System.IO.File]::WriteAllText($csvFile, $textCsv, (New-Object System.Text.UTF8Encoding($false)))
}}

# 4. Verificación física de existencia
$results = @()
foreach ($sf in $sfs) {{
    $p = Join-Path $base $sf
    $results += [pscustomobject]@{{ path=$p; type='dir'; verified=(Test-Path $p); existed=[bool]$pre[$sf] }}
}}
$results += [pscustomobject]@{{ path=$idFile; type='file'; verified=(Test-Path $idFile); existed=[bool]$pre['id'] }}
$results += [pscustomobject]@{{ path=$csvFile; type='file'; verified=(Test-Path $csvFile); existed=[bool]$pre['csv'] }}

$results | ConvertTo-Json -Compress
"""
        cmd = ps_command(ps_script)
        res = self.runner.run(cmd, timeout=20.0)

        if "ERROR_PERM" in res.stdout or res.exit_code != 0:
            return FolderPrepResult(
                target="Windows",
                base_path=base_dir,
                student_folder=student_path,
                all_verified=False,
                error=f"Permisos insuficientes en {clean_base}: solicite permisos para la cuenta.",
            )

        items: list[dict[str, Any]] = []
        all_ok = True
        try:
            start_idx = res.stdout.find("[")
            end_idx = res.stdout.rfind("]")
            if start_idx != -1 and end_idx != -1:
                parsed = json.loads(res.stdout[start_idx : end_idx + 1])
                for entry in parsed:
                    v = bool(entry.get("verified", False))
                    items.append({
                        "path": entry.get("path"),
                        "type": entry.get("type"),
                        "verified": v,
                        "existed": bool(entry.get("existed", False)),
                    })
                    if not v:
                        all_ok = False
        except Exception:
            all_ok = False

        return FolderPrepResult(
            target="Windows",
            base_path=base_dir,
            student_folder=student_path,
            items=items,
            all_verified=all_ok,
        )
