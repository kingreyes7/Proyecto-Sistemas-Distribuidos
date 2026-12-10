import os

import httpx

URL = os.environ.get("SUNAT_URL", "http://mock_sunat:9000/api/v1/boletas")
TIMEOUT = float(os.environ.get("SUNAT_TIMEOUT", "10"))  # < 15 s para probar el modo "timeout"
MODO = os.environ.get("MODO_SIMULACION")  # p.ej. "rechazo", "pendiente", "error_503"


class ErrorSunat(Exception):
    """El mock no respondio o devolvio un error."""


def emitir(cuerpo: dict):
    """Devuelve (status_code, datos). Lanza ErrorSunat en 5xx o timeout."""
    headers = {"Content-Type": "application/json"}
    if MODO:
        headers["X-Mock-Mode"] = MODO
    try:
        r = httpx.post(URL, json=cuerpo, headers=headers, timeout=TIMEOUT)
    except httpx.HTTPError as e:
        raise ErrorSunat(str(e))
    if r.status_code >= 500:
        raise ErrorSunat(f"HTTP {r.status_code}")
    if r.status_code not in (200, 202):
        raise ErrorSunat(f"HTTP inesperado {r.status_code}")
    return r.status_code, r.json()
