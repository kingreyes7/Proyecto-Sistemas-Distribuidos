"""Pruebas del puente POS -> Ventas con la API simulada (sin red).

Ejecutar (con el contenedor de Odoo levantado):
  docker compose exec odoo odoo -d prueba_sd -i pos_sunat_bridge --test-enable \
      --test-tags /pos_sunat_bridge --stop-after-init --db_host db -r odoo -w odoo --http-port 8070
"""
import json
from unittest.mock import patch

import requests

from odoo.tests import tagged

from odoo.addons.point_of_sale.tests.common import TestPoSCommon

REQUESTS = 'odoo.addons.pos_sunat_bridge.models.pos_order.requests'


class Respuesta:
    """Respuesta HTTP falsa con la forma de requests.Response."""

    def __init__(self, status, datos=None):
        self.status_code = status
        self._datos = datos
        self.text = json.dumps(datos) if datos is not None else ''

    def json(self):
        if self._datos is None:
            raise ValueError('sin cuerpo JSON')
        return self._datos


def boleta(estado='ACEPTADA', correlativo=7, status=201):
    aceptada = estado == 'ACEPTADA'
    return Respuesta(status, {
        'op_id': 'x', 'estado': estado,
        'serie': 'B001' if aceptada else None,
        'correlativo': correlativo if aceptada else None,
        'mensaje': 'Boleta emitida correctamente' if aceptada else 'Sin confirmar',
        'cdr': 'CDR-SIMULADO' if aceptada else None, 'total_centimos': 1300,
    })


def error(status, codigo):
    return Respuesta(status, {'error': {'codigo': codigo, 'mensaje': 'detalle'}})


@tagged('post_install', '-at_install')
class TestPosSunatBridge(TestPoSCommon):

    def setUp(self):
        super().setUp()
        self.config = self.basic_config
        self.cafe = self.create_product('Cafe americano', self.categ_basic, 6.50)
        self.galleta = self.create_product('Galleta de avena', self.categ_basic, 3.33)
        self.cliente = self.env['res.partner'].create({'name': 'Cliente DNI', 'vat': '45879632'})
        self.env['ir.config_parameter'].sudo().set_param('sd.ventas_url', 'http://ventas-prueba:8000')
        self.open_new_session()

    # ----------------------------------------------------------------- ayudas
    def vender(self, lineas, post):
        """Sincroniza una venta pagada tal como lo hace el POS de Odoo 18,
        que manda tambien nuestros campos en false."""
        datos = self.create_ui_order_data(lineas, customer=self.cliente)
        datos.update(state='paid', sd_estado=False, sd_intentos=0, sd_op_id=False)
        with patch(REQUESTS + '.post', side_effect=post) as mock_post:
            res = self.env['pos.order'].sync_from_ui([datos])
        return self.env['pos.order'].browse(res['pos.order'][0]['id']), mock_post

    def cron(self, post=None, get=None):
        with patch(REQUESTS + '.post', side_effect=post) as mock_post, \
                patch(REQUESTS + '.get', side_effect=get) as mock_get:
            self.env['pos.order']._sd_cron()
        return mock_post, mock_get

    # ----------------------------------------------------------------- pruebas
    def test_venta_pagada_se_envia_con_el_contrato_exacto(self):
        order, post = self.vender([(self.cafe, 2)], [boleta()])

        self.assertEqual(order.sd_estado, 'aceptada')
        self.assertEqual(order.sd_serie_corr, 'B001-7')
        self.assertEqual(order.sd_http_status, 201)
        args = post.call_args
        self.assertTrue(args.args[0].endswith('/api/v1/boletas'))
        self.assertEqual(args.kwargs['headers'], {'Idempotency-Key': order.sd_op_id})
        # Ventas tiene extra="forbid": solo estos cuatro campos, sin la clave
        self.assertEqual(args.kwargs['json'], {
            'ruc_emisor': args.kwargs['json']['ruc_emisor'],
            'cliente_num_doc': '45879632',
            'items': [{'codigo': str(self.cafe.id), 'descripcion': 'Cafe americano',
                       'cantidad': 2, 'precio_unitario_centimos': 650}],
            'total_centimos': 1300,
        })
        self.assertEqual(len(args.kwargs['json']['ruc_emisor']), 11)

    def test_clave_natural_estable(self):
        order, _post = self.vender([(self.cafe, 1)], [boleta()])
        self.assertTrue(order.sd_op_id.startswith('ODOO-'))
        self.assertTrue(order.sd_op_id.endswith(order.pos_reference.split()[-1]))

    def test_importes_cuadran_al_centimo(self):
        order, _post = self.vender([(self.cafe, 2), (self.galleta, 3)], [boleta()])
        galleta = order.lines.filtered(lambda l: l.product_id == self.galleta)

        # Como lo guarda el POS con 10 % de descuento: 3 x 3.33 x 0.9 = 8.99,
        # que no se divide exacto entre 3 -> una unidad por el importe de la linea
        galleta.write({'discount': 10.0, 'price_subtotal_incl': 8.99})
        cuerpo = order._sd_construir_payload()
        self.assertEqual(cuerpo['items'][1]['cantidad'], 1)
        self.assertEqual(cuerpo['items'][1]['precio_unitario_centimos'], 899)
        self.assertIn('(x 3)', cuerpo['items'][1]['descripcion'])
        self.assertEqual(cuerpo['total_centimos'], 2199)

        # Cantidad fraccionaria (kilos): 1.5 x 3.33 = 5.00
        galleta.write({'qty': 1.5, 'discount': 0.0, 'price_subtotal_incl': 5.0})
        cuerpo = order._sd_construir_payload()
        self.assertEqual(cuerpo['items'][1]['cantidad'], 1)
        self.assertEqual(cuerpo['items'][1]['precio_unitario_centimos'], 500)
        self.assertIn('(x 1.5)', cuerpo['items'][1]['descripcion'])

        # El total siempre es la suma exacta que valida Ventas
        self.assertEqual(cuerpo['total_centimos'],
                         sum(i['cantidad'] * i['precio_unitario_centimos'] for i in cuerpo['items']))

    def test_timeout_queda_pendiente_y_se_consulta_sin_reenviar(self):
        order, _post = self.vender([(self.cafe, 1)], requests.Timeout('lento'))
        self.assertEqual(order.sd_estado, 'pendiente')
        self.assertIn('DESCONOCIDO', order.sd_mensaje)

        post, get = self.cron(get=[boleta(status=200)])
        post.assert_not_called()  # nunca se reenvia a ciegas
        self.assertIn(order.sd_op_id.replace(' ', '%20'), get.call_args.args[0])
        self.assertEqual(order.sd_estado, 'aceptada')
        self.assertEqual(order.sd_intentos, 1)

    def test_503_y_reintento_con_misma_clave_y_mismo_cuerpo(self):
        order, post1 = self.vender([(self.cafe, 1)], [error(503, 'FACTURACION_NO_DISPONIBLE')])
        self.assertEqual(order.sd_estado, 'error')

        post2, _get = self.cron(post=[boleta()])
        self.assertEqual(order.sd_estado, 'aceptada')
        self.assertEqual(order.sd_intentos, 2)
        self.assertEqual(post1.call_args.kwargs['headers'], post2.call_args.kwargs['headers'])
        self.assertEqual(post1.call_args.kwargs['json'], post2.call_args.kwargs['json'])

    def test_sin_conexion_queda_en_error(self):
        order, _post = self.vender([(self.cafe, 1)], requests.ConnectionError('caido'))
        self.assertEqual(order.sd_estado, 'error')
        self.assertIn('Sin conexión', order.sd_mensaje)

    def test_202_pendiente_y_get_404_permite_reenviar(self):
        order, _post = self.vender([(self.cafe, 1)], [boleta('PENDIENTE', status=202)])
        self.assertEqual(order.sd_estado, 'pendiente')
        self.cron(get=[error(404, 'BOLETA_NO_ENCONTRADA')])
        self.assertEqual(order.sd_estado, 'nuevo')

    def test_rechazo_de_sunat(self):
        order, _post = self.vender([(self.cafe, 1)], [boleta('RECHAZADA', status=201)])
        self.assertEqual(order.sd_estado, 'rechazada')
        self.assertFalse(order.sd_serie_corr)

    def test_409_no_se_reintenta(self):
        order, _post = self.vender([(self.cafe, 1)], [error(409, 'CLAVE_IDEMPOTENCIA_EN_CONFLICTO')])
        self.assertEqual(order.sd_estado, 'rechazada')
        post, _get = self.cron()
        post.assert_not_called()

    def test_422_descongela_el_cuerpo(self):
        order, _post = self.vender([(self.cafe, 1)], [error(422, 'DATOS_INVALIDOS')])
        self.assertEqual(order.sd_estado, 'rechazada')
        self.assertFalse(order.sd_payload)

    def test_aceptada_no_se_reenvia(self):
        order, _post = self.vender([(self.cafe, 1)], [boleta()])
        with patch(REQUESTS + '.post') as post:
            order.sd_enviar()
        post.assert_not_called()

    def test_botones_de_prueba_no_cambian_el_estado(self):
        order, post1 = self.vender([(self.cafe, 2)], [boleta()])
        with patch(REQUESTS + '.post', side_effect=[boleta(status=200)]) as post:
            order.sd_probar_idempotencia()
        self.assertEqual(post.call_args.kwargs['json'], post1.call_args.kwargs['json'])
        self.assertIn('NO se emitió otra boleta', order.sd_mensaje)

        with patch(REQUESTS + '.post', side_effect=[error(409, 'CLAVE_IDEMPOTENCIA_EN_CONFLICTO')]) as post:
            order.sd_probar_conflicto()
        enviado = post.call_args.kwargs['json']
        self.assertEqual(enviado['total_centimos'], 1302)
        self.assertEqual(post.call_args.kwargs['headers'], {'Idempotency-Key': order.sd_op_id})
        self.assertEqual(order.sd_http_status, 409)
        self.assertEqual(order.sd_estado, 'aceptada')

    def test_devolucion_no_aplica(self):
        order, post = self.vender([(self.cafe, -1)], [])
        post.assert_not_called()
        self.assertEqual(order.sd_estado, 'no_aplica')
