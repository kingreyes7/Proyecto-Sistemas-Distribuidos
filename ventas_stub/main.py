import asyncio
from asyncio import Lock
from typing import Dict, Tuple

from fastapi import FastAPI, Header
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictInt,
    StrictStr,
    ValidationInfo,
    field_validator,
)

app = FastAPI(title="Ventas Stub")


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
    def validar_ruc(cls, valor: str) -> str:
        if len(valor) != 11 or not valor.isdigit():
            raise ValueError("Debe contener exactamente 11 digitos")
        return valor

    @field_validator("total_centimos")
    @classmethod
    def validar_total(cls, valor: int, info: ValidationInfo) -> int:
        items = info.data.get("items", [])
        calculado = sum(item.cantidad * item.precio_unitario_centimos for item in items)
        if valor != calculado:
            raise ValueError("Debe coincidir con la suma de los items")
        return valor


respuestas: Dict[str, Tuple[dict, dict]] = {}
correlativo_actual = 0
bloqueo = Lock()


def error(codigo: str, mensaje: str, estado_http: int) -> JSONResponse:
    return JSONResponse(
        status_code=estado_http,
        content={"error": {"codigo": codigo, "mensaje": mensaje}},
    )


@app.exception_handler(RequestValidationError)
async def manejar_validacion(_request, exc: RequestValidationError):
    detalles = []
    for detalle in exc.errors():
        ubicacion = [str(parte) for parte in detalle["loc"] if parte not in ("body",)]
        campo = ".".join(ubicacion) or "body"
        if campo == "total_centimos":
            mensaje = "Debe coincidir con la suma de los items"
        elif campo == "ruc_emisor":
            mensaje = "Debe contener exactamente 11 digitos"
        elif detalle["type"] in ("int_type", "greater_than"):
            mensaje = "Debe ser un entero positivo"
        else:
            mensaje = "Dato invalido"
        detalles.append(
            {
                "campo": campo,
                "mensaje": mensaje,
            }
        )
    return JSONResponse(
        status_code=422,
        content={
            "error": {
                "codigo": "DATOS_INVALIDOS",
                "mensaje": "El cuerpo no cumple el contrato de boletas",
                "detalles": detalles,
            }
        },
    )


@app.get("/health")
async def health():
    return {"estado": "ok"}


@app.post("/api/v1/boletas")
async def emitir_boleta(
    solicitud: BoletaRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    global correlativo_actual

    if not idempotency_key:
        return error(
            "CLAVE_IDEMPOTENCIA_REQUERIDA",
            "Debe enviar la cabecera Idempotency-Key",
            400,
        )

    cuerpo = solicitud.model_dump(mode="json")
    async with bloqueo:
        guardada = respuestas.get(idempotency_key)
        if guardada is not None:
            cuerpo_guardado, respuesta = guardada
            if cuerpo_guardado != cuerpo:
                return error(
                    "CLAVE_IDEMPOTENCIA_EN_CONFLICTO",
                    "La clave ya fue usada con un contenido diferente",
                    409,
                )
            return JSONResponse(status_code=200, content=respuesta)

    if "409" in idempotency_key:
        return error(
            "CLAVE_IDEMPOTENCIA_EN_CONFLICTO",
            "La clave ya fue usada con un contenido diferente",
            409,
        )
    if "503" in idempotency_key:
        return error(
            "FACTURACION_NO_DISPONIBLE",
            "El servicio de facturacion no esta disponible",
            503,
        )
    if "400" in idempotency_key:
        return error(
            "CLAVE_IDEMPOTENCIA_REQUERIDA",
            "Solicitud de prueba rechazada por el stub",
            400,
        )
    if "lento" in idempotency_key:
        await asyncio.sleep(10)

    async with bloqueo:
        guardada = respuestas.get(idempotency_key)
        if guardada is not None:
            cuerpo_guardado, respuesta = guardada
            if cuerpo_guardado != cuerpo:
                return error(
                    "CLAVE_IDEMPOTENCIA_EN_CONFLICTO",
                    "La clave ya fue usada con un contenido diferente",
                    409,
                )
            return JSONResponse(status_code=200, content=respuesta)

        correlativo_actual += 1
        respuesta = {
            "op_id": idempotency_key,
            "estado": "ACEPTADA",
            "serie": "B001",
            "correlativo": correlativo_actual,
            "mensaje": "Boleta emitida correctamente",
            "cdr": f"CDR-SIMULADO-{idempotency_key}",
            "total_centimos": solicitud.total_centimos,
        }
        respuestas[idempotency_key] = (cuerpo, respuesta)

    return JSONResponse(status_code=201, content=respuesta)


@app.get("/api/v1/boletas/{op_id}")
async def consultar_boleta(op_id: str):
    async with bloqueo:
        guardada = respuestas.get(op_id)
        if guardada is None:
            return error(
                "BOLETA_NO_ENCONTRADA",
                "No existe una boleta para esa clave de idempotencia",
                404,
            )
        return JSONResponse(status_code=200, content=guardada[1])
