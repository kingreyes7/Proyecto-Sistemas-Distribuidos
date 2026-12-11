from . import models

# Parametros de sistema que el modulo crea si todavia no existen.
# Se editan en Ajustes > Tecnico > Parametros del sistema.
PARAMETROS_POR_DEFECTO = {
    'sd.ventas_url': 'http://ventas:8000',   # nombre del servicio en docker-compose
    'sd.timeout': '3',                       # segundos de espera del POST/GET
    'sd.max_intentos': '5',                  # reenvios automaticos del cron
    'sd.ruc_emisor': '20123456789',          # se usa si la compania no tiene RUC de 11 digitos
}


def post_init_hook(env):
    icp = env['ir.config_parameter'].sudo()
    for clave, valor in PARAMETROS_POR_DEFECTO.items():
        if not icp.get_param(clave):
            icp.set_param(clave, valor)

    # Las ventas que ya existian antes de instalar el modulo no se envian
    # solas: quedan como "No aplica" (se pueden enviar a mano si se desea).
    env.cr.execute(
        """UPDATE pos_order
              SET sd_estado = 'no_aplica',
                  sd_mensaje = 'Venta anterior a la instalacion del modulo: no se envia automaticamente.'
            WHERE sd_estado = 'nuevo'"""
    )
