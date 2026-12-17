"""Datos NO sensibles de cada operación, en forma de diccionario simple (historial, informe y CSV remoto).

Se extraen del resultado tipado de cada acción; nunca incluyen contraseñas ni contenido de archivos.
"""

from __future__ import annotations

from typing import Any

from komodo.services.file_models import (
    BackupResult,
    CleanupResult,
    CopyResult,
    FolderCreation,
    RestoreResult,
    TempAnalysis,
    TransferResult,
)


def details_of(result: object) -> dict[str, Any]:
    """Resumen serializable del resultado de una acción (vacío si no hay nada que destacar)."""
    if isinstance(result, TransferResult):
        return {
            "tipo": "transferencia", "direccion": result.direction, "archivo": result.final_name or result.file_name,
            "origen": result.source, "destino": result.destination, "tamano_bytes": result.size_b,
            "bytes_transferidos": result.bytes_done, "sha256_origen": result.sha_source,
            "sha256_destino": result.sha_destination, "verificado": result.verified,
            "velocidad_promedio_Bps": result.speed_avg_bps, "tiempo_conexion_s": round(result.connect_s, 3),
            "tiempo_transferencia_s": round(result.transfer_s, 3), "tiempo_verificacion_s": round(result.verify_s, 3),
            "resultado": result.outcome.value, "origen_conservado": result.original_kept,
            "carpeta_revelada": result.origin_folder or None,
        }
    if isinstance(result, CopyResult):
        return {"tipo": "copia", "origen": result.source, "destino": result.destination,
                "tamano_bytes": result.size_b, "verificado": result.verified, "original_conservado": result.original_kept}
    if isinstance(result, FolderCreation):
        return {"tipo": "carpeta", "nombre": result.name, "ruta": result.path, "creada": result.created,
                "ya_existia": result.existed}
    if isinstance(result, BackupResult):
        return {"tipo": "respaldo", "respaldo": result.backup_name, "origen": result.source_label,
                "archivos": len(result.items), "bytes": result.total_bytes, "verificado": result.verified,
                "manifiesto": result.manifest_written}
    if isinstance(result, RestoreResult):
        return {"tipo": "restauracion", "respaldo": result.backup_name, "destino": result.restore_rel,
                "archivos": len(result.items), "bytes": result.total_bytes, "verificado": result.verified,
                "originales_modificados": len(result.changed_originals), "faltantes": len(result.missing)}
    if isinstance(result, TempAnalysis):
        return {"tipo": "analisis_temporales", "archivos": len(result.files), "carpetas": len(result.folders),
                "bytes": result.total_bytes}
    if isinstance(result, CleanupResult):
        return {"tipo": "limpieza_temporales", "pedidos": result.requested, "borrados": len(result.deleted),
                "fallidos": len(result.failed), "omitidos": len(result.skipped),
                "bytes_liberados": result.freed_bytes, "bytes_antes": result.bytes_before,
                "bytes_despues": result.bytes_after}
    return _report_details(result)


def _report_details(result: object) -> dict[str, Any]:
    """Acción 30 (importación diferida: ese módulo depende de las evidencias)."""
    from komodo.services.report_service import ReportResult

    if isinstance(result, ReportResult):
        return {"tipo": "informe", "archivo": result.file_name, "alcance": result.scope, "sha256": result.sha256,
                "acciones": result.actions, "errores": result.errors, "transferencias": result.transfers,
                "copia_local": result.local_verified,
                "copias": {c.device: c.state for c in result.copies}}
    return {}


def details_text(details: dict[str, Any]) -> str:
    """Texto corto «clave=valor; …» para la columna `evidencia` del CSV (sin cadenas largas)."""
    parts = []
    for key, value in details.items():
        if value in (None, "", False) and key not in ("verificado",):
            continue
        text = str(value)
        if len(text) > 70:
            text = text[:12] + "…"
        parts.append(f"{key}={text}")
    return "; ".join(parts)[:400]
