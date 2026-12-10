import hashlib
import json
import os
import sqlite3
import threading
from datetime import datetime, timezone

RUTA = os.environ.get("SQLITE_PATH", "facturacion_local.db")
_local = threading.local()


def _conn():
    c = getattr(_local, "c", None)
    if c is None:
        c = sqlite3.connect(RUTA, isolation_level=None)  # control manual de transacciones
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        _local.c = c
    return c


def inicializar():
    _conn().executescript(
        """
    CREATE TABLE IF NOT EXISTS operaciones(
      operation_id   TEXT PRIMARY KEY,
      contenido_hash TEXT NOT NULL,
      cuerpo         TEXT NOT NULL,
      estado         TEXT NOT NULL,
      serie          TEXT,
      correlativo    INTEGER,
      mensaje        TEXT,
      cdr            TEXT,
      total_centimos INTEGER NOT NULL,
      creada_en      TEXT NOT NULL,
      actualizada_en TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS correlativos(
      serie TEXT PRIMARY KEY,
      siguiente INTEGER NOT NULL);
    """
    )


def _ahora():
    return datetime.now(timezone.utc).isoformat()


def hash_contenido(cuerpo: dict) -> str:
    canonico = json.dumps(cuerpo, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canonico.encode("utf-8")).hexdigest()


def obtener(op_id: str):
    return _conn().execute(
        "SELECT * FROM operaciones WHERE operation_id=?", (op_id,)
    ).fetchone()


def reclamar(op_id: str, h: str, cuerpo: dict, total: int) -> bool:
    """Inserta la fila PENDIENTE. True = esta llamada es la duena de la operacion."""
    c = _conn()
    cur = c.execute(
        """INSERT OR IGNORE INTO operaciones
           (operation_id, contenido_hash, cuerpo, estado, total_centimos,
            creada_en, actualizada_en)
           VALUES (?, ?, ?, 'PENDIENTE', ?, ?, ?)""",
        (op_id, h, json.dumps(cuerpo, ensure_ascii=False), total, _ahora(), _ahora()),
    )
    return cur.rowcount == 1


def liberar(op_id: str):
    """Marca la operacion como PENDIENTE cuando SUNAT no esta disponible,
    ya que la operacion podria haber sido recibida."""
    _conn().execute(
        "UPDATE operaciones SET estado='PENDIENTE', actualizada_en=? WHERE operation_id=?",
        (_ahora(), op_id)
    )


def guardar_resultado(op_id, estado, mensaje, cdr):
    _conn().execute(
        """UPDATE operaciones SET estado=?, mensaje=?, cdr=?, actualizada_en=?
           WHERE operation_id=?""",
        (estado, mensaje, cdr, _ahora(), op_id),
    )


def _reservar_correlativo(c, serie: str) -> int:
    c.execute(
        "INSERT OR IGNORE INTO correlativos(serie, siguiente) VALUES (?, 1)",
        (serie,),
    )
    fila = c.execute(
        "SELECT siguiente FROM correlativos WHERE serie=?", (serie,)
    ).fetchone()
    valor = fila["siguiente"]
    c.execute(
        "UPDATE correlativos SET siguiente=? WHERE serie=?", (valor + 1, serie)
    )
    return valor


def asignar_correlativo(serie: str) -> int:
    """Reserva el siguiente correlativo de forma atomica (sin carreras)."""
    c = _conn()
    c.execute("BEGIN IMMEDIATE")
    try:
        valor = _reservar_correlativo(c, serie)
        c.execute("COMMIT")
        return valor
    except Exception:
        c.execute("ROLLBACK")
        raise


def asegurar_numero(op_id: str, serie: str):
    """Asigna serie y correlativo a la operacion una sola vez, antes de enviarla
    a SUNAT, para que todo reintento use el mismo numero de comprobante."""
    c = _conn()
    c.execute("BEGIN IMMEDIATE")
    try:
        fila = c.execute(
            "SELECT correlativo FROM operaciones WHERE operation_id=?", (op_id,)
        ).fetchone()
        if fila is not None and fila["correlativo"] is None:
            valor = _reservar_correlativo(c, serie)
            c.execute(
                """UPDATE operaciones SET serie=?, correlativo=?, actualizada_en=?
                   WHERE operation_id=?""",
                (serie, valor, _ahora(), op_id),
            )
        c.execute("COMMIT")
    except Exception:
        c.execute("ROLLBACK")
        raise
    return obtener(op_id)
