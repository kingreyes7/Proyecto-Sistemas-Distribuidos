import threading
from concurrent import futures

from fastapi import FastAPI
import grpc

import base_datos
import facturacion_pb2_grpc
from servidor_grpc import FacturacionService

app = FastAPI(title="Facturacion")


@app.get("/health")
async def health():
    return {"estado": "ok"}


def _arrancar_grpc():
    base_datos.inicializar()
    servidor = grpc.server(futures.ThreadPoolExecutor(max_workers=8))
    facturacion_pb2_grpc.add_FacturacionServiceServicer_to_server(
        FacturacionService(), servidor
    )
    servidor.add_insecure_port("[::]:50051")
    servidor.start()
    servidor.wait_for_termination()


# El healthcheck de Docker (8000) y el gRPC (50051) corren en el mismo proceso
threading.Thread(target=_arrancar_grpc, daemon=True).start()
