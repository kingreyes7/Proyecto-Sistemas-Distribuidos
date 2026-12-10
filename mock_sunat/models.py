"""Modelos Pydantic para las solicitudes y respuestas de Mock SUNAT."""

from datetime import date, time
from decimal import Decimal, ROUND_HALF_UP
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator


CENTAVO = Decimal("0.01")


class ItemBoleta(BaseModel):
    model_config = ConfigDict(extra="forbid")

    unidad_de_medida: str = Field(default="NIU", min_length=1)
    descripcion: str = Field(min_length=1)
    cantidad: Decimal = Field(gt=0)
    valor_unitario: Decimal = Field(ge=0)
    porcentaje_igv: Decimal = Field(default=Decimal("18"), ge=0, le=100)
    codigo_tipo_afectacion_igv: str = Field(default="10", min_length=1)
    nombre_tributo: str = Field(default="IGV", min_length=1)


class BoletasRequest(BaseModel):
    """Entrada con los nombres de campos del ejemplo de APISUNAT."""

    model_config = ConfigDict(extra="forbid")

    documento: Literal["boleta"] = "boleta"
    serie: str = Field(min_length=4, max_length=4, pattern=r"^[A-Za-z][A-Za-z0-9]{3}$")
    numero: int = Field(ge=1)
    fecha_de_emision: date
    hora_de_emision: Optional[time] = None
    moneda: str = Field(default="PEN", min_length=3, max_length=3)
    tipo_operacion: str = Field(default="0101", min_length=1)

    cliente_tipo_de_documento: str = Field(min_length=1)
    cliente_numero_de_documento: str = Field(min_length=1)
    cliente_denominacion: str = Field(min_length=1)
    cliente_direccion: Optional[str] = None

    items: list[ItemBoleta] = Field(min_length=1)
    total: Decimal = Field(ge=0)

    @model_validator(mode="after")
    def validar_total(self):
        """Comprueba el total de una boleta simple con los IGV indicados."""
        total_calculado = Decimal("0")
        for item in self.items:
            subtotal = item.cantidad * item.valor_unitario
            importe_con_igv = subtotal * (Decimal("1") + item.porcentaje_igv / Decimal("100"))
            total_calculado += importe_con_igv

        total_calculado = total_calculado.quantize(CENTAVO, rounding=ROUND_HALF_UP)
        total_recibido = self.total.quantize(CENTAVO, rounding=ROUND_HALF_UP)

        if total_calculado != total_recibido:
            raise ValueError(
                f"El total recibido ({total_recibido}) no coincide con el total "
                f"calculado ({total_calculado}) según los ítems y sus porcentajes de IGV."
            )
        return self


class RespuestaPDF(BaseModel):
    ticket: str


class RespuestaPayload(BaseModel):
    estado: Literal["ACEPTADO", "PENDIENTE", "RECHAZADO"]
    hash: str
    xml: str
    cdr: Optional[str] = None
    pdf: RespuestaPDF


class BoletasResponse(BaseModel):
    success: bool = True
    message: str
    payload: RespuestaPayload


class HealthResponse(BaseModel):
    estado: str = "ok"
