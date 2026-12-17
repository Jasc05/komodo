"""Configuración del sistema de logging con filtro estricto anti-secretos."""

from __future__ import annotations

import logging
import re
import sys
import threading
from logging.handlers import RotatingFileHandler

from komodo.config.paths import get_logs_dir

# Patrones para detectar y enmascarar contraseñas en los registros
SECRET_PATTERNS = [
    re.compile(r"(password|passwd|contraseña|secret|key|pwd)\s*[=:]\s*['\"]?([^'\"\s]+)['\"]?", re.IGNORECASE),
]


class AntiSecretFilter(logging.Filter):
    """Filtro de seguridad que sustituye contraseñas o tokens por [REDACTADO]."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            for pat in SECRET_PATTERNS:
                record.msg = pat.sub(r"\1=***REDACTADO***", record.msg)
        return True


def setup_logging() -> None:
    """Inicializa el archivo de registro rotativo y los hooks globales."""
    log_file = get_logs_dir() / "komodo.log"

    root_logger = logging.getLogger()
    root_logger.setLevel(logging.INFO)

    # Evitar duplicar handlers si se llama varias veces
    if root_logger.handlers:
        return

    # Manejador rotativo de archivo (máximo 5 MB, hasta 3 archivos de respaldo)
    file_handler = RotatingFileHandler(
        str(log_file),
        maxBytes=5 * 1024 * 1024,
        backupCount=3,
        encoding="utf-8",
    )
    formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] [%(name)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    file_handler.setFormatter(formatter)
    file_handler.addFilter(AntiSecretFilter())

    root_logger.addHandler(file_handler)

    # Red de seguridad global para capturar excepciones no controladas
    def _sys_excepthook(exc_type, exc_value, exc_traceback):
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_traceback)
            return
        root_logger.critical("Excepción no controlada en el hilo principal:", exc_info=(exc_type, exc_value, exc_traceback))

    def _thread_excepthook(args):
        root_logger.critical(f"Excepción no controlada en el hilo {args.thread.name}:", exc_info=(args.exc_type, args.exc_value, args.exc_traceback))

    sys.excepthook = _sys_excepthook
    threading.excepthook = _thread_excepthook
