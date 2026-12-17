"""Servidor SSH de pruebas multi-destino en 127.0.0.1 para KOMODO (dev_lab).

Levanta 4 destinos en 127.0.0.1:
  - 2201: bossgame (Perfil Windows)
  - 2202: raspi01 (Perfil Linux ARM64)
  - 2203: raspi02 (Perfil Linux ARM64)
  - 2204: raspi03 (Perfil Linux ARM64)

Permite ejercitar todos los flujos reales de SSH sin necesidad de hardware de laboratorio.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import re
import secrets
import socket
import threading
import time
from pathlib import Path

import paramiko

from tools.dev_lab import file_fixtures as files
from tools.dev_lab import folder_fixtures as folders
from tools.dev_lab import monitor_fixtures as mon
from tools.dev_lab import service_fixtures as svc
from tools.dev_lab.fixtures import (
    LINUX_BOARD_MODEL,
    LINUX_LSCPU,
    LINUX_MEMINFO,
    LINUX_OS_RELEASE,
    WINDOWS_RESOURCES_JSON,
    WINDOWS_SYSTEM_INFO_JSON,
)

BASE_DIR = Path(__file__).resolve().parent
KEYS_DIR = BASE_DIR / ".keys"
SANDBOX_DIR = BASE_DIR / ".sandbox"

# Usuario por defecto y contraseña de pruebas
DEFAULT_USER = "adminlab"
# Contraseña aleatoria por ejecución (se imprime al iniciar); se puede fijar con DEVLAB_PASSWORD
DEV_PASSWORD = os.environ.get("DEVLAB_PASSWORD") or secrets.token_urlsafe(9)


def get_or_create_host_key(port: int) -> paramiko.RSAKey:
    """Genera o carga una clave RSA persistente por puerto con fallback en memoria."""
    try:
        KEYS_DIR.mkdir(parents=True, exist_ok=True)
        key_path = KEYS_DIR / f"host_key_{port}.pem"
        if key_path.exists():
            try:
                return paramiko.RSAKey.from_private_key_file(str(key_path))
            except Exception:
                pass
        key = paramiko.RSAKey.generate(2048)
        try:
            key.write_private_key_file(str(key_path))
        except Exception:
            pass
        return key
    except Exception:
        return paramiko.RSAKey.generate(2048)


class DevLabServer(paramiko.ServerInterface):
    """Implementación de ServerInterface para los destinos del laboratorio simulado."""

    def __init__(self, target_id: str, profile: str, port: int) -> None:
        self.target_id = target_id
        self.profile = profile  # "windows" o "linux"
        self.port = port
        self.event = threading.Event()
        try:
            self.sandbox = SANDBOX_DIR / target_id
            self.sandbox.mkdir(parents=True, exist_ok=True)
        except Exception:
            import tempfile
            self.sandbox = Path(tempfile.gettempdir()) / "komodo_sandbox" / target_id
            self.sandbox.mkdir(parents=True, exist_ok=True)

    def check_channel_request(self, kind: str, chanid: int) -> int:
        if kind == "session":
            return paramiko.OPEN_SUCCEEDED
        return paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED

    def check_auth_password(self, username: str, password: str) -> int:
        # Inyección de fallos: rechazar contraseña
        if os.environ.get("DEVLAB_FAULT_AUTH_FAIL") == "1":
            return paramiko.AUTH_FAILED

        if username == DEFAULT_USER and password == DEV_PASSWORD:
            return paramiko.AUTH_SUCCESSFUL
        return paramiko.AUTH_FAILED

    def check_channel_exec_request(self, channel: paramiko.Channel, command: bytes) -> bool:
        cmd_str = command.decode("utf-8-sig", errors="replace").strip()
        threading.Thread(
            target=self._handle_command,
            args=(channel, cmd_str),
            daemon=True,
        ).start()
        return True

    def _handle_command(self, channel: paramiko.Channel, cmd: str) -> None:
        """Procesa e interpreta el comando según el perfil del equipo."""
        time.sleep(0.05)  # Asegurar que el ACK de exec_request se envíe primero
        stdout_resp = ""
        stderr_resp = ""
        exit_code = 0

        try:
            # 1. Comandos de perfil Linux
            if self.profile == "linux":
                stdout_resp, stderr_resp, exit_code = self._handle_linux_cmd(cmd)
            # 2. Comandos de perfil Windows
            else:
                stdout_resp, stderr_resp, exit_code = self._handle_windows_cmd(cmd)

            channel.send(stdout_resp.encode("utf-8"))
            if stderr_resp:
                channel.send_stderr(stderr_resp.encode("utf-8"))
            channel.send_exit_status(exit_code)
        except Exception as e:
            channel.send_stderr(f"Internal error: {e}".encode("utf-8"))
            channel.send_exit_status(1)
        finally:
            channel.close()

    def _handle_linux_cmd(self, cmd: str) -> tuple[str, str, int]:
        # Acciones 9 a 13 (monitoreo y red). Se reconocen por marcadores propios de cada comando.
        out = self._handle_linux_monitor_cmd(cmd)
        if out is not None:
            return out

        # Detección de SO
        if "uname -s" in cmd:
            return "Linux\n", "", 0

        # Detección de Hostname
        if cmd == "hostname 2>/dev/null" or "echo '##HOSTNAME'" in cmd and "##OSREL" not in cmd:
            if os.environ.get("DEVLAB_FAULT_WRONG_HOST") == "1":
                return "servidor_desconocido\n", "", 0
            return f"{self.target_id}\n", "", 0

        # Información del equipo (Acción 8)
        if "##HOSTNAME" in cmd and "##OSREL" in cmd:
            hostname_out = "servidor_desconocido" if os.environ.get("DEVLAB_FAULT_WRONG_HOST") == "1" else self.target_id
            resp = (
                f"##HOSTNAME\n{hostname_out}\n"
                f"##OSREL\n{LINUX_OS_RELEASE}\n"
                f"##KERNEL\n6.6.20+rpt-rpi-2712\n"
                f"##ARCH\naarch64\n"
                f"##LSCPU\n{LINUX_LSCPU}\n"
                f"##CPUINFO\nmodel name : Cortex-A76\n"
                f"##BOARD\n{LINUX_BOARD_MODEL}\n"
                f"##MEM\n{LINUX_MEMINFO}\n"
            )
            return resp, "", 0

        # Recursos (Acción 2)
        if "/proc/stat" in cmd and "##MEM" in cmd:
            resp = (
                "cpu  12000 500 4000 80000 200 0 50 0 0 0\n"
                "cpu  12150 510 4050 80200 205 0 52 0 0 0\n"
                f"##MEM\n{LINUX_MEMINFO}\n"
                "##DF\n/dev/mmcblk0p2 61928340 12450200 46328140  22% /\n"
            )
            return resp, "", 0

        # Privilegios
        if "id -u" in cmd and "id -nG" in cmd:
            return "0\nroot sudo adminlab\n", "", 0

        # Preparación de carpeta física (Acción 7)
        if "mkdir -p" in cmd and "identificacion.txt" in cmd:
            if os.environ.get("DEVLAB_FAULT_PERM_DENIED") == "1":
                return "ERROR_PERM\n", "", 1
            return self._exec_linux_folder_prep(cmd)

        return "", "", 0

    def _handle_linux_monitor_cmd(self, cmd: str) -> tuple[str, str, int] | None:
        """Responde a CPU, RAM, almacenamiento, procesos y red en Linux; None si no es de esas acciones."""
        if "##T" in cmd and "/proc/loadavg" in cmd:
            window = re.search(r"-le (\d+)", cmd)
            return mon.linux_cpu_output(self.target_id, int(window.group(1)) if window else 1), "", 0
        if cmd.startswith("echo '##MEM'; cat /proc/meminfo"):
            return "##MEM\n" + mon.linux_meminfo(self.target_id), "", 0
        if "df -P -T -B1" in cmd:
            return mon.linux_df(self.target_id), "", 0
        if "##S1" in cmd and "##S2" in cmd:
            return mon.linux_processes_output(self.target_id), "", 0
        # Acciones 16 a 20: servicios y explorador de carpeta
        if "systemctl show" in cmd and "##SVC" in cmd:
            return svc.linux_status(self.target_id, cmd), "", 0
        if "systemctl " in cmd and re.search(r"systemctl (start|stop|restart) --", cmd):
            return svc.linux_control(self.target_id, cmd)
        if "rp()" in cmd and "##LIST" in cmd:
            return folders.linux_listing(self.sandbox, cmd), "", 0
        if "##LINK" in cmd and "##ADDR" in cmd:
            return mon.linux_network_output(self.target_id), "", 0
        # Acciones 21 a 25: sumas, carpetas, copia y renombrado
        return files.linux_files(self.sandbox, cmd)

    def _handle_windows_monitor_cmd(self, script: str) -> tuple[str, str, int] | None:
        """Responde a CPU, RAM, almacenamiento, procesos y red en Windows; None si no corresponde."""
        if "LoadPercentage" in script and "samples=" in script:
            window = re.search(r"1\.\.(\d+)\|", script)
            return mon.windows_cpu_json(self.target_id, int(window.group(1)) if window else 1) + "\n", "", 0
        if "Win32_PageFileUsage" in script:
            return mon.windows_memory_json(self.target_id) + "\n", "", 0
        if "DriveType=2 OR DriveType=3" in script:
            return mon.windows_storage_json() + "\n", "", 0
        if "KernelModeTime" in script:
            return mon.windows_processes_json(self.target_id) + "\n", "", 0
        if "Win32_NetworkAdapterConfiguration" in script:
            return mon.windows_network_json() + "\n", "", 0
        if "Win32_Service" in script:
            return svc.windows_status(self.target_id, script), "", 0
        if re.search(r"(Start|Stop|Restart)-Service -Name", script):
            return svc.windows_control(self.target_id, script)
        if "$res=@{err=$null" in script:
            return folders.windows_listing(self.sandbox, script), "", 0
        return files.windows_files(self.sandbox, script)

    def _exec_linux_folder_prep(self, cmd: str) -> tuple[str, str, int]:
        """Crea físicamente la estructura en el sandbox del dev_lab."""
        # Extraer ID del estudiante y subcarpetas
        # Ruta remota: /srv/laboratorio/<student_id>/...
        # Remapear a: sandbox/<student_id>/
        lines = []
        student_id_match = re.search(r"/srv/laboratorio/([A-Za-z0-9_-]+)", cmd)
        student_id = student_id_match.group(1) if student_id_match else "Estudiante"
        dest_root = self.sandbox / student_id

        # Subcarpetas
        subfolders = ["Archivos", "Respaldos", "Evidencias", "Informes", "Temporales"]
        for sf in subfolders:
            if (dest_root / sf).exists():
                lines.append(f"PRE:/srv/laboratorio/{student_id}/{sf}")
        for fname in ("identificacion.txt", "actividad.csv"):
            if (dest_root / fname).exists():
                lines.append(f"PRE:/srv/laboratorio/{student_id}/{fname}")
        for sf in subfolders:
            p = dest_root / sf
            p.mkdir(parents=True, exist_ok=True)
            lines.append(f"DIR_OK:/srv/laboratorio/{student_id}/{sf}")

        # identificacion.txt
        id_match = re.search(r"printf '%s' '([^']+)' \| base64 -d >>", cmd)
        id_file = dest_root / "identificacion.txt"
        if id_match:
            content = base64.b64decode(id_match.group(1)).decode("utf-8")
            if id_file.exists():
                with open(id_file, "a", encoding="utf-8") as f:
                    f.write("\n---\n" + content)
            else:
                with open(id_file, "w", encoding="utf-8") as f:
                    f.write(content)
        lines.append(f"FILE_OK:/srv/laboratorio/{student_id}/identificacion.txt")

        # actividad.csv
        csv_file = dest_root / "actividad.csv"
        csv_match = re.search(r"printf '%s' '([^']+)' \| base64 -d >", cmd)
        if csv_match and not csv_file.exists():
            csv_content = base64.b64decode(csv_match.group(1)).decode("utf-8")
            with open(csv_file, "w", encoding="utf-8") as f:
                f.write(csv_content)
        lines.append(f"FILE_OK:/srv/laboratorio/{student_id}/actividad.csv")

        return "\n".join(lines) + "\n", "", 0

    def _handle_windows_cmd(self, cmd: str) -> tuple[str, str, int]:
        # Detección de Windows vía cmd /c ver
        if "cmd.exe /c ver" in cmd or "cmd /c ver" in cmd:
            return "\nMicrosoft Windows [Versión 10.0.22631.3296]\n", "", 0

        # Si viene codificado en Base64 (-EncodedCommand)
        decoded_script = ""
        if "-EncodedCommand" in cmd:
            parts = cmd.split("-EncodedCommand")
            if len(parts) >= 2:
                b64_payload = parts[1].strip()
                try:
                    decoded_script = base64.b64decode(b64_payload).decode("utf-16-le", errors="replace")
                except Exception:
                    pass

        # Acciones 9 a 13 (monitoreo y red)
        out = self._handle_windows_monitor_cmd(decoded_script)
        if out is not None:
            return out

        # Detección de Hostname
        if "$env:COMPUTERNAME" in decoded_script and "Win32_OperatingSystem" not in decoded_script:
            if os.environ.get("DEVLAB_FAULT_WRONG_HOST") == "1":
                return "servidor_desconocido\n", "", 0
            return f"{self.target_id}\n", "", 0

        # Información del equipo (Acción 8)
        if "Win32_OperatingSystem" in decoded_script and "Win32_ComputerSystem" in decoded_script:
            return WINDOWS_SYSTEM_INFO_JSON + "\n", "", 0

        # Recursos (Acción 2)
        if "Win32_LogicalDisk" in decoded_script and "Measure-Object" in decoded_script:
            return WINDOWS_RESOURCES_JSON + "\n", "", 0

        # Privilegios
        if "IsInRole" in decoded_script:
            return "True\n", "", 0

        # Preparación de carpeta física en Windows (Acción 7)
        if "New-Item" in decoded_script and "identificacion.txt" in decoded_script:
            if os.environ.get("DEVLAB_FAULT_PERM_DENIED") == "1":
                return "ERROR_PERM\n", "", 1
            return self._exec_windows_folder_prep(decoded_script)

        return "", "", 0

    def _exec_windows_folder_prep(self, script: str) -> tuple[str, str, int]:
        """Crea físicamente la estructura en el sandbox emulando Windows."""
        m = re.search(r"C:\\Laboratorio\\([A-Za-z0-9_-]+)", script)
        student_id = m.group(1) if m else "Estudiante"
        dest_root = self.sandbox / student_id

        subfolders = ["Archivos", "Respaldos", "Evidencias", "Informes", "Temporales"]
        results = []
        existed_id = (dest_root / "identificacion.txt").exists()
        existed_csv = (dest_root / "actividad.csv").exists()
        for sf in subfolders:
            p = dest_root / sf
            existed = p.exists()
            p.mkdir(parents=True, exist_ok=True)
            results.append({
                "path": f"C:\\Laboratorio\\{student_id}\\{sf}",
                "type": "dir",
                "verified": True,
                "existed": existed,
            })

        # identificacion.txt
        id_match = re.search(r"FromBase64String\('([^']+)'\)", script)
        id_file = dest_root / "identificacion.txt"
        if id_match:
            content = base64.b64decode(id_match.group(1)).decode("utf-8")
            if id_file.exists():
                with open(id_file, "a", encoding="utf-8") as f:
                    f.write("\r\n---\r\n" + content)
            else:
                with open(id_file, "w", encoding="utf-8") as f:
                    f.write(content)
        results.append({
            "path": f"C:\\Laboratorio\\{student_id}\\identificacion.txt",
            "type": "file",
            "verified": True,
            "existed": existed_id,
        })

        # actividad.csv
        csv_file = dest_root / "actividad.csv"
        csv_matches = re.findall(r"FromBase64String\('([^']+)'\)", script)
        if len(csv_matches) >= 2 and not csv_file.exists():
            csv_content = base64.b64decode(csv_matches[1]).decode("utf-8")
            with open(csv_file, "w", encoding="utf-8") as f:
                f.write(csv_content)
        results.append({
            "path": f"C:\\Laboratorio\\{student_id}\\actividad.csv",
            "type": "file",
            "verified": True,
            "existed": existed_csv,
        })

        return json.dumps(results) + "\n", "", 0


class DevLabManager:
    """Administra los hilos de sockets de los 4 servidores del laboratorio local."""

    TARGETS = [
        {"id": "bossgame", "profile": "windows", "port": 2201},
        {"id": "raspi01", "profile": "linux", "port": 2202},
        {"id": "raspi02", "profile": "linux", "port": 2203},
        {"id": "raspi03", "profile": "linux", "port": 2204},
    ]

    def __init__(self) -> None:
        self.running = False
        self.sockets: list[socket.socket] = []
        self.threads: list[threading.Thread] = []
        self.transports: list[paramiko.Transport] = []

    def start(self) -> None:
        """Inicia los 4 servidores SSH en puertos libres de 127.0.0.1."""
        self.running = True
        # Los sondeos TCP del propio KOMODO cortan el saludo SSH: no es un error, se silencia
        logging.getLogger("paramiko.transport").setLevel(logging.CRITICAL)
        print("\n" + "=" * 65)
        print(" [ENTORNO DE PRUEBAS LOCAL KOMODO — SERVIDORES SSH SIMULADOS]")
        print(f" Contraseña temporal para pruebas: {DEV_PASSWORD}")
        print("=" * 65)

        for target in self.TARGETS:
            t = threading.Thread(
                target=self._run_server,
                args=(target["id"], target["profile"], target["port"]),
                daemon=True,
            )
            t.start()
            self.threads.append(t)
            print(f" -> Servidor {target['id']:<10} ({target['profile']:<7}) escuchando en 127.0.0.1:{target['port']}")

        print("=" * 65 + "\n")
        svc.start_all()  # servicios de práctica con puerto TCP real (2311-2314)

    def _run_server(self, target_id: str, profile: str, port: int) -> None:
        host_key = get_or_create_host_key(port)
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", port))
        sock.listen(10)
        sock.settimeout(1.0)
        self.sockets.append(sock)

        try:
            while self.running:
                try:
                    client_sock, _addr = sock.accept()
                except socket.timeout:
                    continue
                except OSError:
                    break

                threading.Thread(
                    target=self._handle_client,
                    args=(client_sock, host_key, target_id, profile, port),
                    daemon=True,
                ).start()
        finally:
            # El hilo cierra su propio socket para liberar el puerto de inmediato
            try:
                sock.close()
            except OSError:
                pass

    def _handle_client(
        self,
        sock: socket.socket,
        host_key: paramiko.RSAKey,
        target_id: str,
        profile: str,
        port: int,
    ) -> None:
        transport = paramiko.Transport(sock)
        self.transports.append(transport)
        transport.add_server_key(host_key)
        server = DevLabServer(target_id, profile, port)
        if os.environ.get("DEVLAB_FAULT_SFTP_OFF") != "1":
            transport.set_subsystem_handler("sftp", paramiko.SFTPServer, files.DevLabSFTP)
        ev = threading.Event()
        try:
            transport.start_server(event=ev, server=server)
            ev.wait(10.0)
            if not transport.is_active():
                return
            # Se conservan las referencias a los canales aceptados: Paramiko los guarda
            # con referencias débiles y, si se descartan, se cierran antes de recibir el exec.
            channels: list[paramiko.Channel] = []
            while transport.is_active():
                chan = transport.accept(1.0)
                if chan is not None:
                    channels.append(chan)
                channels = [c for c in channels if not c.closed]
        except Exception:
            pass
        finally:
            try:
                transport.close()
            except Exception:
                pass
            try:
                sock.close()
            except Exception:
                pass

    def stop(self) -> None:
        """Detiene de forma limpia todos los servidores."""
        self.running = False
        svc.stop_all()
        for t in self.threads:
            t.join(timeout=3.0)
        self.threads.clear()
        self.sockets.clear()
        # Cierra también las sesiones abiertas (como si el equipo se hubiera caído)
        for tr in self.transports:
            try:
                tr.close()
            except Exception:
                pass
        self.transports.clear()


def main() -> None:
    manager = DevLabManager()
    manager.start()
    try:
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        print("\nDeteniendo entorno de pruebas...")
        manager.stop()


if __name__ == "__main__":
    main()
