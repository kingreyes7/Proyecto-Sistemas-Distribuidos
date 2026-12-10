"""Lógica de emisión, idempotencia y simulación de respuestas/fallos."""

import asyncio
import base64
import hashlib
import json
from typing import Any, Optional
from urllib.parse import quote

from config import (
    MOCK_SUNAT_EMISOR_RUC,
    MOCK_TIMEOUT_SEGUNDOS,
    validar_modo,
)
from database import DatabaseSunat
from models import BoletasRequest, BoletasResponse


class MockSunatError(Exception):
    def __init__(self, status_code: int, message: str, error_code: str):
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.error_code = error_code


def _crear_hash(emisor_id: str, solicitud: dict[str, Any]) -> str:
    contenido = json.dumps(
        {"emisor": emisor_id, "solicitud": solicitud},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    digest = hashlib.sha256(contenido).digest()
    return base64.b64encode(digest).decode("ascii")


def _crear_respuesta(
    solicitud: BoletasRequest,
    datos: dict[str, Any],
    emisor_id: str,
    estado: str,
) -> dict[str, Any]:
    serie = quote(solicitud.serie)
    identificador = f"{emisor_id}-03-{serie}-{solicitud.numero}"
    base_url = "https://mock-sunat.local"

    cdr = None
    if estado in {"ACEPTADO", "RECHAZADO"}:
        cdr = f"{base_url}/R-{identificador}.xml"

    mensaje = (
        f"Boleta {solicitud.serie}-{solicitud.numero} emitida correctamente"
        if estado != "RECHAZADO"
        else f"Boleta {solicitud.serie}-{solicitud.numero} rechazada por SUNAT (simulación)"
    )

    return {
        "success": True,
        "message": mensaje,
        "payload": {
            "estado": estado,
            "hash": _crear_hash(emisor_id, datos),
            "xml": f"{base_url}/{identificador}.xml",
            "cdr": cdr,
            "pdf": {"ticket": f"{base_url}/pdf/ticket/{identificador}"},
        },
    }


async def procesar_emision(
    solicitud: BoletasRequest,
    db: DatabaseSunat,
    modo_solicitado: Optional[str] = None,
) -> BoletasResponse:
    """Procesa una emisión simulada y persiste el resultado idempotentemente."""
    try:
        modo = validar_modo(modo_solicitado)
    except ValueError as exc:
        raise MockSunatError(400, str(exc), "INVALID_MOCK_MODE") from exc

    # Estos escenarios simulan errores del proveedor y no registran una boleta.
    errores = {
        "error_400": (400, "Solicitud rechazada por el servicio simulado.", "BAD_REQUEST"),
        "error_401": (401, "No autorizado en el servicio simulado.", "UNAUTHORIZED"),
        "error_422": (422, "Los datos fueron rechazados por el servicio simulado.", "UNPROCESSABLE_ENTITY"),
        "error_503": (503, "SUNAT no está disponible (simulación).", "SUNAT_NO_DISPONIBLE"),
    }
    if modo in errores:
        status, mensaje, codigo = errores[modo]
        raise MockSunatError(status, mensaje, codigo)

    estados = {
        "normal": "ACEPTADO",
        "rechazo": "RECHAZADO",
        "pendiente": "PENDIENTE",
        "timeout": "ACEPTADO",
    }
    estado = estados[modo]
    datos = solicitud.model_dump(mode="json", exclude_none=True)
    respuesta_dict = _crear_respuesta(
        solicitud=solicitud,
        datos=datos,
        emisor_id=MOCK_SUNAT_EMISOR_RUC,
        estado=estado,
    )

    resultado, respuesta_guardada = db.registrar_o_recuperar(
        emisor_id=MOCK_SUNAT_EMISOR_RUC,
        serie=solicitud.serie,
        numero=solicitud.numero,
        solicitud=datos,
        respuesta=respuesta_dict,
    )

    if resultado == "conflicto":
        raise MockSunatError(
            409,
            "La serie y el número ya existen con datos diferentes.",
            "DUPLICATE_DOCUMENT_CONFLICT",
        )

    # En un reintento idéntico se devuelve la respuesta guardada inmediatamente.
    if resultado == "repetido":
        return BoletasResponse.model_validate(respuesta_guardada)

    # Se registra primero y se demora después. Si el cliente agota su timeout,
    # el reintento encontrará el resultado persistido y no generará otra boleta.
    if modo == "timeout" and MOCK_TIMEOUT_SEGUNDOS > 0:
        await asyncio.sleep(MOCK_TIMEOUT_SEGUNDOS)

    return BoletasResponse.model_validate(respuesta_guardada)


def consultar_comprobante(
    *, db: DatabaseSunat, serie: str, numero: int, emisor_id: str
) -> Optional[dict[str, Any]]:
    return db.recuperar(emisor_id=emisor_id, serie=serie, numero=numero)
