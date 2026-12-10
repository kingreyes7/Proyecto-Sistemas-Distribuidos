"""Pruebas del nucleo de facturacion contra localhost:50051.

Uso:
    1. Levantar un mock SUNAT (el de Pedro o el doble de prueba).
    2. Arrancar facturacion: uvicorn main:app --port 8010
    3. python prueba_grpc.py
"""

import grpc

import facturacion_pb2
import facturacion_pb2_grpc

canal = grpc.insecure_channel("localhost:50051")
stub = facturacion_pb2_grpc.FacturacionServiceStub(canal)


def emitir(op_id, total=2550):
    return stub.EmitirBoleta(
        facturacion_pb2.EmitirRequest(
            operation_id=op_id,
            ruc_emisor="20123456789",
            cliente_num_doc="45879632",
            items=[
                facturacion_pb2.Item(
                    codigo="CAF-001", descripcion="Cafe",
                    cantidad=2, precio_unitario_centimos=650,
                ),
                facturacion_pb2.Item(
                    codigo="PAN-014", descripcion="Sandwich",
                    cantidad=1, precio_unitario_centimos=1250,
                ),
            ],
            total_centimos=total,
        )
    )


# 1. Emision nueva
r1 = emitir("POS-2026-000010")
assert r1.estado == facturacion_pb2.ACEPTADA, r1
assert r1.serie == "B001" and r1.correlativo == 1, r1
print("1 OK - nueva:", r1.serie, r1.correlativo)

# 2. Misma clave y contenido -> mismo correlativo, sin doble emision
r2 = emitir("POS-2026-000010")
assert r2.correlativo == 1, r2
print("2 OK - idempotente, correlativo:", r2.correlativo)

# 3. Misma clave, contenido distinto -> conflicto (el 409 de ventas)
try:
    emitir("POS-2026-000010", total=9999)
    raise SystemExit("3 FALLO - no hubo conflicto")
except grpc.RpcError as e:
    assert e.code() == grpc.StatusCode.ALREADY_EXISTS, e.code()
    print("3 OK - conflicto ALREADY_EXISTS")

# 4. Segunda boleta -> correlativo 2
r4 = emitir("POS-2026-000011")
assert r4.correlativo == 2, r4
print("4 OK - segunda boleta correlativo:", r4.correlativo)

# 5. Consulta de la primera
c = stub.ConsultarBoleta(
    facturacion_pb2.ConsultarRequest(operation_id="POS-2026-000010")
)
assert c.correlativo == 1 and c.estado == facturacion_pb2.ACEPTADA, c
print("5 OK - consulta")

# 6. Clave inexistente
c2 = stub.ConsultarBoleta(
    facturacion_pb2.ConsultarRequest(operation_id="NO-EXISTE")
)
assert c2.estado == facturacion_pb2.ESTADO_NO_DEFINIDO, c2
print("6 OK - no existe")

# 7. Dos emisiones en paralelo -> correlativos distintos
import threading

resultados = []
def _paralelo(op):
    resultados.append(emitir(op))

t1 = threading.Thread(target=_paralelo, args=("POS-2026-000012",))
t2 = threading.Thread(target=_paralelo, args=("POS-2026-000013",))
t1.start(); t2.start(); t1.join(); t2.join()
correlativos = sorted(r.correlativo for r in resultados)
assert correlativos == [3, 4], correlativos
print("7 OK - paralelo, correlativos:", correlativos)

print("TODO PASO")
