"""Endpoints HTTP de Mock SUNAT."""

from typing import Optional

from fastapi import APIRouter, Header, HTTPException, Request

from config import MOCK_SUNAT_EMISOR_RUC
from models import BoletasRequest, BoletasResponse, HealthResponse
from service import MockSunatError, consultar_comprobante, procesar_emision

router = APIRouter()


@router.get("/health", response_model=HealthResponse)
async def health() -> HealthResponse:
    return HealthResponse(estado="ok")


@router.post("/api/v1/boletas", response_model=BoletasResponse)
async def emitir_boleta(
    datos: BoletasRequest,
    request: Request,
    x_mock_mode: Optional[str] = Header(default=None, alias="X-Mock-Mode"),
) -> BoletasResponse:
    """Recibe una boleta y delega su procesamiento al servicio."""
    db = request.app.state.db
    try:
        return await procesar_emision(datos, db, x_mock_mode)
    except MockSunatError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={
                "success": False,
                "message": exc.message,
                "error_code": exc.error_code,
            },
        ) from exc


@router.get("/api/v1/boletas/{serie}/{numero}", response_model=BoletasResponse)
async def consultar_boleta(
    serie: str,
    numero: int,
    request: Request,
) -> BoletasResponse:
    """Consulta un comprobante previamente registrado en el simulador."""
    db = request.app.state.db
    existente = consultar_comprobante(
        db=db,
        serie=serie,
        numero=numero,
        emisor_id=MOCK_SUNAT_EMISOR_RUC,
    )
    if existente is None:
        raise HTTPException(
            status_code=404,
            detail={
                "success": False,
                "message": "No existe el comprobante solicitado.",
                "error_code": "NOT_FOUND",
            },
        )
    return BoletasResponse.model_validate(existente)


@router.get("/api/v1/estados")
async def listar_estados() -> dict:
    """Devuelve los estados de comprobante que puede simular el servicio."""
    return {"estados": ["ACEPTADO", "PENDIENTE", "RECHAZADO"]}
