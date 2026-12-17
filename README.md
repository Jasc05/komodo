# komodo
Herramienta de diagnóstico.

# KOMODO — Diagnóstico y Administración LAN

Aplicación de escritorio multiplataforma (Windows/Linux) para monitorear y administrar el laboratorio
(BOSGAME-SRV con Windows 11 + 3 Raspberry Pi con Debian) en la LAN cerrada 192.168.10.0/24: Linux por SSH/SFTP
(TCP 22) y Windows por PSR
P sobre WinRM (TCP 5985, NTLM) con SMB (TCP 445) para archivos. Proyecto semestral de
Sistemas Operativos.
Autor: Javier Sánchez · Grupo 2GS231.

**Versión 1.1.0 — acciones 1 a 31** (adaptada al manual semestral vigente; la acción 32 se eliminó).
Probada en el entorno local; **PSRP/WinRM y SMB contra BOSGAME-SRV real aún no se han probado**: ver
`docs/cumplimiento_manual.md` y `docs/checklist_dia_martes.md`.

## Requisitos
Python 3.13/3.14 y, dentro del `venv`: `pip install -r requirements.txt` (PySide6, PySide6-Fluent-Widgets,
paramiko, pypsrp, smbprotocol, pyinstaller). Para desarrollo: `pip install -r requirements-dev.txt` (pytest, ruff, impacket para la prueba de SMB real).

## Ejecutar
| Qué | Windows | Linux |
|---|---|---|
| App normal (laboratorio real), **sin terminal** | `KOMODO.vbs` (doble clic) o `run_komodo.bat` | `./run_komodo.sh` |
| App + laboratorio simulado local (pruebas en casa) | `run_devlab.bat` | `./run_devlab.sh` |
| Autoprueba de integridad | `python -m komodo --selftest` | igual |
| Pruebas automáticas | `python -m pytest` | igual |
| Generar ejecutable | `build_windows.bat` | `./build_linux.sh` |

En Windows la app se abre **centrada** y sin dejar una ventana de CMD: `KOMODO.vbs` usa `venv\Scripts\pythonw.exe`
(sin parpadeo); `run_komodo.bat` hace lo mismo y se cierra al instante. Si algo falla al arrancar, se muestra un
cuadro de aviso y el detalle queda en el registro (`logs/komodo.log`).

## Acciones implementadas
1. **Equipos** — Panel principal: inventario, red (sonda TCP) y sesión, por separado.
2. **Resumen de recursos** — CPU, RAM y disco de equipos conectados, con hora y aviso de dato antiguo.
3. **Registrar/actualizar equipo** — «Equipos y conexiones» → Registrar equipo / lápiz. Se guarda en `inventory.json`.
4. **Conectar** — Linux: SSH (huella la primera vez). Windows: PSRP/WinRM 5985 con NTLM y cifrado obligatorio. La
   contraseña se pide siempre y no se guarda; muestra equipo, IP, usuario y estado.
5. **Cerrar conexión** — idempotente; cancela tareas pendientes.
6. **Identificar al estudiante** — nombre, grupo e ID validado (p. ej. `JSanchez`).
7. **Preparar carpeta** — `Archivos, Respaldos, Evidencias, Informes, Temporales, identificacion.txt, actividad.csv`
   en cada equipo y en esta computadora (`<base>/<ID>/Recuperados`).
8. **Información del equipo** — Monitoreo: nombre, SO, versión, arquitectura, procesador, memoria.
9. **CPU** — Monitoreo → CPU: % promedio en una ventana (1–10 s), por núcleo, carga y gráfica de variación.
10. **RAM** — Monitoreo → Memoria RAM: total, usada y disponible (con su significado) y swap.
11. **Almacenamiento** — Monitoreo → Almacenamiento: capacidad, usado y libre por unidad, con su ubicación.
12. **Procesos** — Monitoreo → Procesos: PID, nombre, CPU %, memoria; filtrable y ordenable.
13. **Configuración de red** — Red y diagnóstico: IP, MAC, máscara/prefijo, puerta de enlace y DNS por interfaz.
14. **Probar conectividad** — ping (ICMP) o conexión TCP desde esta computadora; tiempos en ms.
15. **Comprobar un puerto** — un puerto TCP: Abierto, Cerrado o Indeterminado.
16. **Consultar servicios** — Administración remota: estado real de 10 servicios habituales + los de práctica.
17. **Iniciar servicio** — solo servicios de práctica autorizados (Ajustes); confirma y vuelve a consultar el estado.
18. **Detener servicio** — igual; con puerto asociado comprueba que ya no responde.
19. **Reiniciar servicio** — verifica que volvió a estar activo y que realmente se reinició (PID/marca nueva).
20. **Explorar mi carpeta** — Archivos: nombre, tipo y tamaño dentro de `<base>/<ID>`; bloquea `..` y enlaces que salgan.
21. **Crear subcarpeta** · 22. **Enviar archivo** · 23. **Descargar archivo** · 24. **Copiar archivo** · 25. **Crear respaldo** —
    Archivos y recuperación (SFTP en Linux; SMB con respaldo PSRP en Windows; progreso, SHA-256 y manifiesto).
26. **Restaurar respaldo** — a una carpeta nueva, comparando contenido con el manifiesto; el respaldo se conserva.
27. **Analizar Temporales** — solo lectura. 28. **Limpiar lo marcado** — revalida rutas y mide el espacio liberado.
29. **Historial** — en el equipo donde se actuó; pendientes locales que se sincronizan sin duplicados.
30. **Informe de evaluación** — copia local y en `Informes` de cada equipo, verificadas con SHA-256.
31. **Recuperar desde ruta revelada** — solo BOSGAME, solo lectura, SHA-256. Acepta `D:\carpeta`,
    `\\192.168.10.223\EvaluacionSemestral\carpeta` o `EvaluacionSemestral\carpeta`; la ruta no está en el código.

**Servicios de práctica:** por defecto `semestral-tcp` (Debian) y `SemestralTCP` (Windows), puerto TCP 18080
(editable en Ajustes). Si la orden directa en Linux da «permiso denegado», se reintenta una vez con `sudo -n` y
queda anotado. SSH, WinRM, SMB, el cortafuegos y los servicios base están protegidos y no se pueden controlar.

## Arquitectura (resumen)
`UI (PySide6 + Fluent) → AppController → servicios → adaptadores (Windows/Linux) → SSH (paramiko) | PSRP (pypsrp) + SMB (smbprotocol)`.
Todo el trabajo de red corre en hilos; la interfaz solo recibe resultados. Las contraseñas viven en memoria
solo durante el intento de conexión y no se guardan en archivos, logs ni inventario.
Detalles: `docs/decisiones.md`, `docs/justificacion_tecnologica.md`, `docs/matriz_31_acciones.md`, `docs/cumplimiento_manual.md`.

## Datos
Windows `%APPDATA%\Komodo`, Linux `~/.local/share/Komodo` (o `--data-dir`): `inventory.json`, `settings.json`,
`known_hosts`, `history.jsonl`, `logs/`.
>>>>>>> 77afeb3 (Komodo publicado)
