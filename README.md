# Sistema distribuido de emision de boletas

Proyecto universitario que simula un punto de venta conectado a un backend
propio de facturacion y a un mock de SUNAT. La clave `Idempotency-Key`
permite reintentar solicitudes tras una falla de red sin emitir dos veces la
misma boleta. `ventas_stub` permite al integrante POS desarrollar sin esperar
a que ventas este terminado.

## Puertos

| Servicio | Puerto local | Uso |
|---|---:|---|
| `odoo` | 8069 | Odoo 18 POS, cliente externo: http://localhost:8069 |
| `db` | No publicado | PostgreSQL 16 de Odoo |
| `pos_web` | 8080 | Interfaz web: http://localhost:8080 |
| `ventas` | 8000 | API REST; verificacion: http://localhost:8000/health |
| `ventas_stub` | 8001 | API de prueba para el POS; verificacion: http://localhost:8001/health |
| `mock_sunat` | 9000 | Mock HTTP; verificacion: http://localhost:9000/health |
| `facturacion` | No publicado | gRPC interno en 50051; `/health` temporal interno en 8000 |

Entre contenedores se usan nombres DNS de servicio, no `localhost`: ventas
se conecta a facturacion por gRPC en `facturacion:50051`, y facturacion
consulta `http://mock_sunat:9000`. El POS llama a `/api` en el mismo origen;
Nginx reenvia esa ruta a ventas.

## Levantar el sistema

Desde la carpeta raiz del proyecto:

```powershell
docker compose up --build
```

Para ejecutarlo en segundo plano:

```powershell
docker compose up --build -d
```

Los contenedores comparten la red `sistema`. La base SQLite se conserva en
el volumen nombrado `facturacion_datos`.

## Verificar

Comprueba que los servicios HTTP esten saludables:

```powershell
docker compose ps
curl.exe -i http://localhost:8080/
curl.exe -i http://localhost:8000/health
curl.exe -i http://localhost:8001/health
curl.exe -i http://localhost:9000/health
```

Prueba el stub con una clave nueva (debe devolver 201), repite exactamente la
solicitud con la misma clave (debe devolver 200 y el mismo correlativo), y
prueba claves que contengan `409`, `503`, `400` o `lento` para activar los
casos de prueba. En el stub, una respuesta exitosa se conserva en memoria
mientras el proceso siga activo. Consulta la API completa y los JSON exactos
en [CONTRATO.md](./CONTRATO.md).

Para detener los contenedores:

```powershell
docker compose down
```

## Estructura y responsables

| Ruta | Responsable | Contenido |
|---|---|---|
| `odoo/addons/pos_sunat_bridge/` | Favinovech | Modulo de Odoo 18 que envia las ventas del POS a ventas. Ver [GUIA_PARTE_5_FAVINOVECH.md](./GUIA_PARTE_5_FAVINOVECH.md). |
| `pos_web/` | Favinovech | POS web: segundo cliente de la misma API REST. |
| `ventas/` | Integrante Ventas | Esqueleto FastAPI; REST, idempotencia y cliente gRPC pendientes. |
| `facturacion/` | Integrante Facturacion | Esqueleto de salud; gRPC, SQLite y cliente HTTP pendientes. |
| `mock_sunat/` | Integrante Mock SUNAT | Esqueleto FastAPI; contrato y modos de falla pendientes. |
| `ventas_stub/` | Arquitectura / contratos | Doble REST funcional para el desarrollo y pruebas del POS. |
| `proto/` | Arquitectura / contratos | Contrato gRPC de facturacion. |
| `docker-compose.yml` | Arquitectura / contratos | Red, puertos, volumen y healthchecks. |
| `CONTRATO.md` | Arquitectura / contratos | Contratos y reglas de integracion. |

Los roles son provisionales. Sustituyan los nombres de rol por los nombres
reales del grupo antes de repartir el trabajo.

## Primeros pasos para cada integrante

- **Integrante POS:** levantar Compose, abrir http://localhost:8080 y usar
  `ventas_stub` en el puerto 8001 para probar el contrato y los reintentos.
- **Integrante Ventas:** implementar `POST` y `GET` segun `CONTRATO.md`,
  generar y utilizar el cliente desde `proto/facturacion.proto`, y mantener
  la clave original al reintentar.
- **Integrante Facturacion:** generar los stubs gRPC desde el proto,
  implementar `FacturacionService`, persistir la clave y resultado en SQLite
  y consumir el mock por su nombre DNS de Docker.
- **Integrante Mock SUNAT:** implementar el endpoint y los modos de falla
  descritos en el contrato; devolver respuestas repetibles para una misma
  operacion.
- **Arquitectura / contratos:** revisar cambios de contrato con el grupo,
  integrar los servicios y mantener funcionando el entorno local.

Los archivos `main.py` de ventas, facturacion y mock_sunat solo exponen
`GET /health`; sus implementaciones funcionales corresponden a sus
responsables.
