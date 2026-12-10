# Implementación Parte 4 — API REST de Ventas

## Archivos modificados

- `ventas/main.py`: API REST, validación, cliente gRPC, traducción de estados y errores.
- `ventas/test_api.py`: 10 pruebas automatizadas para API, idempotencia e integración simulada.
- `ventas/requirements.txt`: dependencias de ejecución compatibles con los stubs protobuf/gRPC generados que ya están en el repositorio.
- `ventas/requirements-dev.txt`: dependencias para ejecutar pytest.
- `facturacion/servidor_grpc.py`: ajuste mínimo de integración para incluir `total_centimos` en la respuesta gRPC de consulta.
- `facturacion/requirements.txt`: versiones mínimas compatibles con el código gRPC/protobuf generado del repositorio.

## Ejecutar las pruebas en Windows PowerShell

Desde la carpeta raíz `Proyecto-Sistemas-Distribuidos`:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
py -m pip install --upgrade pip
py -m pip install -r .\ventas\requirements-dev.txt
py -m pytest -v .\ventas\test_api.py
```

Si PowerShell bloquea la activación del entorno, ejecutar una vez en esa terminal:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1
```

También se pueden ejecutar las pruebas desde la carpeta `ventas`:

```powershell
py -m pip install -r requirements-dev.txt
py -m pytest -v test_api.py
```

## Ejecutar el sistema completo con Docker

Desde la raíz del proyecto:

```powershell
docker compose down
docker compose up --build -d
docker compose ps
```

Comprobar salud:

```powershell
Invoke-RestMethod http://localhost:8000/health
```

## Probar emisión REST manualmente

```powershell
$body = @{
  ruc_emisor = "20123456789"
  cliente_num_doc = "45879632"
  items = @(
    @{
      codigo = "CAF-001"
      descripcion = "Cafe americano"
      cantidad = 2
      precio_unitario_centimos = 650
    },
    @{
      codigo = "PAN-014"
      descripcion = "Sandwich de pollo"
      cantidad = 1
      precio_unitario_centimos = 1250
    }
  )
  total_centimos = 2550
} | ConvertTo-Json -Depth 5

Invoke-RestMethod -Method Post `
  -Uri http://localhost:8000/api/v1/boletas `
  -Headers @{ "Idempotency-Key" = "POS-2026-000001" } `
  -ContentType "application/json" `
  -Body $body
```

Repetir exactamente la misma solicitud con la misma clave debe recuperar el resultado idempotente. Para consultar:

```powershell
Invoke-RestMethod http://localhost:8000/api/v1/boletas/POS-2026-000001
```

## Consideraciones de integración

- `Idempotency-Key` se envía a Facturación como `operation_id`.
- La persistencia y la garantía real de no duplicar emisiones están en Facturación/SQLite. Ventas no usa un diccionario en memoria como fuente de verdad.
- `ALREADY_EXISTS` de gRPC se convierte en HTTP 409.
- `UNAVAILABLE`, `DEADLINE_EXCEEDED` y `CANCELLED` se convierten en HTTP 503.
- Una respuesta `PENDIENTE` se devuelve como HTTP 202.
- El cambio en `facturacion/servidor_grpc.py` solo completa `total_centimos` en `EmitirResponse`, campo que ya existe en `proto/facturacion.proto`. Coordinarlo con Fabián antes de integrar si él está modificando ese archivo.
- Los archivos `facturacion_pb2.py` y `facturacion_pb2_grpc.py` ya generados requieren las versiones mínimas indicadas en `requirements.txt` (protobuf 7.35.1 y grpcio 1.86.0 o superiores compatibles).
