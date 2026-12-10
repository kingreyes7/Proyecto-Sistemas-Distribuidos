import json

import grpc

import base_datos
import cliente_sunat
import facturacion_pb2
import facturacion_pb2_grpc

_ESTADOS = {
    "ACEPTADA": facturacion_pb2.ACEPTADA,
    "RECHAZADA": facturacion_pb2.RECHAZADA,
    "PENDIENTE": facturacion_pb2.PENDIENTE,
}


def _cuerpo(request) -> dict:
    return {
        "operation_id": request.operation_id,
        "ruc_emisor": request.ruc_emisor,
        "cliente_num_doc": request.cliente_num_doc,
        "items": [
            {
                "codigo": i.codigo,
                "descripcion": i.descripcion,
                "cantidad": i.cantidad,
                "precio_unitario_centimos": i.precio_unitario_centimos,
            }
            for i in request.items
        ],
        "total_centimos": request.total_centimos,
    }


def _respuesta(fila) -> facturacion_pb2.EmitirResponse:
    # La serie y el correlativo se reservan antes de enviar, pero solo se
    # exponen cuando SUNAT acepta el comprobante.
    aceptada = fila["estado"] == "ACEPTADA"
    return facturacion_pb2.EmitirResponse(
        estado=_ESTADOS.get(fila["estado"], facturacion_pb2.ESTADO_NO_DEFINIDO),
        serie=(fila["serie"] or "") if aceptada else "",
        correlativo=int(fila["correlativo"] or 0) if aceptada else 0,
        mensaje=fila["mensaje"] or "",
        cdr=fila["cdr"] or "",
        total_centimos=int(fila["total_centimos"] or 0),
    )


def _cuerpo_sunat(fila) -> dict:
    # La fecha sale de creada_en para que cada reintento envie exactamente
    # el mismo comprobante y SUNAT lo trate como repetido, no como conflicto.
    cuerpo = json.loads(fila["cuerpo"])
    cuerpo.update(
        serie=fila["serie"],
        numero=int(fila["correlativo"]),
        fecha=fila["creada_en"][:10],
    )
    return cuerpo


def _enviar_a_sunat(op_id: str):
    """Reserva serie/correlativo (una sola vez), envia a SUNAT y guarda el estado."""
    fila = base_datos.asegurar_numero(op_id, cliente_sunat.SERIE)
    status, datos = cliente_sunat.emitir(_cuerpo_sunat(fila))
    estado = datos.get("estado", "PENDIENTE")
    if status == 200 and estado in ("ACEPTADA", "RECHAZADA"):
        base_datos.guardar_resultado(
            op_id, estado, datos.get("mensaje", ""), datos.get("cdr") or "",
        )
    else:  # 202 PENDIENTE
        base_datos.guardar_resultado(
            op_id, "PENDIENTE", datos.get("mensaje", ""), None,
        )
    return base_datos.obtener(op_id)


class FacturacionService(facturacion_pb2_grpc.FacturacionServiceServicer):

    def EmitirBoleta(self, request, context):
        op_id = (request.operation_id or "").strip()
        if not op_id:
            context.abort(grpc.StatusCode.INVALID_ARGUMENT, "operation_id vacio")
        if not request.items or request.total_centimos <= 0:
            context.abort(grpc.StatusCode.INVALID_ARGUMENT, "boleta invalida")

        cuerpo = _cuerpo(request)
        h = base_datos.hash_contenido(cuerpo)

        fila = base_datos.obtener(op_id)
        duenio = False
        if fila is None:
            duenio = base_datos.reclamar(op_id, h, cuerpo, request.total_centimos)
            fila = base_datos.obtener(op_id)

        if fila is None:
            context.abort(
                grpc.StatusCode.UNAVAILABLE, "no se pudo registrar la operacion"
            )

        # Misma clave con contenido distinto -> el 409 de ventas
        if fila["contenido_hash"] != h:
            context.abort(
                grpc.StatusCode.ALREADY_EXISTS,
                "La clave ya fue usada con un contenido diferente",
            )

        # Ya existia (idempotente): devolvemos lo guardado SIN llamar a SUNAT
        if not duenio:
            return _respuesta(fila)

        # Esta llamada es la dueña: consultar al mock
        try:
            fila = _enviar_a_sunat(op_id)
        except cliente_sunat.ErrorSunat:
            # queda PENDIENTE con su numero reservado; el reintento con la
            # misma clave reenvia el mismo comprobante
            base_datos.liberar(op_id)
            context.abort(
                grpc.StatusCode.UNAVAILABLE, "SUNAT simulada no disponible"
            )
        return _respuesta(fila)

    def ConsultarBoleta(self, request, context):
        fila = base_datos.obtener(request.operation_id)
        if fila is None:
            return facturacion_pb2.EmitirResponse(
                estado=facturacion_pb2.ESTADO_NO_DEFINIDO,
                mensaje="No existe una operacion con esa clave",
            )

        if fila["estado"] == "PENDIENTE":
            # La operacion puede haberse confirmado: reenviar el mismo
            # comprobante (misma serie y numero) es idempotente en SUNAT
            try:
                fila = _enviar_a_sunat(fila["operation_id"])
            except cliente_sunat.ErrorSunat:
                pass  # seguimos con el estado guardado
        return _respuesta(fila)
