from fastapi import FastAPI

app = FastAPI(title="Facturacion")


# TODO: Integrante Facturacion implementa aqui el servidor gRPC, SQLite y el cliente HTTP de SUNAT.
@app.get("/health")
async def health():
    return {"estado": "ok"}
