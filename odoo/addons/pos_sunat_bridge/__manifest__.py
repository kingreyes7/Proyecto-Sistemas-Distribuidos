{
    'name': 'POS -> Puente SUNAT (Sistemas Distribuidos)',
    'version': '18.0.1.0.0',
    'summary': 'Envia las ventas del POS a la API REST de Ventas con '
               'Idempotency-Key, consulta tras timeout y reintenta por cron',
    'description': """
Cliente externo del sistema distribuido de boletas (Opcion A).

* Al validar una venta en el POS se envia POST /api/v1/boletas a Ventas.
* La clave de idempotencia es la referencia propia de Odoo (pos_reference)
  y se reutiliza en todos los reintentos junto con el MISMO cuerpo.
* Tras un timeout se CONSULTA (GET), nunca se reenvia a ciegas.
* Un cron cada minuto consulta las pendientes y reintenta las fallidas.
""",
    'category': 'Point of Sale',
    'author': 'Favinovech Calluche - Proyecto Sistemas Distribuidos',
    'depends': ['point_of_sale'],
    'external_dependencies': {'python': ['requests']},
    'data': [
        'data/cron.xml',
        'views/pos_order_views.xml',
    ],
    'post_init_hook': 'post_init_hook',
    'license': 'LGPL-3',
    'installable': True,
    'application': False,
}
