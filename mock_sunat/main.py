"""Punto de entrada de Mock SUNAT."""

from contextlib import asynccontextmanager
from typing import Optional

import uvicorn
from fastapi import FastAPI

from api import router
from config import MOCK_SUNAT_DB_PATH, MOCK_SUNAT_PORT
from database import DatabaseSunat


def create_app(db_path: Optional[str] = None) -> FastAPI:
    """Crea la aplicación. Permite inyectar una BD distinta durante las pruebas."""

    ruta_db = db_path or MOCK_SUNAT_DB_PATH

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.db = DatabaseSunat(ruta_db)
        try:
            yield
        finally:
            # DatabaseSunat abre y cierra una conexión por operación.
            app.state.db = None

    app = FastAPI(
        title="Mock SUNAT",
        description="Simulador local de la API de facturación electrónica.",
        version="2.0.0",
        lifespan=lifespan,
    )
    app.include_router(router)
    return app


app = create_app()


if __name__ == "__main__":
    uvicorn.run("main:app", host="0.0.0.0", port=MOCK_SUNAT_PORT)
