"""Pruebas básicas de los endpoints y la persistencia de Mock SUNAT."""

import pytest
from fastapi.testclient import TestClient

from main import create_app


@pytest.fixture
def client(tmp_path):
    app = create_app(str(tmp_path / "mock_test.db"))
    with TestClient(app) as test_client:
        yield test_client


def payload(serie="B001", numero=1):
    return {
        "documento": "boleta",
        "serie": serie,
        "numero": numero,
        "fecha_de_emision": "2025-01-03",
        "moneda": "PEN",
        "tipo_operacion": "0101",
        "cliente_tipo_de_documento": "1",
        "cliente_numero_de_documento": "75413811",
        "cliente_denominacion": "CLIENTE DE PRUEBA",
        "cliente_direccion": "AV. DE PRUEBA - LIMA",
        "items": [
            {
                "unidad_de_medida": "NIU",
                "descripcion": "Producto de prueba",
                "cantidad": "1",
                "valor_unitario": "1000.00",
                "porcentaje_igv": "18",
                "codigo_tipo_afectacion_igv": "10",
                "nombre_tributo": "IGV",
            }
        ],
        "total": "1180.00",
    }


def test_health(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"estado": "ok"}


def test_emision_normal(client):
    response = client.post("/api/v1/boletas", json=payload())
    assert response.status_code == 200
    assert response.json()["success"] is True
    assert response.json()["payload"]["estado"] == "ACEPTADO"
    assert response.json()["payload"]["cdr"] is not None


def test_emision_rechazada(client):
    response = client.post(
        "/api/v1/boletas",
        json=payload("B002", 2),
        headers={"X-Mock-Mode": "rechazo"},
    )
    assert response.status_code == 200
    assert response.json()["payload"]["estado"] == "RECHAZADO"


def test_emision_pendiente(client):
    response = client.post(
        "/api/v1/boletas",
        json=payload("B003", 3),
        headers={"X-Mock-Mode": "pendiente"},
    )
    assert response.status_code == 200
    assert response.json()["payload"]["estado"] == "PENDIENTE"
    assert response.json()["payload"]["cdr"] is None


@pytest.mark.parametrize(
    ("modo", "status"),
    [("error_400", 400), ("error_401", 401), ("error_422", 422), ("error_503", 503)],
)
def test_errores_simulados(client, modo, status):
    response = client.post(
        "/api/v1/boletas",
        json=payload("B004", 4),
        headers={"X-Mock-Mode": modo},
    )
    assert response.status_code == status
    assert response.json()["detail"]["success"] is False


def test_modo_invalido(client):
    response = client.post(
        "/api/v1/boletas",
        json=payload("B005", 5),
        headers={"X-Mock-Mode": "modo_inexistente"},
    )
    assert response.status_code == 400


def test_total_incorrecto(client):
    datos = payload("B006", 6)
    datos["total"] = "1000.00"
    response = client.post("/api/v1/boletas", json=datos)
    assert response.status_code == 422


def test_idempotencia_misma_solicitud(client):
    datos = payload("B007", 7)
    primera = client.post("/api/v1/boletas", json=datos)
    segunda = client.post("/api/v1/boletas", json=datos)
    assert primera.status_code == 200
    assert segunda.status_code == 200
    assert segunda.json() == primera.json()


def test_mismo_numero_con_datos_distintos_genera_conflicto(client):
    primera = payload("B008", 8)
    segunda = payload("B008", 8)
    segunda["cliente_denominacion"] = "OTRO CLIENTE"

    assert client.post("/api/v1/boletas", json=primera).status_code == 200
    respuesta = client.post("/api/v1/boletas", json=segunda)
    assert respuesta.status_code == 409


def test_consulta_boleta(client):
    datos = payload("B009", 9)
    emitida = client.post("/api/v1/boletas", json=datos)
    consultada = client.get("/api/v1/boletas/B009/9")
    assert emitida.status_code == 200
    assert consultada.status_code == 200
    assert consultada.json()["payload"] == emitida.json()["payload"]


def test_consulta_inexistente(client):
    response = client.get("/api/v1/boletas/B099/99")
    assert response.status_code == 404


def test_persistencia_entre_instancias(tmp_path):
    ruta_db = str(tmp_path / "persistencia.db")
    datos = payload("B010", 10)

    with TestClient(create_app(ruta_db)) as primer_cliente:
        emitida = primer_cliente.post("/api/v1/boletas", json=datos)
        assert emitida.status_code == 200

    with TestClient(create_app(ruta_db)) as segundo_cliente:
        consultada = segundo_cliente.get("/api/v1/boletas/B010/10")
        assert consultada.status_code == 200
        assert consultada.json()["payload"] == emitida.json()["payload"]


def test_timeout_guarda_resultado_antes_de_responder(client, monkeypatch):
    import service

    monkeypatch.setattr(service, "MOCK_TIMEOUT_SEGUNDOS", 0.01)
    datos = payload("B011", 11)

    primera = client.post(
        "/api/v1/boletas",
        json=datos,
        headers={"X-Mock-Mode": "timeout"},
    )
    segunda = client.post("/api/v1/boletas", json=datos)

    assert primera.status_code == 200
    assert segunda.status_code == 200
    assert segunda.json() == primera.json()
