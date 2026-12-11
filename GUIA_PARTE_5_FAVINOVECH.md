# Implementación Parte 5: cliente Odoo POS (y POS web)

Responsable: Favinovech. Odoo 18 es el cliente externo: registra la venta y la
envía a Ventas por REST. El POS web es un segundo cliente del mismo contrato.

```
[Odoo POS] --REST + Idempotency-Key--> [Ventas] --gRPC--> [Facturación] --HTTP--> [Mock SUNAT]
[POS web ] --REST + Idempotency-Key--^
```

## Archivos agregados o modificados

| Archivo | Contenido |
|---|---|
| `odoo/addons/pos_sunat_bridge/` | Módulo de Odoo 18: envío, consulta, cron, vistas y botones de demostración. |
| `odoo/addons/pos_sunat_bridge/tests/` | 13 pruebas automáticas con la API simulada. |
| `docker-compose.yml` | Nuevos servicios `db` (PostgreSQL 16) y `odoo` (Odoo 18) en la red `sistema`; variable `MOCK_MODO` en `mock_sunat`. |
| `pos_web/index.html` | POS web funcional (antes era el esqueleto). |

## Diferencias con la guía del curso (y por qué)

Todo se probó con Odoo 18 real, el backend del repositorio y ventas hechas en la
pantalla del POS. El código de la guía no funcionaba tal cual:

1. **El cuerpo no lleva `operation_id` ni `cliente_tipo_doc`.** Ventas usa
   `extra="forbid"` y respondía 422. La clave viaja solo en la cabecera
   `Idempotency-Key`, como dice `CONTRATO.md`.
2. **Odoo 18 manda todos los campos de `pos.order` desde el POS**, incluido
   `sd_estado=false`. La orden quedaba sin estado y no la enviaba ni el envío
   automático ni el cron. El módulo descarta los campos `sd_*` en `sync_from_ui`.
3. **`RECHAZADA` queda como Rechazada.** En la guía quedaba pendiente para
   siempre. Una serie o correlativo nulo ya no se muestra como `None-None`.
4. **Montos al céntimo.** Se usa el importe final de cada línea (con IGV y
   descuento), así el total siempre cuadra con la validación de Ventas. Una
   línea que no se divide exacto (kilos, descuentos) va como 1 unidad por el
   importe de la línea.
5. **Cuerpo congelado.** El JSON del primer intento se guarda y cada reintento
   manda exactamente el mismo con la misma clave. Si cambiara (por ejemplo, se
   edita el cliente), Facturación vería otro hash y Ventas respondería 409.
6. **Clave natural con prefijo de la base:**
   `ODOO-<8 caracteres del UUID de la base>-<referencia del POS>`, por ejemplo
   `ODOO-a8b64a01-00001-003-0001`. No choca con las claves del POS web ni con
   una base de Odoo recreada que reinicia la numeración mientras el volumen de
   Facturación conserva las claves antiguas.
7. **Estados:** timeout → Pendiente (se consulta con GET, no se reenvía);
   503 o sin red → Error de envío (el cron reenvía con la misma clave);
   409, 400 y 422 → Rechazada (reintentar no lo arregla).
8. Las ventas que ya existían al instalar el módulo y las devoluciones quedan
   en "No aplica" y no se envían solas.
9. Botones de demostración en la pestaña **Boleta SUNAT**: "Probar
   idempotencia" y "Probar conflicto 409". No cambian el estado de la orden.

## Levantar todo (PowerShell, desde la raíz)

```powershell
git pull
docker compose up --build -d
docker compose ps
docker compose exec odoo curl -i http://ventas:8000/health
```

Odoo: http://localhost:8069 · POS web: http://localhost:8080

Dentro de Docker nunca se usa `localhost`: Odoo llega a la API por el nombre
del servicio, `http://ventas:8000`.

## Configurar Odoo (una sola vez)

1. Abrir http://localhost:8069 y crear la base: nombre `sd`, idioma Español
   (PE), país **Perú**, sin datos de demostración. Guardar la contraseña maestra.
2. Apps → **Punto de venta** → Instalar.
3. Ajustes → al final → **Activar el modo de desarrollador**.
4. Punto de venta → Productos: crear 3 o 4 productos con precio, marcar
   **Disponible en PdV** y poner el impuesto **IGV 18 %**.
5. Crear un cliente con tipo de identificación **DNI** y número `45879632`.
6. Apps → menú ⋮ → **Actualizar lista de aplicaciones** → quitar el filtro
   *Aplicaciones* → buscar `pos_sunat_bridge` → **Activar**.
7. Revisar en Ajustes → Técnico → Parámetros del sistema (se crean solos):

| Clave | Valor | Para qué |
|---|---|---|
| `sd.ventas_url` | `http://ventas:8000` | URL de la API dentro de Docker |
| `sd.timeout` | `3` | segundos que espera el POST o el GET |
| `sd.max_intentos` | `5` | reenvíos automáticos del cron |
| `sd.ruc_emisor` | `20123456789` | se usa si la compañía no tiene RUC de 11 dígitos |

Con país Perú, Odoo también genera su propia factura contable cuando la venta
tiene cliente (estado *Facturado*). Es contabilidad interna, no se envía a
SUNAT: la boleta la sigue emitiendo nuestro sistema.

## Camino feliz

1. Punto de venta → abrir sesión → agregar productos → cliente → Pago →
   Efectivo → Validar.
2. Punto de venta → Órdenes: columna **Estado SUNAT = Aceptada** y
   **Serie-Correlativo** (`B001-n`).
3. En la orden, pestaña **Boleta SUNAT**: clave, código HTTP 201, mensaje y el
   cuerpo enviado.
4. Logs: `docker compose logs -f odoo` (líneas `SD POST ...`) y
   `docker compose logs -f mock_sunat`.

## Demostración de fallos (sección 8 de la guía, 30 % de la nota)

Cambiar el modo del mock sin tocar código:

```powershell
$env:MOCK_MODO="timeout";   docker compose up -d mock_sunat   # SUNAT acepta pero tarda 15 s
$env:MOCK_MODO="error_503"; docker compose up -d mock_sunat   # SUNAT no disponible
$env:MOCK_MODO="normal";    docker compose up -d mock_sunat   # restaurar
```

| Escenario | Cómo provocarlo | Qué se ve |
|---|---|---|
| Boleta duplicada | Orden aceptada → pestaña Boleta SUNAT → **Probar idempotencia** | HTTP 200, mismo `B001-n`, "NO se emitió otra boleta". El mock no registra una boleta nueva. |
| **SUNAT acepta pero tarda** | Modo `timeout` y vender | El cajero espera unos 3 s y la orden queda **Pendiente** ("resultado DESCONOCIDO"). **Consultar estado** (o el cron) → **Aceptada** con el correlativo ya reservado. Cero duplicados. |
| SUNAT devuelve 503 | Modo `error_503` y vender | **Error de envío** (503). Al minuto el cron reenvía con la misma clave → Pendiente. Restaurar `normal` → el cron la deja Aceptada sola. |
| Facturación caída | `docker compose stop facturacion` y vender | 503 inmediato, **Error de envío**, el POS no se cuelga. `docker compose start facturacion` → el cron la completa. |
| Clave repetida con otro monto | **Probar conflicto 409** | HTTP 409 `CLAVE_IDEMPOTENCIA_EN_CONFLICTO`. |

El segundo escenario es el que demuestra la necesidad de idempotencia: hay que
mostrarlo con calma. El cron corre cada minuto. Para no esperar, usar
**Consultar estado** en la orden.

## Pruebas automáticas del módulo

```powershell
docker compose exec odoo odoo -d prueba_sd -i pos_sunat_bridge --test-enable --test-tags /pos_sunat_bridge --stop-after-init --db_host db -r odoo -w odoo --http-port 8070 --without-demo=all
```

Resultado esperado: `0 failed, 0 error(s) of 13 tests`. Para borrar la base de
prueba: `docker compose exec db dropdb -U odoo prueba_sd`.

## POS web (segundo cliente)

http://localhost:8080: catálogo, carrito, DNI opcional y **Cobrar y emitir
boleta**. Cada venta muestra su clave `WEB-...`, el estado, el correlativo y los
botones Consultar, Reintentar, Probar idempotencia y Probar 409. Abajo está el
registro de cada petición HTTP.

- La clave se genera una vez por venta y se guarda en el navegador **antes**
  de enviar. Si la página se recarga a mitad del envío, la venta se retoma con
  la misma clave.
- Timeout → consulta con GET. 503 o sin red → reintenta con la misma clave
  (esperas de 2, 4, 8, 15 y 30 s). 404 en la consulta → es seguro reenviar.

## Argumentos para la defensa

- **La clave es natural y se congela con el cuerpo.** Sale de la referencia que
  el POS ya genera, se asigna una vez y cada reintento manda exactamente lo
  mismo. Sobrevive a reinicios de Odoo porque está guardada en la orden.
- **Después de un timeout se consulta, no se reenvía.** Un timeout significa
  desconocimiento, no fallo. Reintentar un POST a ciegas da *at-least-once*;
  clave + consulta da un efecto *exactly-once* observable desde el cliente.
- **El acoplamiento tiene un costo visible.** El envío ocurre al validar el pago
  (el cajero espera hasta 3 s). El cron cada minuto convierte un fallo
  bloqueante en consistencia eventual. Odoo no depende de `ventas` en el
  compose: vende aunque el backend esté caído.
- **Desacoplamiento demostrable.** Odoo y el POS web, dos clientes totalmente
  distintos, consumen el mismo contrato sin que el backend cambie una línea.
- **Probado contra Odoo real.** El fallo de `sd_estado=false` en Odoo 18 no se
  ve leyendo el código: apareció al vender desde el POS.
