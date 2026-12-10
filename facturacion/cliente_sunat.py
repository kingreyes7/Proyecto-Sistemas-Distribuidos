import os
from decimal import Decimal

import httpx

PROVEEDOR = os.environ.get("SUNAT_PROVEEDOR", "mock")
URL = os.environ.get("SUNAT_URL", "http://mock_sunat:9000/api/v1/boletas")
URL_APISUNAT = "https://sandbox.apisunat.pe/api/v3/documents"
TOKEN = os.environ.get("APISUNAT_TOKEN", "")
TIMEOUT = float(os.environ.get("SUNAT_TIMEOUT", "10"))
MODO = os.environ.get("MODO_SIMULACION")
SERIE = os.environ.get("SUNAT_SERIE", "B001")

class ErrorSunat(Exception):
    pass

def _post(url, cuerpo, headers):
    try:
        r = httpx.post(url, json=cuerpo, headers=headers, timeout=TIMEOUT)
        if r.status_code not in (200, 202):
            raise ErrorSunat("HTTP " + str(r.status_code) + ": " + r.text[:300])
        return r.status_code, r.json()
    except (httpx.HTTPError, ValueError) as e:
        raise ErrorSunat(str(e))

def _a_apisunat(c):
    # Los precios en centimos incluyen IGV (18%): valor_unitario = precio / 1.18 en soles.
    # Se envian como texto Decimal para no perder precision en el total.
    doc = c["cliente_num_doc"]
    return {
        "documento": "boleta",
        "serie": c["serie"],
        "numero": c["numero"],
        "fecha_de_emision": c["fecha"],
        "moneda": "PEN",
        "tipo_operacion": "0101",
        "cliente_tipo_de_documento": "6" if len(doc) == 11 else "1",
        "cliente_numero_de_documento": doc,
        "cliente_denominacion": "CLIENTE VARIOS",
        "cliente_direccion": "-",
        "items": [
            {
                "unidad_de_medida": "NIU",
                "descripcion": i["descripcion"],
                "cantidad": str(i["cantidad"]),
                "valor_unitario": str(Decimal(i["precio_unitario_centimos"]) / Decimal(118)),
                "porcentaje_igv": "18",
                "codigo_tipo_afectacion_igv": "10",
                "nombre_tributo": "IGV",
            }
            for i in c["items"]
        ],
        "total": str(Decimal(c["total_centimos"]) / Decimal(100)),
    }

def emitir(cuerpo):
    """Envia la boleta en formato APISUNAT (mock_sunat usa el mismo formato).

    `cuerpo` es el cuerpo interno con `serie`, `numero` y `fecha` ya asignados.
    """
    if PROVEEDOR == "apisunat":
        url, headers = URL_APISUNAT, {"Authorization": "Bearer " + TOKEN}
    else:
        url, headers = URL, ({"X-Mock-Mode": MODO} if MODO else {})
    _, r = _post(url, _a_apisunat(cuerpo), headers)
    if not isinstance(r, dict) or not r.get("success"):
        raise ErrorSunat(str(r.get("message", "respuesta sin exito")) if isinstance(r, dict) else "respuesta invalida")
    p = r.get("payload") or {}
    estado_map = {"ACEPTADO": "ACEPTADA", "RECHAZADO": "RECHAZADA"}
    estado = estado_map.get(p.get("estado"), "PENDIENTE")
    datos = {
        "estado": estado,
        "serie": cuerpo["serie"],
        "correlativo": cuerpo["numero"],
        "mensaje": r.get("message", ""),
        "cdr": p.get("cdr"),
    }
    return (202 if estado == "PENDIENTE" else 200), datos

