"""Migraciones ligeras e idempotentes del Panel Maestro.

Permite actualizar bases existentes (SQLite o MySQL) sin perder datos:
agrega columnas nuevas a panel_clientes y completa tokens faltantes.
"""
import secrets

from sqlalchemy import inspect, text

from app.extensions import db

COLUMNAS_CLIENTE = [
    ("control_token", "VARCHAR(128) NULL"),
    ("modo_sistema", "VARCHAR(20) NULL DEFAULT 'activo'"),
    ("mensaje_suspension", "VARCHAR(255) NULL"),
    ("ultimo_control_en", "DATETIME NULL"),
    ("ultimo_error_control", "VARCHAR(255) NULL"),
]


def asegurar_esquema_panel():
    try:
        existentes = {c["name"] for c in inspect(db.engine).get_columns("panel_clientes")}
    except Exception:  # noqa: BLE001
        return

    for nombre, definicion in COLUMNAS_CLIENTE:
        if nombre in existentes:
            continue
        try:
            db.session.execute(text(
                f"ALTER TABLE panel_clientes ADD COLUMN {nombre} {definicion}"
            ))
            db.session.commit()
        except Exception:  # noqa: BLE001
            db.session.rollback()

    try:
        from app.models import Cliente
        cambios = False
        for cliente in Cliente.query.all():
            if not cliente.control_token:
                cliente.control_token = secrets.token_urlsafe(32)
                cambios = True
            if not cliente.modo_sistema:
                cliente.modo_sistema = "activo"
                cambios = True
        if cambios:
            db.session.commit()
    except Exception:  # noqa: BLE001
        db.session.rollback()
