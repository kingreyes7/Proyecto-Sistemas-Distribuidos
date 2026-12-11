import json
import logging
import uuid
from decimal import ROUND_HALF_UP, Decimal
from urllib.parse import quote

import requests

from odoo import api, fields, models

_logger = logging.getLogger(__name__)

ESTADOS = [
    ('nuevo', 'No enviado'),
    ('pendiente', 'Pendiente de confirmación'),
    ('aceptada', 'Aceptada'),
    ('rechazada', 'Rechazada'),
    ('error', 'Error de envío'),
    ('no_aplica', 'No aplica'),
]

# "estado" del contrato REST (CONTRATO.md) -> estado local de Odoo
ESTADO_API = {
    'ACEPTADA': 'aceptada',
    'RECHAZADA': 'rechazada',
    'PENDIENTE': 'pendiente',
}

ESTADOS_PAGADOS = ('paid', 'done', 'invoiced')


class DatosNoEnviables(Exception):
    """La venta no se puede expresar con el contrato; no se llega a enviar."""


class PosOrder(models.Model):
    _inherit = 'pos.order'

    sd_estado = fields.Selection(
        ESTADOS, string='Estado SUNAT', default='nuevo',
        copy=False, index=True, readonly=True)
    sd_op_id = fields.Char(
        'Clave de idempotencia', copy=False, index=True, readonly=True,
        help='Se asigna una sola vez y se reutiliza en todos los reintentos.')
    sd_serie_corr = fields.Char('Serie-Correlativo', copy=False, readonly=True)
    sd_cdr = fields.Char('CDR', copy=False, readonly=True)
    sd_mensaje = fields.Text('Último mensaje', copy=False, readonly=True)
    sd_intentos = fields.Integer('Intentos de envío', default=0, copy=False, readonly=True)
    sd_http_status = fields.Integer('Último código HTTP', copy=False, readonly=True)
    sd_ultimo_intento = fields.Datetime('Última comunicación', copy=False, readonly=True)
    sd_payload = fields.Text(
        'Cuerpo congelado', copy=False, readonly=True,
        help='JSON enviado en el primer intento. Los reintentos mandan '
             'exactamente este cuerpo con la misma clave.')

    # ------------------------------------------------------------ configuracion
    def _sd_param(self, clave, defecto):
        return self.env['ir.config_parameter'].sudo().get_param(clave, defecto)

    def _sd_base_url(self):
        return (self._sd_param('sd.ventas_url', 'http://ventas:8000') or '').strip().rstrip('/')

    def _sd_timeout(self):
        try:
            return float(self._sd_param('sd.timeout', '3'))
        except (TypeError, ValueError):
            return 3.0

    def _sd_max_intentos(self):
        try:
            return int(self._sd_param('sd.max_intentos', '5'))
        except (TypeError, ValueError):
            return 5

    # ------------------------------------------------------------- utilidades
    @staticmethod
    def _sd_centimos(monto):
        """Soles -> centimos enteros (redondeo comercial)."""
        return int(Decimal(str(monto or 0)).scaleb(2).quantize(Decimal('1'), rounding=ROUND_HALF_UP))

    @staticmethod
    def _sd_digitos(texto):
        return ''.join(c for c in (texto or '') if c.isdigit())

    @staticmethod
    def _sd_json(respuesta):
        try:
            datos = respuesta.json()
        except ValueError:
            return {}
        return datos if isinstance(datos, dict) else {}

    def _sd_texto_error(self, respuesta):
        """Resume el formato de error del contrato: {"error": {codigo, mensaje, detalles}}."""
        err = self._sd_json(respuesta).get('error')
        if not isinstance(err, dict):
            return (respuesta.text or '')[:300]
        texto = '%s: %s' % (err.get('codigo', '?'), err.get('mensaje', ''))
        detalles = err.get('detalles') or []
        if detalles:
            texto += ' (%s)' % '; '.join(
                '%s: %s' % (d.get('campo'), d.get('mensaje')) for d in detalles if isinstance(d, dict))
        return texto

    def _sd_generar_clave(self):
        """Clave natural: la referencia que el POS ya genera (Order 00001-001-0001),
        con el UUID de la base como prefijo para que no choque con otros clientes
        (POS web) ni con una base de Odoo recreada que reinicia la numeracion."""
        base = (self._sd_param('database.uuid', '') or '')[:8] or self.env.cr.dbname
        ref = self.pos_reference.split()[-1] if self.pos_reference else str(uuid.uuid4())
        return 'ODOO-%s-%s' % (base, ref)

    def _sd_ruc_emisor(self):
        ruc = self._sd_digitos(self.company_id.vat)
        if len(ruc) != 11:
            ruc = self._sd_digitos(self._sd_param('sd.ruc_emisor', '20123456789'))
        return ruc

    def _sd_doc_cliente(self):
        # DNI (8 digitos) o RUC (11); "00000000" = cliente varios
        return self._sd_digitos(self.partner_id.vat) or '00000000'

    def _sd_construir_payload(self):
        """Cuerpo EXACTO de CONTRATO.md. Ventas rechaza campos extra
        (extra="forbid"): la clave NO va en el cuerpo, solo en la cabecera."""
        self.ensure_one()
        items = []
        for linea in self.lines:
            # importe final de la linea: con IGV y con descuento aplicado
            importe = self._sd_centimos(linea.price_subtotal_incl)
            if importe == 0:
                continue  # regalos: el contrato exige precio > 0
            nombre = (linea.full_product_name or linea.product_id.display_name or 'Producto').strip()
            if importe < 0 or linea.qty <= 0:
                raise DatosNoEnviables(
                    'la línea "%s" es negativa (descuento global o devolución); '
                    'el contrato solo admite importes positivos' % nombre)
            codigo = (linea.product_id.default_code or str(linea.product_id.id)).strip()
            if float(linea.qty).is_integer() and importe % int(linea.qty) == 0:
                cantidad, precio = int(linea.qty), importe // int(linea.qty)
            else:
                # kilos o precio unitario que no cae en centimos exactos:
                # una unidad por el importe de la linea, para que cuadre al centimo
                cantidad, precio = 1, importe
                nombre = '%s (x %g)' % (nombre, linea.qty)
            items.append({
                'codigo': codigo,
                'descripcion': nombre,
                'cantidad': cantidad,
                'precio_unitario_centimos': precio,
            })
        if not items:
            raise DatosNoEnviables('la venta no tiene líneas con importe positivo')
        total = sum(i['cantidad'] * i['precio_unitario_centimos'] for i in items)
        if total != self._sd_centimos(self.amount_total):
            _logger.warning('SD %s: suma de lineas %s != total de Odoo %s; se envia la suma',
                            self.pos_reference, total, self._sd_centimos(self.amount_total))
        return {
            'ruc_emisor': self._sd_ruc_emisor(),
            'cliente_num_doc': self._sd_doc_cliente(),
            'items': items,
            'total_centimos': total,
        }

    def _sd_aplicar(self, datos, status, origen):
        """Traduce una respuesta 200/201/202 del contrato al estado local."""
        self.ensure_one()
        estado_api = datos.get('estado')
        vals = {
            'sd_estado': ESTADO_API.get(estado_api, 'error'),
            'sd_http_status': status,
            'sd_ultimo_intento': fields.Datetime.now(),
        }
        if datos.get('serie') and datos.get('correlativo'):
            vals['sd_serie_corr'] = '%s-%s' % (datos['serie'], datos['correlativo'])
        if datos.get('cdr'):
            vals['sd_cdr'] = datos['cdr']
        nota = {
            201: ' (boleta nueva)',
            200: ' (respuesta guardada: NO se emitió otra boleta)' if origen == 'POST' else '',
            202: ' (aceptada para proceso, falta confirmación)',
        }.get(status, '')
        vals['sd_mensaje'] = '%s %s · %s%s · %s' % (
            origen, status, estado_api or 'SIN ESTADO', nota, datos.get('mensaje') or '')
        self.write(vals)
        _logger.info('SD %s %s -> HTTP %s %s %s', origen, self.sd_op_id, status,
                     estado_api, vals.get('sd_serie_corr', ''))

    def _sd_http_post(self, payload):
        """Un solo POST. Devuelve (respuesta, None) o (None, excepcion)."""
        try:
            respuesta = requests.post(
                self._sd_base_url() + '/api/v1/boletas',
                json=payload,
                headers={'Idempotency-Key': self.sd_op_id},
                timeout=self._sd_timeout(),
            )
            return respuesta, None
        except requests.RequestException as exc:
            return None, exc

    # ------------------------------------------------------------------ envio
    def _sd_post(self):
        self.ensure_one()
        if self.state not in ESTADOS_PAGADOS:
            self.sd_mensaje = 'La venta aún no está pagada: no se envía.'
            return
        if self.amount_total <= 0:
            self.write({
                'sd_estado': 'no_aplica',
                'sd_mensaje': 'Devolución o venta sin monto: no se emite boleta '
                              '(correspondería una nota de crédito).',
            })
            return

        # 1) La clave se asigna UNA sola vez y se reusa en todos los reintentos.
        if not self.sd_op_id:
            self.sd_op_id = self._sd_generar_clave()

        # 2) El cuerpo se congela junto con la clave: cada reintento manda
        #    EXACTAMENTE lo mismo. Si cambiara (otro cliente, otro precio),
        #    Facturacion veria otro hash y Ventas responderia 409.
        if not self.sd_payload:
            try:
                payload = self._sd_construir_payload()
            except DatosNoEnviables as exc:
                self.write({'sd_estado': 'rechazada', 'sd_http_status': 0,
                            'sd_mensaje': 'No se envió: %s.' % exc})
                return
            self.sd_payload = json.dumps(payload, ensure_ascii=False, sort_keys=True)

        self.sd_intentos += 1
        respuesta, exc = self._sd_http_post(json.loads(self.sd_payload))
        ahora = fields.Datetime.now()

        if isinstance(exc, requests.Timeout):
            # NO sabemos si se registro. Queda pendiente para CONSULTAR (GET),
            # nunca para reenviar a ciegas.
            self.write({
                'sd_estado': 'pendiente', 'sd_http_status': 0, 'sd_ultimo_intento': ahora,
                'sd_mensaje': 'POST sin respuesta en %ss (timeout): resultado DESCONOCIDO. '
                              'Se consultará con GET; no se reenvía a ciegas.' % self._sd_timeout(),
            })
            _logger.warning('SD POST %s -> TIMEOUT, queda pendiente de consulta', self.sd_op_id)
            return
        if exc is not None:
            self.write({
                'sd_estado': 'error', 'sd_http_status': 0, 'sd_ultimo_intento': ahora,
                'sd_mensaje': 'Sin conexión con Ventas (%s): %s' % (self._sd_base_url(), exc),
            })
            _logger.warning('SD POST %s -> error de red: %s', self.sd_op_id, exc)
            return

        status = respuesta.status_code
        if status in (200, 201, 202):
            self._sd_aplicar(self._sd_json(respuesta), status, 'POST')
            return

        error = self._sd_texto_error(respuesta)
        vals = {'sd_http_status': status, 'sd_ultimo_intento': ahora}
        if status in (400, 422):
            # Validacion: Ventas no registro nada. Se descongela el cuerpo para
            # que, corregidos los datos, el reenvio use datos nuevos.
            vals.update(sd_estado='rechazada', sd_payload=False,
                        sd_mensaje='POST %s · datos rechazados por Ventas · %s' % (status, error))
        elif status == 409:
            vals.update(sd_estado='rechazada',
                        sd_mensaje='POST 409 · la clave ya se usó con otro contenido; '
                                   'no se reintenta · %s' % error)
        elif status == 503:
            vals.update(sd_estado='error',
                        sd_mensaje='POST 503 · %s · el cron reintentará con la MISMA clave.' % error)
        else:
            vals.update(sd_estado='error', sd_mensaje='POST %s · %s' % (status, error))
        self.write(vals)
        _logger.warning('SD POST %s -> HTTP %s %s', self.sd_op_id, status, error)

    def sd_enviar(self):
        """Boton "Enviar a SUNAT" y envio automatico."""
        for order in self:
            if order.sd_estado == 'aceptada':
                continue  # ya emitida: no se reenvia nunca
            if order.sd_estado == 'pendiente':
                order.sd_consultar()  # despues de un timeout se consulta, no se reenvia
                continue
            order._sd_post()
        return True

    def sd_consultar(self):
        """Pregunta el estado SIN reenviar. Es la accion correcta tras un timeout."""
        for order in self:
            if not order.sd_op_id:
                order.sd_mensaje = 'Todavía no se envió: no hay clave que consultar.'
                continue
            url = '%s/api/v1/boletas/%s' % (order._sd_base_url(), quote(order.sd_op_id, safe=''))
            ahora = fields.Datetime.now()
            try:
                respuesta = requests.get(url, timeout=order._sd_timeout())
            except requests.RequestException as exc:
                order.write({'sd_http_status': 0, 'sd_ultimo_intento': ahora,
                             'sd_mensaje': 'GET falló (%s); se volverá a consultar.' % exc.__class__.__name__})
                continue
            if respuesta.status_code == 200:
                order._sd_aplicar(order._sd_json(respuesta), 200, 'GET')
            elif respuesta.status_code == 404:
                if order.sd_estado == 'aceptada':
                    order.write({'sd_http_status': 404, 'sd_ultimo_intento': ahora,
                                 'sd_mensaje': 'GET 404: Ventas no conoce esta clave (¿se borró la base '
                                               'de Facturación?). Se conserva el estado local.'})
                else:
                    # El backend nunca la recibio: ahora SI es seguro reenviar.
                    order.write({'sd_estado': 'nuevo', 'sd_http_status': 404, 'sd_ultimo_intento': ahora,
                                 'sd_mensaje': 'GET 404 · el backend nunca registró la operación: '
                                               'es seguro reenviar con la misma clave.'})
            else:
                order.write({'sd_http_status': respuesta.status_code, 'sd_ultimo_intento': ahora,
                             'sd_mensaje': 'GET %s · %s · se volverá a consultar.' % (
                                 respuesta.status_code, order._sd_texto_error(respuesta))})
        return True

    # ------------------------------------------------- botones de demostracion
    def sd_probar_idempotencia(self):
        """DEMO: reenvia la MISMA clave con el MISMO cuerpo.
        Esperado: HTTP 200 y el mismo correlativo. No cambia el estado."""
        for order in self.filtered(lambda o: o._sd_puede_probar()):
            respuesta, exc = order._sd_http_post(json.loads(order.sd_payload))
            order._sd_registrar_prueba('Prueba idempotencia (misma clave, mismo cuerpo)', respuesta, exc)
        return True

    def sd_probar_conflicto(self):
        """DEMO: la MISMA clave con OTRO cuerpo (1 centimo mas por unidad).
        Esperado: HTTP 409. No cambia el estado."""
        for order in self.filtered(lambda o: o._sd_puede_probar()):
            payload = json.loads(order.sd_payload)
            payload['items'][0]['precio_unitario_centimos'] += 1
            payload['total_centimos'] += payload['items'][0]['cantidad']
            respuesta, exc = order._sd_http_post(payload)
            order._sd_registrar_prueba('Prueba conflicto (misma clave, monto distinto)', respuesta, exc)
        return True

    def _sd_puede_probar(self):
        if self.sd_op_id and self.sd_payload:
            return True
        self.sd_mensaje = 'Primero envíe la boleta: todavía no hay clave ni cuerpo congelado.'
        return False

    def _sd_registrar_prueba(self, titulo, respuesta, exc):
        if exc is not None:
            status, texto = 0, '%s → sin respuesta (%s)' % (titulo, exc.__class__.__name__)
        else:
            status = respuesta.status_code
            if status in (200, 201, 202):
                d = self._sd_json(respuesta)
                texto = '%s → HTTP %s · %s · %s-%s' % (
                    titulo, status, d.get('estado'), d.get('serie'), d.get('correlativo'))
                if status == 200:
                    texto += ' · respuesta guardada: NO se emitió otra boleta'
            else:
                texto = '%s → HTTP %s · %s' % (titulo, status, self._sd_texto_error(respuesta))
        self.write({'sd_http_status': status, 'sd_mensaje': texto,
                    'sd_ultimo_intento': fields.Datetime.now()})
        _logger.info('SD %s %s', self.sd_op_id, texto)

    # ------------------------------------------------------------ disparadores
    @api.model
    def sync_from_ui(self, orders):
        """Odoo 18: el POS lo llama al validar el pago."""
        # El POS de Odoo 18 manda TODOS los campos de pos.order, incluidos los
        # nuestros en false (sd_estado=False). Si se dejan pasar, la orden se
        # crea sin estado y nunca se envia. Los campos sd_* solo los escribe
        # este modulo.
        for order in orders:
            if isinstance(order, dict):
                for campo in [k for k in order if k.startswith('sd_')]:
                    order.pop(campo)
        res = super().sync_from_ui(orders)
        ids = [o.get('id') for o in (res or {}).get('pos.order', [])
               if isinstance(o, dict) and o.get('id')]
        if ids:
            # Solo las ventas recien sincronizadas; el atraso lo procesa el cron.
            nuevas = self.browse(ids).filtered(
                lambda o: o.sd_estado in (False, 'nuevo') and o.state in ESTADOS_PAGADOS)
            for order in nuevas:
                order._sd_seguro(order.sd_enviar)
        return res

    @api.model
    def _sd_cron(self):
        """Red de seguridad: consulta las pendientes y reintenta las fallidas."""
        pendientes = self.search([('sd_estado', '=', 'pendiente')], limit=50, order='id')
        reintentar = self.search([
            '|', ('sd_estado', '=', False), ('sd_estado', 'in', ('nuevo', 'error')),
            ('state', 'in', ESTADOS_PAGADOS),
            ('sd_intentos', '<', self._sd_max_intentos()),
        ], limit=50, order='id')
        for order in pendientes:
            order._sd_seguro(order.sd_consultar)
        for order in reintentar:
            order._sd_seguro(order.sd_enviar)
        if pendientes or reintentar:
            _logger.info('SD cron: %s consultadas, %s reenviadas', len(pendientes), len(reintentar))

    def _sd_seguro(self, metodo):
        """Ejecuta el envio/consulta sin romper la venta ni el lote del cron."""
        try:
            with self.env.cr.savepoint():
                metodo()
        except Exception:
            _logger.exception('SD: fallo inesperado con %s; se reintentará en el cron',
                              self.pos_reference)
