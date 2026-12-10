"""Configuración centralizada de Mock SUNAT."""

import os
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent

MOCK_SUNAT_PORT = int(os.getenv("MOCK_SUNAT_PORT", "9000"))
MOCK_SUNAT_DB_PATH = os.getenv(
    "MOCK_SUNAT_DB_PATH", str(BASE_DIR / "sunat.db")
)

# RUC ficticio de emisor para desarrollo. Configurar el RUC de prueba que
# corresponda en el entorno antes de integrar el simulador.
MOCK_SUNAT_EMISOR_RUC = os.getenv("MOCK_SUNAT_EMISOR_RUC", "20123456789")

MOCK_SIMULACION_DEFAULT = os.getenv("MOCK_SIMULACION_DEFAULT", "normal").strip().lower()
MOCK_TIMEOUT_SEGUNDOS = float(os.getenv("MOCK_TIMEOUT_SEGUNDOS", "15"))

MODOS_VALIDOS = {
    "normal",
    "rechazo",
    "pendiente",
    "error_400",
    "error_401",
    "error_422",
    "error_503",
    "timeout",
}


def validar_modo(modo: str | None) -> str:
    """Devuelve el modo solicitado o el predeterminado; rechaza valores inválidos."""
    valor = (modo or MOCK_SIMULACION_DEFAULT).strip().lower()
    if valor not in MODOS_VALIDOS:
        raise ValueError(f"Modo de simulación no válido: {valor}")
    return valor
