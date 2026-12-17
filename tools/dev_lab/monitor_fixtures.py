"""Datos simulados y variables en el tiempo para las acciones 9 a 13 (solo entorno de pruebas).

A diferencia de los textos fijos de fixtures.py, aquí la CPU, la memoria y los procesos CAMBIAN
mientras pasa el tiempo, para poder comprobar que KOMODO muestra variación real. Se puede forzar
la carga de CPU con la variable de entorno DEVLAB_CPU_LOAD (0 a 100).
"""

from __future__ import annotations

import json
import math
import os
import threading
import time
import zlib

CLK_TCK = 100
PAGE_SIZE = 16384  # el kernel de la Raspberry Pi 5 usa páginas de 16 KiB
LINUX_CORES = 4
WINDOWS_CORES = 16
_BOOT = time.time() - 86_400 * 3 - 4_321  # «arrancó» hace ~3 días

PROBE_PROCESS = "komodo-prueba"  # proceso de práctica visible en el listado (acción 12)


def _phase(target_id: str) -> float:
    return (zlib.crc32(target_id.encode()) % 628) / 100.0


def load_fraction(target_id: str, core: int = 0, now: float | None = None) -> float:
    """Carga de CPU simulada (0..1). DEVLAB_CPU_LOAD la fija; si no, oscila suavemente."""
    forced = os.environ.get("DEVLAB_CPU_LOAD")
    if forced:
        try:
            return max(0.0, min(1.0, float(forced) / 100.0))
        except ValueError:
            pass
    t = now if now is not None else time.time()
    ph = _phase(target_id)
    value = 0.30 + 0.18 * math.sin(t / 7.0 + ph) + 0.06 * math.sin(t / 2.3 + ph * 2) + (core - 1.5) * 0.03
    return max(0.01, min(0.99, value))


# ----------------------------------------------------------------------------- Linux


class _CpuCounters:
    """Contadores acumulados de /proc/stat que avanzan con el reloj real."""

    def __init__(self, target_id: str) -> None:
        self.target_id = target_id
        self.lock = threading.Lock()
        self.last = time.time()
        self.busy = [4_000_000 + i * 1000 for i in range(LINUX_CORES)]
        self.idle = [30_000_000 + i * 5000 for i in range(LINUX_CORES)]

    def advance(self) -> None:
        now = time.time()
        dt = now - self.last
        self.last = now
        for core in range(LINUX_CORES):
            load = load_fraction(self.target_id, core, now)
            self.busy[core] += int(dt * CLK_TCK * load)
            self.idle[core] += int(dt * CLK_TCK * (1 - load))

    def lines(self) -> list[str]:
        def row(name: str, busy: int, idle: int) -> str:
            user, system = int(busy * 0.7), int(busy * 0.3)
            idle_t, iowait = int(idle * 0.97), int(idle * 0.03)
            return f"{name} {user} 120 {system} {idle_t} {iowait} 0 {busy // 200} 0 0 0"

        rows = [row("cpu ", sum(self.busy), sum(self.idle))]
        rows += [row(f"cpu{i}", self.busy[i], self.idle[i]) for i in range(LINUX_CORES)]
        return rows


_counters: dict[str, _CpuCounters] = {}
_counters_lock = threading.Lock()


def _counters_for(target_id: str) -> _CpuCounters:
    with _counters_lock:
        return _counters.setdefault(target_id, _CpuCounters(target_id))


def linux_cpu_output(target_id: str, window_s: int) -> str:
    """Responde a `linux_cpu_command`: una lectura por segundo, con espera real entre lecturas."""
    counters = _counters_for(target_id)
    out: list[str] = []
    for i in range(window_s + 1):
        if i:
            time.sleep(1)
        with counters.lock:
            counters.advance()
            out.append("##T")
            out.extend(counters.lines())
    avg = 0.2 + load_fraction(target_id) * 2
    out.append("##LOAD")
    out.append(f"{avg:.2f} {avg * 0.9:.2f} {avg * 0.8:.2f} 2/310 18452")
    return "\n".join(out) + "\n"


def linux_meminfo(target_id: str) -> str:
    """Contenido de /proc/meminfo con MemAvailable que varía lentamente."""
    t = time.time()
    total = 8_237_952
    wobble = int(120_000 * math.sin(t / 20.0 + _phase(target_id)))
    avail = 6_148_300 + wobble
    free = 4_823_104 + wobble // 2
    return (
        f"MemTotal:        {total} kB\nMemFree:         {free} kB\nMemAvailable:    {avail} kB\n"
        "Buffers:          182400 kB\nCached:          1342120 kB\nSwapCached:            0 kB\n"
        "Active:          1520000 kB\nInactive:         930000 kB\nShmem:             41000 kB\n"
        "SReclaimable:     140200 kB\nSwapTotal:        524272 kB\nSwapFree:         498000 kB\n"
    )


def linux_df(target_id: str) -> str:
    """Salida de `df -P -T -B1` con una o dos unidades según el equipo."""
    rows = [
        "Filesystem     Type          1-blocks        Used   Available Capacity Mounted on",
        "/dev/mmcblk0p2 ext4       63414620160 12748012544 47467966464      22% /",
        "/dev/mmcblk0p1 vfat         534765568    69279744   465485824      13% /boot/firmware",
    ]
    if target_id == "raspi02":
        rows.append("/dev/sda1       ext4      500107862016 91320451072 383295737856      20% /mnt/usb datos")
    return "\n".join(rows) + "\n"


# (pid, nombre, núcleos que consume, páginas residentes, hilos)
_LINUX_PROCS = [
    (1, "systemd", 0.002, 4100, 1),
    (2, "kthreadd", 0.0, 0, 1),
    (14, "ksoftirqd/0", 0.004, 0, 1),
    (41, "kworker/0:1H", 0.003, 0, 1),
    (312, "systemd-journal", 0.004, 5200, 1),
    (640, "NetworkManager", 0.008, 5600, 3),
    (702, "sshd", 0.001, 2100, 1),
    (815, "cron", 0.0, 900, 1),
    (910, "avahi-daemon", 0.001, 1300, 1),
    (1033, "python3", 0.12, 9800, 4),
    (1500, "sshd", 0.012, 2600, 1),
    (1544, "bash", 0.0, 1500, 1),
    (4242, PROBE_PROCESS, 1.0, 640, 1),  # consume un núcleo completo: se ve claramente en el listado
]
_PROC_T0 = time.time()


def _stat_line(pid: int, comm: str, rate: float, rss: int, threads: int, t: float) -> str:
    ticks = int(rate * CLK_TCK * (t - _PROC_T0)) + 1500 + pid
    utime, stime = int(ticks * 0.7), int(ticks * 0.3)
    fields = ["S", "1", str(pid), str(pid), "0", "-1", "4194560", "0", "0", "0", "0",
              str(utime), str(stime), "0", "0", "20", "0", str(threads), "0", "812",
              "104857600", str(rss), "18446744073709551615"]
    fields += ["0"] * (49 - len(fields))
    return f"{pid} ({comm}) " + " ".join(fields)


def linux_processes_output(target_id: str) -> str:
    """Responde a `LINUX_PROCESS_COMMAND`: dos lecturas separadas por 1 s reales."""
    out = [f"clk={CLK_TCK}", f"page={PAGE_SIZE}", f"cores={LINUX_CORES}"]
    for marker in ("##S1", "##S2"):
        if marker == "##S2":
            time.sleep(1)
        now = time.time()
        out.append(marker)
        out.append(f"{now - _BOOT:.2f}")  # `cut -d' ' -f1 /proc/uptime`
        out.extend(_stat_line(pid, name, rate, rss, th, now) for pid, name, rate, rss, th in _LINUX_PROCS)
    return "\n".join(out) + "\n"


def linux_network_output(target_id: str) -> str:
    """Responde a `LINUX_NETWORK_COMMAND` con varias interfaces y campos sin valor."""
    n = {"raspi01": 11, "raspi02": 12, "raspi03": 13}.get(target_id, 11)
    link = [
        "1: lo: <LOOPBACK,UP,LOWER_UP> mtu 65536 qdisc noqueue state UNKNOWN mode DEFAULT group default qlen 1000\\    link/loopback 00:00:00:00:00:00 brd 00:00:00:00:00:00",
        f"2: eth0: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc mq state UP mode DEFAULT group default qlen 1000\\    link/ether d8:3a:dd:00:00:{n:02x} brd ff:ff:ff:ff:ff:ff",
        f"3: wlan0: <NO-CARRIER,BROADCAST,MULTICAST,UP> mtu 1500 qdisc pfifo_fast state DOWN mode DORMANT group default qlen 1000\\    link/ether d8:3a:dd:00:01:{n:02x} brd ff:ff:ff:ff:ff:ff",
    ]
    addr = [
        "1: lo    inet 127.0.0.1/8 scope host lo\\       valid_lft forever preferred_lft forever",
        f"2: eth0    inet 192.168.0.{n}/24 brd 192.168.0.255 scope global dynamic noprefixroute eth0\\       valid_lft 85112sec preferred_lft 85112sec",
        f"2: eth0    inet6 fe80::da3a:ddff:fe00:{n:02x}/64 scope link noprefixroute \\       valid_lft forever preferred_lft forever",
    ]
    if target_id == "raspi02":
        link.append("4: docker0: <NO-CARRIER,BROADCAST,MULTICAST,UP> mtu 1500 qdisc noqueue state DOWN mode DEFAULT group default\\    link/ether 02:42:ac:11:00:00 brd ff:ff:ff:ff:ff:ff")
        addr.append("4: docker0    inet 172.17.0.1/16 brd 172.17.255.255 scope global docker0\\       valid_lft forever preferred_lft forever")
    return (
        "##LINK\n" + "\n".join(link) + "\n##ADDR\n" + "\n".join(addr)
        + "\n##ROUTE\ndefault via 192.168.0.1 dev eth0 proto dhcp src 192.168.0.%d metric 100\n" % n
        + "##DNS\n# Generated by NetworkManager\nnameserver 192.168.0.1\nnameserver 8.8.8.8\n"
    )


# ----------------------------------------------------------------------------- Windows


def windows_cpu_json(target_id: str, window_s: int) -> str:
    samples = []
    for i in range(window_s):
        time.sleep(1)
        samples.append(round(load_fraction(target_id, now=time.time()) * 100, 1))
    return json.dumps({"samples": samples, "cores": WINDOWS_CORES})


def windows_memory_json(target_id: str) -> str:
    wobble = int(200_000 * math.sin(time.time() / 25.0 + _phase(target_id)))
    return json.dumps({
        "total_kb": 16643136, "free_kb": 9824512 + wobble, "pf_total_mb": 2432, "pf_used_mb": 310,
    })


def windows_storage_json() -> str:
    return json.dumps([
        {"id": "C:", "label": "Windows", "fs": "NTFS", "type": 3, "size": 511000000000, "free": 328000000000},
        {"id": "D:", "label": "Datos", "fs": "NTFS", "type": 3, "size": 1000203087872, "free": 402000000000},
        {"id": "E:", "label": "USB", "fs": "FAT32", "type": 2, "size": 31914983424, "free": 12100000000},
    ])


# (pid, nombre, núcleos, memoria en bytes, hilos)
_WINDOWS_PROCS = [
    (4, "System", 0.01, 140_000, 190),
    (524, "smss.exe", 0.0, 1_100_000, 2),
    (896, "svchost.exe", 0.05, 24_000_000, 12),
    (1204, "explorer.exe", 0.08, 182_000_000, 74),
    (2100, "sshd.exe", 0.01, 9_200_000, 4),
    (3320, "powershell.exe", 0.15, 74_000_000, 14),
    (5560, "chrome.exe", 0.40, 310_000_000, 33),
    (7788, f"{PROBE_PROCESS}.exe", 1.0, 5_300_000, 1),
]


def windows_processes_json(target_id: str) -> str:
    time.sleep(1)
    procs = []
    for pid, name, rate, mem, threads in _WINDOWS_PROCS:
        procs.append({
            "pid": pid, "name": name, "cpu": round(rate / WINDOWS_CORES * 100, 1),
            "cpu_s": round(rate * (time.time() - _PROC_T0) + 12.5 + pid / 100, 1), "mem": mem, "threads": threads,
        })
    return json.dumps({"cores": WINDOWS_CORES, "window": 1.03, "procs": procs})


def windows_network_json() -> str:
    return json.dumps([
        {"name": "Ethernet", "desc": "Realtek PCIe 2.5GbE Family Controller", "mac": "D8:BB:C1:AA:BB:CC", "up": True,
         "ip": ["192.168.0.10", "fe80::a1b2:c3d4:e5f6:1234"], "mask": ["255.255.255.0", "64"],
         "gw": ["192.168.0.1"], "dns": ["192.168.0.1", "8.8.8.8"]},
        {"name": "vEthernet (WSL)", "desc": "Hyper-V Virtual Ethernet Adapter", "mac": "00:15:5D:12:34:56", "up": True,
         "ip": ["172.28.16.1"], "mask": ["255.255.240.0"], "gw": None, "dns": None},
    ])
