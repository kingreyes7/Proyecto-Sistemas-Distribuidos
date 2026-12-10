"""Persistencia SQLite de comprobantes emitidos por Mock SUNAT."""

import json
import os
import sqlite3
from pathlib import Path
from typing import Any, Optional


class DatabaseSunat:
    def __init__(self, db_path: str):
        self.db_path = db_path
        self._inicializar()

    def _conectar(self) -> sqlite3.Connection:
        if self.db_path != ":memory:":
            ruta = Path(self.db_path)
            ruta.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path, timeout=15)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 15000")
        return conn

    def _inicializar(self) -> None:
        conn = self._conectar()
        try:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS comprobantes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    emisor_id TEXT NOT NULL,
                    serie TEXT NOT NULL,
                    numero INTEGER NOT NULL,
                    solicitud_json TEXT NOT NULL,
                    respuesta_json TEXT NOT NULL,
                    estado TEXT NOT NULL,
                    creado_en TEXT NOT NULL DEFAULT (datetime('now')),
                    actualizado_en TEXT NOT NULL DEFAULT (datetime('now')),
                    UNIQUE (emisor_id, serie, numero)
                )
                """
            )
            conn.commit()
        finally:
            conn.close()

    def registrar_o_recuperar(
        self,
        *,
        emisor_id: str,
        serie: str,
        numero: int,
        solicitud: dict[str, Any],
        respuesta: dict[str, Any],
    ) -> tuple[str, Optional[dict[str, Any]]]:
        """Registra atómicamente o recupera la respuesta de una solicitud idéntica.

        Retorna ("nuevo", respuesta), ("repetido", respuesta) o
        ("conflicto", None) si la identidad ya existe con otros datos.
        """
        solicitud_json = json.dumps(
            solicitud, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
        respuesta_json = json.dumps(
            respuesta, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )

        conn = self._conectar()
        try:
            conn.execute("BEGIN IMMEDIATE")
            existente = conn.execute(
                """SELECT solicitud_json, respuesta_json
                   FROM comprobantes
                   WHERE emisor_id = ? AND serie = ? AND numero = ?""",
                (emisor_id, serie, numero),
            ).fetchone()

            if existente:
                conn.commit()
                if existente["solicitud_json"] != solicitud_json:
                    return "conflicto", None
                return "repetido", json.loads(existente["respuesta_json"])

            conn.execute(
                """INSERT INTO comprobantes
                   (emisor_id, serie, numero, solicitud_json, respuesta_json, estado)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    emisor_id,
                    serie,
                    numero,
                    solicitud_json,
                    respuesta_json,
                    respuesta["payload"]["estado"],
                ),
            )
            conn.commit()
            return "nuevo", respuesta
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def recuperar(
        self, emisor_id: str, serie: str, numero: int
    ) -> Optional[dict[str, Any]]:
        conn = self._conectar()
        try:
            fila = conn.execute(
                """SELECT respuesta_json FROM comprobantes
                   WHERE emisor_id = ? AND serie = ? AND numero = ?""",
                (emisor_id, serie, numero),
            ).fetchone()
            return json.loads(fila["respuesta_json"]) if fila else None
        finally:
            conn.close()

    def contar(self) -> int:
        conn = self._conectar()
        try:
            fila = conn.execute("SELECT COUNT(*) AS cantidad FROM comprobantes").fetchone()
            return int(fila["cantidad"])
        finally:
            conn.close()
