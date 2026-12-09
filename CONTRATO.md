# Contrato del sistema de boletas

## Servicios

| Servicio | Tecnologia | Puerto | Responsable | Funcion |
|---|---|---:|---|---|
| `pos_web` | HTML, JavaScript y Nginx | 8080 | Integrante POS | Interfaz de caja; envia solicitudes REST a ventas. |
| `ventas` | Python, FastAPI | 8000 | Integrante Ventas | API REST, valida solicitudes y coordina la emision por gRPC. |
| `facturacion` | Python, gRPC, SQLite y HTTP | 50051 (gRPC interno); 8000 (health temporal) | Integrante Facturacion | Persiste operaciones idempotentes, consulta mock_sunat y devuelve el resultado. |
| `mock_sunat` | Python, FastAPI | 9000 | Integrante Mock SUNAT | Simula la recepcion, rechazo, demora y fallas de SUNAT. |
| `ventas_stub` | Python, FastAPI | 8001 | Arquitectura / contratos | Doble determinista de ventas para desarrollar y probar el POS antes del servicio real. |

El puerto 8000 temporal de `facturacion` solo expone `/health` mientras se
implementa el servicio. No es el puerto gRPC ni reemplaza el contrato gRPC.
El puerto 50051 no se publica al host: `ventas` lo consume dentro de Docker.

## API de ventas

### POST `/api/v1/boletas`

Cabecera obligatoria:

```http
Idempotency-Key: POS-2026-000001
Content-Type: application/json
```

El valor de `Idempotency-Key` identifica la operacion. El siguiente es un
ejemplo completo de cuerpo valido:

```json
{
  "ruc_emisor": "20123456789",
  "cliente_num_doc": "45879632",
  "items": [
    {
      "codigo": "CAF-001",
      "descripcion": "Cafe americano",
      "cantidad": 2,
      "precio_unitario_centimos": 650
    },
    {
      "codigo": "PAN-014",
      "descripcion": "Sandwich de pollo",
      "cantidad": 1,
      "precio_unitario_centimos": 1250
    }
  ],
  "total_centimos": 2550
}
```

Los nombres son exactos y estan en `snake_case`. `cantidad`,
`precio_unitario_centimos` y `total_centimos` son enteros; el total debe ser
igual a la suma de cantidad por precio unitario. Todos los importes estan en
centimos: `2550` representa S/ 25.50. No se aceptan montos decimales.

### Respuestas de POST

**201 Created — nueva boleta emitida**

```json
{
  "op_id": "POS-2026-000001",
  "estado": "ACEPTADA",
  "serie": "B001",
  "correlativo": 1,
  "mensaje": "Boleta emitida correctamente",
  "cdr": "CDR-SIMULADO-POS-2026-000001",
  "total_centimos": 2550
}
```

**200 OK — misma clave y mismo contenido; respuesta guardada**

```json
{
  "op_id": "POS-2026-000001",
  "estado": "ACEPTADA",
  "serie": "B001",
  "correlativo": 1,
  "mensaje": "Boleta emitida correctamente",
  "cdr": "CDR-SIMULADO-POS-2026-000001",
  "total_centimos": 2550
}
```

Es la respuesta que se guardo en la primera emision, con el mismo `op_id`,
`serie`, `correlativo`, `cdr` y total. No se emite otra boleta.

**202 Accepted — aceptada para procesamiento, aun sin confirmacion**

```json
{
  "op_id": "POS-2026-000001",
  "estado": "PENDIENTE",
  "serie": null,
  "correlativo": null,
  "mensaje": "Solicitud aceptada; emision aun sin confirmar",
  "cdr": null,
  "total_centimos": 2550
}
```

**400 Bad Request — falta `Idempotency-Key`**

```json
{
  "error": {
    "codigo": "CLAVE_IDEMPOTENCIA_REQUERIDA",
    "mensaje": "Debe enviar la cabecera Idempotency-Key"
  }
}
```

**422 Unprocessable Entity — cuerpo invalido**

```json
{
  "error": {
    "codigo": "DATOS_INVALIDOS",
    "mensaje": "El cuerpo no cumple el contrato de boletas",
    "detalles": [
      {
        "campo": "total_centimos",
        "mensaje": "Debe coincidir con la suma de los items"
      }
    ]
  }
}
```

`detalles` contiene uno o mas errores de validacion; `campo` identifica el
campo afectado. Un cuerpo mal formado tambien devuelve 422 con este mismo
formato.

**409 Conflict — clave ya usada con contenido distinto**

```json
{
  "error": {
    "codigo": "CLAVE_IDEMPOTENCIA_EN_CONFLICTO",
    "mensaje": "La clave ya fue usada con un contenido diferente"
  }
}
```

**503 Service Unavailable — facturacion no disponible**

```json
{
  "error": {
    "codigo": "FACTURACION_NO_DISPONIBLE",
    "mensaje": "El servicio de facturacion no esta disponible"
  }
}
```

### GET `/api/v1/boletas/{op_id}`

`op_id` en la ruta es el valor exacto de la cabecera `Idempotency-Key`
utilizada al crear la boleta; no es un identificador interno de SQLite.

- `200 OK`: devuelve el mismo objeto de respuesta guardado para esa clave.
- `404 Not Found` si la clave no existe:

```json
{
  "error": {
    "codigo": "BOLETA_NO_ENCONTRADA",
    "mensaje": "No existe una boleta para esa clave de idempotencia"
  }
}
```

## Codigos HTTP del POST de ventas

| Codigo | Significado | Cuando se usa |
|---:|---|---|
| 201 | Boleta nueva emitida | La operacion termina confirmada y se guarda su respuesta. |
| 200 | Clave repetida, mismo contenido | Se devuelve la respuesta guardada, sin volver a emitir. |
| 202 | Aceptada, aun sin confirmar | La operacion sigue pendiente de confirmacion; conservar y consultar la misma clave. |
| 400 | Solicitud incompleta | Falta la cabecera `Idempotency-Key`. |
| 422 | Datos invalidos | JSON incorrecto, campos ausentes o invalidos, o total que no coincide. |
| 409 | Conflicto de idempotencia | La misma clave se recibio con un cuerpo diferente. |
| 503 | Facturacion no disponible | Ventas no puede contactar al servicio de facturacion. Reintentar con la misma clave. |

### Casos de prueba de `ventas_stub`

El doble de pruebas activa fallas por el texto de la clave: `409`, `503` y
`400` simulan esos codigos HTTP; `lento` espera 10 segundos y luego emite.
La clave `400` devuelve el formato de error estandar de solicitud invalida.
Estas respuestas simuladas no crean boletas ni se guardan. Las emisiones
exitosas se guardan en memoria durante la vida del proceso; repetir la misma
clave y contenido devuelve 200 con la respuesta guardada. Una clave exitosa
con contenido distinto devuelve 409.

## Contrato HTTP de mock_sunat

`facturacion` envia `POST http://mock_sunat:9000/api/v1/boletas` con
`Content-Type: application/json` y el siguiente cuerpo:

```json
{
  "operation_id": "POS-2026-000001",
  "ruc_emisor": "20123456789",
  "cliente_num_doc": "45879632",
  "items": [
    {
      "codigo": "CAF-001",
      "descripcion": "Cafe americano",
      "cantidad": 2,
      "precio_unitario_centimos": 650
    }
  ],
  "total_centimos": 1300
}
```

Respuesta normal `200 OK`:

```json
{
  "estado": "ACEPTADA",
  "serie": "B001",
  "correlativo": 1,
  "mensaje": "Comprobante aceptado por SUNAT simulada",
  "cdr": "CDR-SIMULADO-POS-2026-000001"
}
```

`cdr` es texto opaco para el POS. Para controlar las pruebas, el mock acepta
la cabecera opcional `X-Mock-Mode`:

| Modo | Comportamiento |
|---|---|
| `normal` (predeterminado) | Devuelve 200 y `estado: ACEPTADA`. |
| `rechazo` | Devuelve 200, `estado: RECHAZADA` y un mensaje explicativo. |
| `pendiente` | Devuelve 202 con `estado: PENDIENTE`; `serie`, `correlativo` y `cdr` son `null`. |
| `error_503` | Devuelve 503 y `{"error":{"codigo":"SUNAT_NO_DISPONIBLE","mensaje":"Mock SUNAT no disponible"}}`. |
| `timeout` | Espera 15 segundos antes de responder; permite probar el timeout del cliente. |

Respuesta `200 OK` para el modo `rechazo`:

```json
{
  "estado": "RECHAZADA",
  "serie": null,
  "correlativo": null,
  "mensaje": "Comprobante rechazado por SUNAT simulada",
  "cdr": "CDR-RECHAZO-POS-2026-000001"
}
```

Respuesta `202 Accepted` para el modo `pendiente`:

```json
{
  "estado": "PENDIENTE",
  "serie": null,
  "correlativo": null,
  "mensaje": "Solicitud recibida; confirmacion pendiente",
  "cdr": null
}
```

Un cuerpo invalido devuelve 422 con este formato:

```json
{
  "error": {
    "codigo": "DATOS_INVALIDOS",
    "mensaje": "El cuerpo no cumple el contrato de boletas",
    "detalles": [
      {
        "campo": "total_centimos",
        "mensaje": "Debe coincidir con la suma de los items"
      }
    ]
  }
}
```

El timeout debe tratarse como resultado incierto: consultar la operacion y
reintentar siempre con el mismo `operation_id`, nunca crear una clave nueva
para la misma venta.

## Reglas que nadie puede romper

1. Los nombres de campo son exactos y estan en `snake_case`.
2. Todo el dinero se expresa en centimos enteros, nunca en decimales.
3. Las URLs de servicio dentro de Docker usan los nombres de servicio:
   `http://ventas:8000` y `http://mock_sunat:9000`; nunca `localhost` para
   comunicacion entre contenedores. El POS usa la ruta relativa `/api` y
   Nginx la reenvia a ventas.
4. Cualquier cambio al contrato se avisa al grupo antes de hacer commit.
5. Si una llamada falla o vence por timeout, conservar la clave de
   idempotencia y consultar antes de intentar una emision nueva.

## Responsables y dependencias

| Responsable | Implementa | Depende de |
|---|---|---|
| Arquitectura / contratos (yo) | Estructura, contratos, Docker Compose, `ventas_stub` y coordinacion de integracion. | Acuerdos del grupo; entrega los contratos a todos antes de implementar. |
| Integrante POS | `pos_web`: interfaz de caja, envio del contrato REST y conservacion de la clave ante reintentos. | Contrato REST de ventas; puede avanzar con `ventas_stub`. |
| Integrante Ventas | `ventas`: validacion REST, idempotencia en la capa de coordinacion y cliente gRPC. | Contrato REST y proto de facturacion; integra con facturacion. |
| Integrante Facturacion | `facturacion`: servicio gRPC, persistencia SQLite, llamadas HTTP al mock y recuperacion de operaciones. | `proto/facturacion.proto` y contrato HTTP del mock; ventas consume su gRPC. |
| Integrante Mock SUNAT | `mock_sunat`: API HTTP simulada y modos de falla. | Contrato HTTP; facturacion consume `http://mock_sunat:9000`. |

Los nombres de integrantes son roles provisionales; el grupo debe reemplazar
`Integrante POS`, `Integrante Ventas`, `Integrante Facturacion` e
`Integrante Mock SUNAT` por los nombres reales.
