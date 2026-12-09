from fastapi import FastAPI

app = FastAPI(title="Mock SUNAT")


# TODO: Integrante Mock SUNAT implementa aqui el contrato HTTP y los modos de falla.
@app.get("/health")
async def health():
    return {"estado": "ok"}
