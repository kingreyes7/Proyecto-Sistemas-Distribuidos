from fastapi import FastAPI

app = FastAPI(title="Ventas")


# TODO: Integrante Ventas implementa aqui la API REST, la idempotencia y el cliente gRPC.
@app.get("/health")
async def health():
    return {"estado": "ok"}
