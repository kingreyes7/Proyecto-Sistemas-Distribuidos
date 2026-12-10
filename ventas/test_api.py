from unittest.mock import MagicMock

import grpc
import pytest
from fastapi.testclient import TestClient

import main

client = TestClient(main.app)


def datos_boleta():
    return {
        "ruc_emisor": "20123456789",
        "cliente_num_doc": "45879632",
        "items": [
            {"codigo": "CAF-001", "descripcion": "Cafe americano", "cantidad": 2,
             "precio_unitario_centimos": 650},
            {"codigo": "PAN-014", "descripcion": "Sandwich de pollo", "cantidad": 1,
             "precio_unitario_centimos": 1250},
        ],
        "total_centimos": 2550,
    }


def respuesta_grpc(estado, serie="B001", correlativo=1, total=2550):
    respuesta = MagicMock()
    respuesta.estado = estado
    respuesta.serie = serie
    respuesta.correlativo = correlativo
    respuesta.mensaje = "Boleta emitida correctamente"
    respuesta.cdr = "CDR-SIMULADO"
    respuesta.total_centimos = total
    return respuesta


class ErrorGrpc(grpc.RpcError):
    def __init__(self, codigo):
        self._codigo = codigo

    def code(self):
        return self._codigo

    def details(self):
        return "Error simulado para pruebas"


@pytest.fixture(autouse=True)
def preparar_stub(monkeypatch):
    stub = MagicMock()
    monkeypatch.setattr(main, "stub", stub)
    return stub


def test_health():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"estado": "ok"}


def test_emitir_boleta_nueva(preparar_stub):
    preparar_stub.ConsultarBoleta.return_value = respuesta_grpc(
        main.facturacion_pb2.ESTADO_NO_DEFINIDO, serie="", correlativo=0
    )
    preparar_stub.EmitirBoleta.return_value = respuesta_grpc(main.facturacion_pb2.ACEPTADA)

    response = client.post("/api/v1/boletas", headers={"Idempotency-Key": "POS-TEST-001"},
                           json=datos_boleta())

    assert response.status_code == 201
    assert response.json()["estado"] == "ACEPTADA"
    assert response.json()["op_id"] == "POS-TEST-001"
    assert response.json()["total_centimos"] == 2550
    preparar_stub.EmitirBoleta.assert_called_once()


def test_repetir_solicitud_misma_clave_mismo_contenido(preparar_stub):
    no_existe = respuesta_grpc(main.facturacion_pb2.ESTADO_NO_DEFINIDO, serie="", correlativo=0)
    existente = respuesta_grpc(main.facturacion_pb2.ACEPTADA)
    preparar_stub.ConsultarBoleta.side_effect = [no_existe, existente]
    preparar_stub.EmitirBoleta.return_value = existente
    headers = {"Idempotency-Key": "POS-TEST-002"}

    primera = client.post("/api/v1/boletas", headers=headers, json=datos_boleta())
    segunda = client.post("/api/v1/boletas", headers=headers, json=datos_boleta())

    assert primera.status_code == 201
    assert segunda.status_code == 200
    assert segunda.json() == primera.json()
    # Ambas llamadas llegan al servicio; Facturacion garantiza que la segunda
    # recupera la fila persistida y no vuelve a emitir ante SUNAT.
    assert preparar_stub.EmitirBoleta.call_count == 2


def test_conflicto_idempotencia(preparar_stub):
    preparar_stub.ConsultarBoleta.return_value = respuesta_grpc(
        main.facturacion_pb2.ACEPTADA
    )
    preparar_stub.EmitirBoleta.side_effect = ErrorGrpc(grpc.StatusCode.ALREADY_EXISTS)

    response = client.post("/api/v1/boletas", headers={"Idempotency-Key": "POS-TEST-003"},
                           json=datos_boleta())

    assert response.status_code == 409
    assert response.json()["error"]["codigo"] == "CLAVE_IDEMPOTENCIA_EN_CONFLICTO"


def test_falta_clave():
    response = client.post("/api/v1/boletas", json=datos_boleta())
    assert response.status_code == 400
    assert response.json()["error"]["codigo"] == "CLAVE_IDEMPOTENCIA_REQUERIDA"


def test_total_incorrecto():
    datos = datos_boleta()
    datos["total_centimos"] = 3000
    response = client.post("/api/v1/boletas", headers={"Idempotency-Key": "POS-TEST-004"},
                           json=datos)
    assert response.status_code == 422
    assert response.json()["error"]["codigo"] == "DATOS_INVALIDOS"


def test_ruc_invalido():
    datos = datos_boleta()
    datos["ruc_emisor"] = "123"
    response = client.post("/api/v1/boletas", headers={"Idempotency-Key": "POS-TEST-005"},
                           json=datos)
    assert response.status_code == 422


def test_facturacion_no_disponible(preparar_stub):
    preparar_stub.ConsultarBoleta.side_effect = ErrorGrpc(grpc.StatusCode.UNAVAILABLE)
    response = client.post("/api/v1/boletas", headers={"Idempotency-Key": "POS-TEST-006"},
                           json=datos_boleta())
    assert response.status_code == 503
    assert response.json()["error"]["codigo"] == "FACTURACION_NO_DISPONIBLE"


def test_boleta_no_encontrada(preparar_stub):
    preparar_stub.ConsultarBoleta.return_value = respuesta_grpc(
        main.facturacion_pb2.ESTADO_NO_DEFINIDO, serie="", correlativo=0
    )
    response = client.get("/api/v1/boletas/POS-TEST-007")
    assert response.status_code == 404
    assert response.json()["error"]["codigo"] == "BOLETA_NO_ENCONTRADA"


def test_operacion_pendiente(preparar_stub):
    preparar_stub.ConsultarBoleta.return_value = respuesta_grpc(
        main.facturacion_pb2.ESTADO_NO_DEFINIDO, serie="", correlativo=0
    )
    preparar_stub.EmitirBoleta.return_value = respuesta_grpc(
        main.facturacion_pb2.PENDIENTE, serie="", correlativo=0
    )
    response = client.post("/api/v1/boletas", headers={"Idempotency-Key": "POS-TEST-008"},
                           json=datos_boleta())
    assert response.status_code == 202
    assert response.json()["estado"] == "PENDIENTE"
    assert response.json()["serie"] is None
    assert response.json()["correlativo"] is None


def test_consultar_boleta_existente(preparar_stub):
    preparar_stub.ConsultarBoleta.return_value = respuesta_grpc(main.facturacion_pb2.ACEPTADA)
    response = client.get("/api/v1/boletas/POS-TEST-009")
    assert response.status_code == 200
    assert response.json()["op_id"] == "POS-TEST-009"
    assert response.json()["total_centimos"] == 2550
