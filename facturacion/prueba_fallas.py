"""Pruebas de los modos de falla del nucleo de facturacion.

Requiere el SUNAT falso (dispara modos por texto del operation_id).
Uso: python prueba_fallas.py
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


def codigo_error(op_id):
    try:
        emitir(op_id)
    except grpc.RpcError as e:
        return e.code()
    return None


# 1. Rechazo de SUNAT -> RECHAZADA sin serie ni correlativo
r = emitir("FALLA-RECHAZO-1")
assert r.estado == facturacion_pb2.RECHAZADA, r
assert r.serie == "" and r.correlativo == 0, r
print("1 OK - rechazo sin serie/correlativo")

# 2. Mock en 503 -> UNAVAILABLE y NADA guardado
code = codigo_error("FALLA-SUNAT503-1")
assert code == grpc.StatusCode.UNAVAILABLE, code
c = stub.ConsultarBoleta(
    facturacion_pb2.ConsultarRequest(operation_id="FALLA-SUNAT503-1")
)
assert c.estado == facturacion_pb2.ESTADO_NO_DEFINIDO, c
print("2 OK - 503 sin persistir nada")

# 3. Timeout -> UNAVAILABLE (resultado incierto) y NADA guardado
code = codigo_error("FALLA-TIMEOUT-1")
assert code == grpc.StatusCode.UNAVAILABLE, code
c = stub.ConsultarBoleta(
    facturacion_pb2.ConsultarRequest(operation_id="FALLA-TIMEOUT-1")
)
assert c.estado == facturacion_pb2.ESTADO_NO_DEFINIDO, c
print("3 OK - timeout sin persistir nada")

# 4. Pendiente -> la consulta lo confirma
r = emitir("FALLA-PENDIENTE-1")
assert r.estado == facturacion_pb2.PENDIENTE, r
assert r.serie == "" and r.correlativo == 0, r
c = stub.ConsultarBoleta(
    facturacion_pb2.ConsultarRequest(operation_id="FALLA-PENDIENTE-1")
)
assert c.estado == facturacion_pb2.ACEPTADA, c
assert c.serie == "B001" and c.correlativo > 0, c
print("4 OK - pendiente confirmado en la consulta:", c.serie, c.correlativo)

# 5. Tras el 503, reintentar con la MISMA clave funciona (no se creo otra)
r = emitir("FALLA-SUNAT503-1")
assert r.estado == facturacion_pb2.ACEPTADA, r
print("5 OK - reintento tras 503 con la misma clave")

print("TODO PASO")
