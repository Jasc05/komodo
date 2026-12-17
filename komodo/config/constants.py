"""Constantes de configuración y valores por defecto del laboratorio."""

from __future__ import annotations

# Metadatos del proyecto y autor
APP_NAME = "KOMODO"
APP_VERSION = "1.1.0"
APP_AUTHOR = "Javier Sánchez"
APP_GROUP = "2GS231"
APP_DESCRIPTION = (
    "Aplicación de monitoreo y administración de una LAN con Windows y Linux"
)

# Cuentas estudiantiles del laboratorio (solo el NOMBRE de usuario; la contraseña se pide al conectar y
# nunca se guarda en el código, en el inventario ni en los registros).
DEFAULT_USER_WINDOWS = "BOSGAME-SRV\\Semestral"
DEFAULT_USER_LINUX = "semestral"
DEFAULT_ADMIN_USER = DEFAULT_USER_LINUX   # nombre histórico: usuario sugerido por defecto al registrar un equipo

# Red del laboratorio (manual del semestral): LAN cerrada 192.168.10.0/24 sin puerta de enlace ni DNS
LAB_NETWORK = "192.168.10.0/24"
STUDENT_ASSIGNED_IP = "192.168.10.149"    # dirección individual de este estudiante (tabla de direccionamiento)

# Puerto TCP del servicio autorizado de prácticas (SemestralTCP / semestral-tcp.service)
PRACTICE_SERVICE_PORT = 18080
# Recurso SMB de la BOSGAME donde se crea la carpeta del estudiante (C:\Laboratorio) y recurso de solo lectura
SMB_SHARE_LAB = "Laboratorio"
SMB_SHARE_EVAL = "EvaluacionSemestral"

# Equipos del laboratorio (manual del semestral): el docente puede cambiar IP y puertos en «Equipos y conexiones»
DEFAULT_DEVICES = [
    {
        "id": "bosgame",
        "name": "BOSGAME-SRV",
        "ip": "192.168.10.223",
        "port": 5985,
        "protocol": "psrp",
        "smb_port": 445,
        "service_port": PRACTICE_SERVICE_PORT,
        "os_kind": "windows",
        "suggested_user": DEFAULT_USER_WINDOWS,
        "description": "Windows 11 Pro · Ryzen 3 5300U · 16 GB · PSRP/WinRM 5985, SMB 445",
        "is_seed": True,
    },
    {
        "id": "raspi01",
        "name": "raspi01",
        "ip": "192.168.10.224",
        "port": 22,
        "protocol": "ssh",
        "service_port": PRACTICE_SERVICE_PORT,
        "os_kind": "linux",
        "suggested_user": DEFAULT_USER_LINUX,
        "description": "Raspberry Pi 5 · Debian 13 ARM64 · 8 GB · SSH 22",
        "is_seed": True,
    },
    {
        "id": "raspi02",
        "name": "raspi02",
        "ip": "192.168.10.225",
        "port": 22,
        "protocol": "ssh",
        "service_port": PRACTICE_SERVICE_PORT,
        "os_kind": "linux",
        "suggested_user": DEFAULT_USER_LINUX,
        "description": "Raspberry Pi 5 · Debian 13 ARM64 · 8 GB · SSH 22",
        "is_seed": True,
    },
    {
        "id": "raspi03",
        "name": "raspi03",
        "ip": "192.168.10.226",
        "port": 22,
        "protocol": "ssh",
        "service_port": PRACTICE_SERVICE_PORT,
        "os_kind": "linux",
        "suggested_user": DEFAULT_USER_LINUX,
        "description": "Raspberry Pi 5 · Debian 13 ARM64 · 4 GB · SSH 22",
        "is_seed": True,
    },
]
INVENTORY_SCHEMA_VERSION = 2

# Rutas estándar según especificación
REMOTE_BASE_WINDOWS = r"C:\Laboratorio"
REMOTE_BASE_LINUX = "/srv/laboratorio"
DEFAULT_LOCAL_BASE = "Documentos/KOMODO"

# Estructura requerida de carpetas para la acción 7
STUDENT_SUBFOLDERS = [
    "Archivos",
    "Respaldos",
    "Evidencias",
    "Informes",
    "Temporales",
]

# Tiempos de espera y sondeo por defecto
DEFAULT_CONNECT_TIMEOUT_S = 6
DEFAULT_COMMAND_TIMEOUT_S = 20
DEFAULT_NET_PROBE_INTERVAL_S = 15
DEFAULT_RESOURCE_INTERVAL_S = 15
DEFAULT_CPU_WINDOW_S = 2          # ventana de medición de CPU (acción 9)
DEFAULT_PORT_CHECK_TIMEOUT_S = 3  # espera máxima al comprobar un puerto (acción 15)

# Dimensiones de la ventana
WINDOW_MIN_WIDTH = 1100
WINDOW_MIN_HEIGHT = 700
WINDOW_DEFAULT_WIDTH = 1280
WINDOW_DEFAULT_HEIGHT = 800

# --- Servicios (acciones 16 a 19) ---
# Los 10 servicios «más usados» que se consultan en cada sistema (nombre real del sistema operativo).
SERVICE_CATALOG_LINUX = [
    "ssh", "cron", "NetworkManager", "dbus", "systemd-journald",
    "systemd-timesyncd", "systemd-logind", "avahi-daemon", "rsyslog", "wpa_supplicant",
]
SERVICE_CATALOG_WINDOWS = [
    "WinRM", "LanmanServer", "EventLog", "Dnscache", "W32Time",
    "Winmgmt", "Spooler", "BITS", "wuauserv", "mpssvc",
]
# Servicio autorizado de prácticas (manual del semestral): SemestralTCP en Windows y semestral-tcp.service en Debian.
DEFAULT_PRACTICE_SERVICES_LINUX = "semestral-tcp"  # unidad semestral-tcp.service
DEFAULT_PRACTICE_SERVICES_WINDOWS = "SemestralTCP"
SERVICE_WAIT_S = 10          # espera máxima a que el servicio llegue al estado esperado
SERVICE_POLL_S = 1.0         # intervalo entre consultas de estado durante la espera

# Acción 31: único equipo donde se admite leer una carpeta fuera del espacio del estudiante (la BOSGAME)
REVEAL_DEVICE_ID = "bosgame"
REVEAL_DEVICE_NAMES = ("bosgame", "bosgame-srv", "bossgame")
REVEAL_MAX_ENTRIES = 500

