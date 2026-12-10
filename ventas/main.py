import os
from typing import Optional

import grpc
from fastapi import FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictStr, ValidationInfo, field_validator

import facturacion_pb2
import facturacion_pb2_grpc

app = FastAPI(title="Ventas", version="1.0.0")

# En Docker se resuelve por el nombre del servicio definido en docker-compose.
GRPC_TARGET = os.getenv("FACTURACION_GRPC_TARGET", "facturacion:50051")
GRPC_TIMEOUT = float(os.getenv("FACTURACION_GRPC_TIMEOUT", "5"))
_channel = None

# Se deja como variable global para facilitar pruebas mediante monkeypatch.
stub = None


class Item(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    codigo: StrictStr = Field(min_length=1)
    descripcion: StrictStr = Field(min_length=1)
    cantidad: StrictInt = Field(gt=0)
    precio_unitario_centimos: StrictInt = Field(gt=0)


class BoletaRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    ruc_emisor: StrictStr
    cliente_num_doc: StrictStr = Field(min_length=1)
    items: list[Item] = Field(min_length=1)
    total_centimos: StrictInt = Field(gt=0)

    @field_validator("ruc_emisor")
    @classmethod
    def validar_ruc(cls, value: str) -> str:
        if len(value) != 11 or not value.isdigit():
            raise ValueError("Debe contener exactamente 11 digitos")
        return value

    @field_validator("total_centimos")
    @classmethod
    def validar_total(cls, value: int, info: ValidationInfo) -> int:
        items = info.data.get("items", [])
        esperado = sum(i.cantidad * i.precio_unitario_centimos for i in items)
        if value != esperado:
            raise ValueError("Debe coincidir con la suma de los items")
        return value


def obtener_stub():
    """Crea el canal/cliente gRPC solo cuando llega la primera solicitud."""
    global _channel, stub
    if stub is None:
        _channel = grpc.insecure_channel(GRPC_TARGET)
        stub = facturacion_pb2_grpc.FacturacionServiceStub(_channel)
    return stub


def error(codigo: str, mensaje: str, status_code: int, detalles=None):
    payload = {"codigo": codigo, "mensaje": mensaje}
    if detalles is not None:
        payload["detalles"] = detalles
    return JSONResponse(status_code=status_code, content={"error": payload})


@app.exception_handler(RequestValidationError)
async def manejar_validacion(request: Request, exc: RequestValidationError):
    # El contrato prioriza la cabecera obligatoria: si falta, responder 400
    # incluso cuando el cuerpo tambien tenga errores de validacion.
    if request.url.path == "/api/v1/boletas" and not request.headers.get("Idempotency-Key", "").strip():
        return error(
            "CLAVE_IDEMPOTENCIA_REQUERIDA",
            "Debe enviar la cabecera Idempotency-Key",
            400,
        )
    detalles = []
    for item in exc.errors():
        loc = [str(x) for x in item.get("loc", ()) if x not in ("body",)]
        campo = ".".join(loc) or "body"
        if campo == "total_centimos":
            mensaje = "Debe coincidir con la suma de los items"
        elif campo == "ruc_emisor":
            mensaje = "Debe contener exactamente 11 digitos"
        elif item.get("type") in ("int_type", "greater_than"):
            mensaje = "Debe ser un entero positivo"
        else:
            mensaje = "Dato invalido"
        detalles.append({"campo": campo, "mensaje": mensaje})
    return JSONResponse(
        status_code=422,
        content={"error": {
            "codigo": "DATOS_INVALIDOS",
            "mensaje": "El cuerpo no cumple el contrato de boletas",
            "detalles": detalles,
        }},
    )


def _codigo_grpc(exc: grpc.RpcError):
    try:
        return exc.code()
    except Exception:
        return None


def _mapear_error_grpc(exc: grpc.RpcError):
    code = _codigo_grpc(exc)
    if code == grpc.StatusCode.ALREADY_EXISTS:
        return error(
            "CLAVE_IDEMPOTENCIA_EN_CONFLICTO",
            "La clave ya fue usada con un contenido diferente",
            409,
        )
    if code in (grpc.StatusCode.UNAVAILABLE, grpc.StatusCode.DEADLINE_EXCEEDED,
                grpc.StatusCode.CANCELLED):
        return error(
            "FACTURACION_NO_DISPONIBLE",
            "El servicio de facturacion no esta disponible",
            503,
        )
    if code == grpc.StatusCode.INVALID_ARGUMENT:
        return error("DATOS_INVALIDOS", "El servicio de facturacion rechazo los datos", 422)
    return error(
        "FACTURACION_NO_DISPONIBLE",
        "No fue posible completar la comunicacion con facturacion",
        503,
    )


def _crear_request(op_id: str, solicitud: BoletaRequest):
    return facturacion_pb2.EmitirRequest(
        operation_id=op_id,
        ruc_emisor=solicitud.ruc_emisor,
        cliente_num_doc=solicitud.cliente_num_doc,
        items=[
            facturacion_pb2.Item(
                codigo=item.codigo,
                descripcion=item.descripcion,
                cantidad=item.cantidad,
                precio_unitario_centimos=item.precio_unitario_centimos,
            )
            for item in solicitud.items
        ],
        total_centimos=solicitud.total_centimos,
    )


def _estado_texto(estado: int) -> str:
    if estado == facturacion_pb2.ACEPTADA:
        return "ACEPTADA"
    if estado == facturacion_pb2.RECHAZADA:
        return "RECHAZADA"
    if estado == facturacion_pb2.PENDIENTE:
        return "PENDIENTE"
    return "ESTADO_NO_DEFINIDO"


def _respuesta_http(op_id: str, respuesta, total_fallback: Optional[int] = None):
    estado = _estado_texto(respuesta.estado)
    total = getattr(respuesta, "total_centimos", 0) or total_fallback or 0
    return {
        "op_id": op_id,
        "estado": estado,
        "serie": respuesta.serie or None,
        "correlativo": int(respuesta.correlativo) if respuesta.correlativo else None,
        "mensaje": respuesta.mensaje or "",
        "cdr": respuesta.cdr or None,
        "total_centimos": int(total),
    }


@app.get("/health")
async def health():
    return {"estado": "ok"}


@app.post("/api/v1/boletas")
def emitir_boleta(
    solicitud: BoletaRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    if idempotency_key is None or not idempotency_key.strip():
        return error(
            "CLAVE_IDEMPOTENCIA_REQUERIDA",
            "Debe enviar la cabecera Idempotency-Key",
            400,
        )

    op_id = idempotency_key.strip()
    cliente = obtener_stub()
    try:
        # Consultar primero permite distinguir una repeticion idempotente (200)
        # de una operacion nueva (201). EmitirBoleta vuelve a validar atomicamente
        # la clave y el hash en Facturacion, por lo que no se duplica la emision.
        previa = cliente.ConsultarBoleta(
            facturacion_pb2.ConsultarRequest(operation_id=op_id),
            timeout=GRPC_TIMEOUT,
        )
        ya_existia = previa.estado != facturacion_pb2.ESTADO_NO_DEFINIDO

        resultado = cliente.EmitirBoleta(
            _crear_request(op_id, solicitud),
            timeout=GRPC_TIMEOUT,
        )
    except grpc.RpcError as exc:
        return _mapear_error_grpc(exc)

    cuerpo = _respuesta_http(op_id, resultado, solicitud.total_centimos)
    if resultado.estado == facturacion_pb2.PENDIENTE:
        return JSONResponse(status_code=202, content=cuerpo)
    return JSONResponse(status_code=200 if ya_existia else 201, content=cuerpo)


@app.get("/api/v1/boletas/{op_id}")
def consultar_boleta(op_id: str):
    try:
        resultado = obtener_stub().ConsultarBoleta(
            facturacion_pb2.ConsultarRequest(operation_id=op_id),
            timeout=GRPC_TIMEOUT,
        )
    except grpc.RpcError as exc:
        return _mapear_error_grpc(exc)

    if resultado.estado == facturacion_pb2.ESTADO_NO_DEFINIDO:
        return error(
            "BOLETA_NO_ENCONTRADA",
            "No existe una boleta para esa clave de idempotencia",
            404,
        )
    return JSONResponse(status_code=200, content=_respuesta_http(op_id, resultado))
