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

# Desglose de IVA en las facturas de compra (para que cuadren al centavo).
COLUMNAS_COMPRAS = {
    "purchase_invoices": [
        ("subtotal", "DECIMAL(12,2) NULL"),
        ("iva_porcentaje", "DECIMAL(5,2) NULL DEFAULT 0"),
        ("iva_amount", "DECIMAL(12,2) NULL DEFAULT 0"),
        ("sri_clave_acceso", "VARCHAR(60) NULL"),
    ],
}

# IVA con el que se emitio cada factura de venta
COLUMNAS_VENTAS = {
    "sales": [
        ("iva_porcentaje", "DECIMAL(5,2) NULL DEFAULT 0"),
        ("mecanico_pago", "DECIMAL(12,2) NULL DEFAULT 0"),
        ("sri_enviado_at", "DATETIME NULL"),
    ],
}

# Apariencia configurable (color de fondo)
COLUMNAS_APARIENCIA = {
    "company_settings": [
        ("color_fondo", "VARCHAR(20) NULL DEFAULT 'azul'"),
        ("etiqueta_logo_path", "VARCHAR(300) NULL"),
        ("etiqueta_logo_activo", "TINYINT(1) NULL DEFAULT 0"),
    ],
}

# Estado de licencia / control remoto desde el Panel Maestro
COLUMNAS_LICENCIA = {
    "company_settings": [
        ("licencia_estado", "VARCHAR(20) NULL DEFAULT 'activo'"),
        ("licencia_mensaje", "VARCHAR(255) NULL"),
        ("licencia_actualizada_en", "DATETIME NULL"),
    ],
}

# XML del SRI guardado para reutilizarlo tal cual (no regenerar la clave)
COLUMNAS_SRI_XML = {
    "sales": [("sri_xml", "LONGTEXT NULL")],
    "notas_credito": [("sri_xml", "LONGTEXT NULL")],
    "retenciones": [("sri_xml", "LONGTEXT NULL")],
}

# Logo propio por emisor/RUC
COLUMNAS_SRI_LOGO = {
    "sri_config": [("logo_path", "VARCHAR(300) NULL")],
}

# RUC del proveedor del sistema para el campo infoAdicional "RUC Proveedor"
COLUMNAS_SRI_PROVEEDOR = {
    "sri_config": [
        ("ruc_proveedor", "VARCHAR(13) NULL"),
        ("secuencial_nc_sri", "INT NULL DEFAULT 1"),
    ],
}

# Multi-emisor SRI: varios RUC/certificados y secuencial por emisor
COLUMNAS_SRI_MULTI = {
    "sri_config": [
        ("alias", "VARCHAR(80) NULL"),
        ("activo", "TINYINT(1) NULL DEFAULT 1"),
        ("es_predeterminado", "TINYINT(1) NULL DEFAULT 0"),
        ("secuencial_sri", "INT NULL DEFAULT 1"),
    ],
    "sales": [
        ("sri_emisor_id", "INT NULL"),
        ("sri_secuencial", "INT NULL"),
    ],
}

# Color de interfaz por usuario y color por caja
COLUMNAS_COLORES = {
    "users": [("color", "VARCHAR(20) NULL")],
    "caja_dias": [("color", "VARCHAR(20) NULL")],
}

# Permiso para elegir el vendedor de la venta en Caja
COLUMNAS_USUARIOS = {
    "users": [("perm_elegir_vendedor", "TINYINT(1) NULL DEFAULT 0")],
}

# Tipo de tarjeta (debito/credito) y banco de transferencia en los pagos
COLUMNAS_PAGOS = {
    "payments": [
        ("card_type", "VARCHAR(20) NULL"),
        ("transfer_bank", "VARCHAR(20) NULL"),
        ("caja_user_id", "INT NULL"),
    ],
}

# Marca del producto (migrada de SISCOM)
COLUMNAS_MARCAS = {
    "products": [("brand", "VARCHAR(100) NULL")],
}

# Suelto que queda para la apertura del día siguiente al cerrar una caja
COLUMNAS_CAJAS = {
    "caja_dias": [("suelto_manana", "DECIMAL(12,2) NULL")],
}

# Vendedor/responsable en gastos (para cuadrar caja y vendedor)
COLUMNAS_GASTOS = {
    "expenses": [("seller_id", "INT NULL")],
}

# Reembolso en efectivo / caja / vendedor en notas de credito y devoluciones
COLUMNAS_NOTAS_CREDITO = {
    "notas_credito": [
        ("reembolso_efectivo", "DECIMAL(12,2) NULL DEFAULT 0"),
        ("caja_user_id", "INT NULL"),
        ("seller_id", "INT NULL"),
        ("sri_emisor_id", "INT NULL"),
        ("sri_secuencial", "INT NULL"),
        ("sri_enviado_at", "DATETIME NULL"),
        ("sri_autorizado_at", "DATETIME NULL"),
    ],
}


def _columnas_existentes(tabla):
    try:
        return {c["name"] for c in inspect(db.engine).get_columns(tabla)}
    except Exception:  # noqa: BLE001
        return None


def _agregar_columnas(columnas_por_tabla, log=print):
    agregadas = 0
    for tabla, columnas in columnas_por_tabla.items():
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
    return agregadas


def asegurar_columnas_asistencia(log=print, crear_indice=True):
    """Agrega las columnas de asistencia que falten. Devuelve cuantas agrego."""
    agregadas = _agregar_columnas(COLUMNAS_ASISTENCIA, log)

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


def asegurar_columnas_compras(log=print):
    """Agrega subtotal/IVA a las facturas de compra y rellena las anteriores."""
    agregadas = _agregar_columnas(COLUMNAS_COMPRAS, log)
    _ampliar_costo_unitario(log)
    try:
        # Facturas antiguas: se asume que el total ya era el total con IVA.
        db.session.execute(text(
            "UPDATE purchase_invoices SET subtotal = total_amount "
            "WHERE subtotal IS NULL"
        ))
        db.session.execute(text(
            "UPDATE purchase_invoices SET iva_amount = 0 WHERE iva_amount IS NULL"
        ))
        db.session.execute(text(
            "UPDATE purchase_invoices SET iva_porcentaje = 0 WHERE iva_porcentaje IS NULL"
        ))
        db.session.commit()
    except Exception as error:  # noqa: BLE001
        db.session.rollback()
        log(f"  ! compras, valores por defecto: {error}")
    return agregadas


def asegurar_columnas_ventas(log=print):
    """Agrega el % de IVA a las ventas (solo se usa en facturas)."""
    return _agregar_columnas(COLUMNAS_VENTAS, log)


def asegurar_columnas_xml_sri(log=print):
    """Agrega las columnas que guardan el XML del SRI en facturas, notas y retenciones."""
    return _agregar_columnas(COLUMNAS_SRI_XML, log)


def asegurar_columnas_pagos(log=print):
    """Agrega el tipo de tarjeta (debito/credito) y la caja del pago."""
    agregadas = _agregar_columnas(COLUMNAS_PAGOS, log)
    try:
        # Pagos antiguos: por defecto pertenecen a la caja de quien los registro.
        db.session.execute(text(
            "UPDATE payments SET caja_user_id = registered_by "
            "WHERE caja_user_id IS NULL"
        ))
        db.session.commit()
    except Exception as error:  # noqa: BLE001
        db.session.rollback()
        log(f"  ! pagos, caja por defecto: {error}")
    return agregadas


def asegurar_columnas_colores(log=print):
    """Agrega las columnas de color de usuario y de caja."""
    return _agregar_columnas(COLUMNAS_COLORES, log)


def asegurar_columnas_usuarios(log=print):
    """Agrega columnas de permisos personalizados de usuario."""
    return _agregar_columnas(COLUMNAS_USUARIOS, log)


def asegurar_columnas_marcas(log=print):
    """Agrega la columna brand (marca) a los productos."""
    return _agregar_columnas(COLUMNAS_MARCAS, log)


def asegurar_columnas_cajas(log=print):
    """Agrega la columna de suelto para manana en las cajas diarias."""
    return _agregar_columnas(COLUMNAS_CAJAS, log)


def asegurar_columnas_sri_multi(log=print):
    """Agrega columnas multi-emisor y deja un emisor predeterminado valido."""
    agregadas = _agregar_columnas(COLUMNAS_SRI_MULTI, log)
    try:
        from app.models import SriConfig
        emisores = SriConfig.query.order_by(SriConfig.id).all()
        if emisores:
            for e in emisores:
                if e.activo is None:
                    e.activo = True
                if not e.alias:
                    e.alias = (e.nombre_comercial or e.razon_social or f"Emisor {e.id}")[:80]
                if not e.secuencial_sri or e.secuencial_sri < 1:
                    e.secuencial_sri = 1
            if not any(e.es_predeterminado for e in emisores):
                emisores[0].es_predeterminado = True
            # Evitar que el siguiente secuencial choque con una factura ya autorizada
            # (solo al agregar las columnas por primera vez; despues cada emisor
            # maneja su propio secuencial configurado).
            if agregadas:
                max_seq = 0
                for (clave,) in db.session.execute(text(
                        "SELECT sri_clave_acceso FROM sales WHERE sri_clave_acceso IS NOT NULL")).fetchall():
                    clave_txt = str(clave or "")
                    if len(clave_txt) >= 39:
                        try:
                            max_seq = max(max_seq, int(clave_txt[30:39]))
                        except ValueError:
                            pass
                if max_seq > 0:
                    for e in emisores:
                        if (e.secuencial_sri or 1) <= max_seq:
                            e.secuencial_sri = max_seq + 1
            db.session.commit()
    except Exception as error:  # noqa: BLE001
        db.session.rollback()
        log(f"  ! multi-emisor SRI, valores por defecto: {error}")
    return agregadas


def asegurar_columnas_apariencia(log=print):
    """Agrega el color de fondo configurable y rellena los registros existentes."""
    agregadas = _agregar_columnas(COLUMNAS_APARIENCIA, log)
    try:
        db.session.execute(text(
            "UPDATE company_settings SET color_fondo = 'azul' "
            "WHERE color_fondo IS NULL OR color_fondo = ''"
        ))
        db.session.commit()
    except Exception as error:  # noqa: BLE001
        db.session.rollback()
        log(f"  ! apariencia, valor por defecto: {error}")
    return agregadas


def asegurar_columnas_licencia(log=print):
    """Agrega las columnas del control remoto (estado de licencia)."""
    agregadas = _agregar_columnas(COLUMNAS_LICENCIA, log)
    try:
        db.session.execute(text(
            "UPDATE company_settings SET licencia_estado = 'activo' "
            "WHERE licencia_estado IS NULL OR licencia_estado = ''"
        ))
        db.session.commit()
    except Exception as error:  # noqa: BLE001
        db.session.rollback()
        log(f"  ! licencia, valor por defecto: {error}")
    return agregadas



def _ampliar_costo_unitario(log=print):
    """Permite 4 decimales en el costo unitario de compras (XML del SRI)."""
    if db.engine.dialect.name != "mysql":
        return
    try:
        columnas = {c["name"]: c for c in inspect(db.engine).get_columns("purchase_invoice_details")}
        columna = columnas.get("unit_cost")
        if not columna:
            return
        if getattr(columna["type"], "scale", None) == 4:
            return
        db.session.execute(text(
            "ALTER TABLE purchase_invoice_details MODIFY unit_cost DECIMAL(12,4) NOT NULL"
        ))
        db.session.commit()
        log("  + purchase_invoice_details.unit_cost -> DECIMAL(12,4)")
    except Exception as error:  # noqa: BLE001
        db.session.rollback()
        log(f"  ! no se pudo ampliar unit_cost: {error}")


def _ampliar_categoria_gastos(log=print):
    """Pasa expenses.category de ENUM a VARCHAR(40) para permitir nuevos tipos de gasto."""
    if db.engine.dialect.name != "mysql":
        return
    try:
        columnas = {c["name"]: c for c in inspect(db.engine).get_columns("expenses")}
        columna = columnas.get("category")
        if not columna:
            return
        tipo = columna["type"]
        clase = tipo.__class__.__name__.lower()
        longitud = getattr(tipo, "length", None)
        if "enum" not in clase and longitud and longitud >= 100:
            return
        db.session.execute(text(
            "ALTER TABLE expenses MODIFY category VARCHAR(100) NOT NULL DEFAULT 'otros'"
        ))
        db.session.commit()
        log("  + expenses.category -> VARCHAR(100)")
    except Exception as error:  # noqa: BLE001
        db.session.rollback()
        log(f"  ! no se pudo ampliar expenses.category: {error}")


def _ampliar_motivo_notas_credito(log=print):
    """Pasa notas_credito.motivo de ENUM a VARCHAR(30) para permitir 'cambio' y otros motivos."""
    if db.engine.dialect.name != "mysql":
        return
    try:
        columnas = {c["name"]: c for c in inspect(db.engine).get_columns("notas_credito")}
        columna = columnas.get("motivo")
        if not columna:
            return
        tipo = columna["type"]
        clase = tipo.__class__.__name__.lower()
        longitud = getattr(tipo, "length", None)
        if "enum" not in clase and longitud and longitud >= 30:
            return
        db.session.execute(text(
            "ALTER TABLE notas_credito MODIFY motivo VARCHAR(30) NOT NULL DEFAULT 'devolucion'"
        ))
        db.session.commit()
        log("  + notas_credito.motivo -> VARCHAR(30)")
    except Exception as error:  # noqa: BLE001
        db.session.rollback()
        log(f"  ! no se pudo ampliar notas_credito.motivo: {error}")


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
        log = lambda mensaje: app.logger.info("esquema%s", mensaje)  # noqa: E731
        try:
            # Crea tablas nuevas que falten (por ejemplo, facturas recibidas por correo).
            from app import models as _modelos  # noqa: F401
            db.create_all()
        except Exception as error:  # noqa: BLE001
            app.logger.warning("No se pudo crear tablas nuevas: %s", error)
        try:
            agregadas = asegurar_columnas_asistencia(log=log)
            agregadas += asegurar_columnas_compras(log=log)
            agregadas += asegurar_columnas_ventas(log=log)
            agregadas += asegurar_columnas_apariencia(log=log)
            agregadas += asegurar_columnas_xml_sri(log=log)
            # Primero las columnas nuevas de sri_config antes de consultar el modelo
            agregadas += _agregar_columnas(COLUMNAS_SRI_LOGO, log)
            agregadas += _agregar_columnas(COLUMNAS_SRI_PROVEEDOR, log)
            agregadas += asegurar_columnas_sri_multi(log=log)
            agregadas += asegurar_columnas_colores(log=log)
            agregadas += asegurar_columnas_usuarios(log=log)
            agregadas += asegurar_columnas_marcas(log=log)
            agregadas += asegurar_columnas_pagos(log=log)
            agregadas += asegurar_columnas_cajas(log=log)
            agregadas += asegurar_columnas_licencia(log=log)
            agregadas += _agregar_columnas(COLUMNAS_GASTOS, log)
            agregadas += _agregar_columnas(COLUMNAS_NOTAS_CREDITO, log)
            _ampliar_categoria_gastos(log=log)
            _ampliar_motivo_notas_credito(log=log)
            if agregadas:
                app.logger.warning("Esquema: %s columna(s) agregadas", agregadas)
        except Exception as error:  # noqa: BLE001
            app.logger.warning("No se pudo verificar el esquema: %s", error)
