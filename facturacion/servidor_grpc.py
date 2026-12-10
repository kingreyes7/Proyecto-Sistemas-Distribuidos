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
    return facturacion_pb2.EmitirResponse(
        estado=_ESTADOS.get(fila["estado"], facturacion_pb2.ESTADO_NO_DEFINIDO),
        serie=fila["serie"] or "",
        correlativo=int(fila["correlativo"] or 0),
        mensaje=fila["mensaje"] or "",
        cdr=fila["cdr"] or "",
    )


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
            status, datos = cliente_sunat.emitir(cuerpo)
        except cliente_sunat.ErrorSunat:
            # nada guardado; el reintento con la misma clave vuelve a intentar
            base_datos.liberar(op_id)
            context.abort(
                grpc.StatusCode.UNAVAILABLE, "SUNAT simulada no disponible"
            )

        estado = datos.get("estado", "PENDIENTE")
        if status == 200 and estado == "ACEPTADA":
            serie = datos.get("serie") or ""
            corr = base_datos.asignar_correlativo(serie) if serie else 0
            base_datos.guardar_resultado(
                op_id, "ACEPTADA", serie, corr,
                datos.get("mensaje", ""), datos.get("cdr") or "",
            )
        elif status == 200 and estado == "RECHAZADA":
            base_datos.guardar_resultado(
                op_id, "RECHAZADA", None, None,
                datos.get("mensaje", ""), datos.get("cdr") or "",
            )
        else:  # 202 PENDIENTE
            base_datos.guardar_resultado(
                op_id, "PENDIENTE", None, None,
                datos.get("mensaje", ""), None,
            )
        return _respuesta(base_datos.obtener(op_id))

    def ConsultarBoleta(self, request, context):
        fila = base_datos.obtener(request.operation_id)
        if fila is None:
            return facturacion_pb2.EmitirResponse(
                estado=facturacion_pb2.ESTADO_NO_DEFINIDO,
                mensaje="No existe una operacion con esa clave",
            )

        if fila["estado"] == "PENDIENTE":
            # La operacion puede haberse confirmado: re-consultar al mock
            try:
                status, datos = cliente_sunat.emitir(json.loads(fila["cuerpo"]))
                estado = datos.get("estado", "PENDIENTE")
                if status == 200 and estado in ("ACEPTADA", "RECHAZADA"):
                    if estado == "ACEPTADA":
                        serie = datos.get("serie") or ""
                        corr = base_datos.asignar_correlativo(serie) if serie else 0
                        base_datos.guardar_resultado(
                            fila["operation_id"], "ACEPTADA", serie, corr,
                            datos.get("mensaje", ""), datos.get("cdr") or "",
                        )
                    else:
                        base_datos.guardar_resultado(
                            fila["operation_id"], "RECHAZADA", None, None,
                            datos.get("mensaje", ""), datos.get("cdr") or "",
                        )
                    fila = base_datos.obtener(fila["operation_id"])
            except cliente_sunat.ErrorSunat:
                pass  # seguimos con el estado guardado
        return _respuesta(fila)
