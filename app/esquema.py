"""
Ajustes de esquema que la app puede aplicar sola al arrancar.

Existe porque en produccion (Railway) el comando de inicio se configura en el
panel del servicio y puede quedar desactualizado respecto al repositorio: si el
codigo nuevo espera columnas que la base todavia no tiene, las pantallas fallan.
Estas funciones son idempotentes y NO borran datos.
"""
from sqlalchemy import inspect, text

from app.extensions import db

COLUMNAS_ASISTENCIA = {
    "employees": [
        ("pin_hash", "VARCHAR(255) NULL"),
        ("work_start", "TIME NULL"),
        ("work_end", "TIME NULL"),
        ("lunch_minutes", "INT NULL DEFAULT 60"),
        ("tolerance_minutes", "INT NULL DEFAULT 10"),
        ("work_days", "VARCHAR(20) NULL DEFAULT '1,2,3,4,5'"),
    ],
    "attendance": [
        ("source", "VARCHAR(20) NULL DEFAULT 'manual'"),
        ("edited_by", "INT NULL"),
        ("edited_at", "DATETIME NULL"),
        ("ip", "VARCHAR(45) NULL"),
    ],
}


def _columnas_existentes(tabla):
    try:
        return {c["name"] for c in inspect(db.engine).get_columns(tabla)}
    except Exception:  # noqa: BLE001
        return None


def asegurar_columnas_asistencia(log=print, crear_indice=True):
    """Agrega las columnas de asistencia que falten. Devuelve cuantas agrego."""
    agregadas = 0
    for tabla, columnas in COLUMNAS_ASISTENCIA.items():
        existentes = _columnas_existentes(tabla)
        if existentes is None:
            log(f"  ! tabla {tabla} no encontrada")
            continue
        for nombre, definicion in columnas:
            if nombre in existentes:
                continue
            try:
                db.session.execute(text(f"ALTER TABLE {tabla} ADD COLUMN {nombre} {definicion}"))
                db.session.commit()
                agregadas += 1
                log(f"  + {tabla}.{nombre}")
            except Exception as error:  # noqa: BLE001
                db.session.rollback()
                log(f"  ! {tabla}.{nombre}: {error}")

    # Valores por defecto para registros existentes
    try:
        db.session.execute(text(
            "UPDATE employees SET work_days = '1,2,3,4,5' "
            "WHERE work_days IS NULL OR work_days = ''"
        ))
        db.session.execute(text(
            "UPDATE attendance SET source = 'manual' WHERE source IS NULL OR source = ''"
        ))
        db.session.commit()
    except Exception as error:  # noqa: BLE001
        db.session.rollback()
        log(f"  ! valores por defecto: {error}")

    if crear_indice:
        crear_indice_unico(log)
    return agregadas


def crear_indice_unico(log=print):
    """Un solo registro de asistencia por empleado y dia."""
    try:
        indices = {i["name"] for i in inspect(db.engine).get_indexes("attendance")}
    except Exception:  # noqa: BLE001
        return
    if "uq_attendance_employee_date" in indices:
        return
    try:
        db.session.execute(text(
            "CREATE UNIQUE INDEX uq_attendance_employee_date "
            "ON attendance (employee_id, date)"
        ))
        db.session.commit()
        log("  + indice unico (employee_id, date)")
    except Exception as error:  # noqa: BLE001
        db.session.rollback()
        log(f"  ! indice unico no creado: {error}")


def aplicar_ajustes_al_arrancar(app):
    """Se llama al construir la app. Nunca debe impedir que arranque."""
    with app.app_context():
        try:
            agregadas = asegurar_columnas_asistencia(
                log=lambda mensaje: app.logger.info("esquema%s", mensaje)
            )
            if agregadas:
                app.logger.warning("Esquema: %s columna(s) de asistencia agregadas", agregadas)
        except Exception as error:  # noqa: BLE001
            app.logger.warning("No se pudo verificar el esquema de asistencia: %s", error)
