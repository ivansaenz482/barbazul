"""
Logica para dejar la base de datos en cero (migracion de otro sistema).

Se usa desde `reset_base_cero.py` (consola) y desde la pantalla de
Administracion -> "Dejar sistema en cero".

Conserva siempre:
  - users, roles, company_settings, sri_config

Borra todo lo demas y reinicia la numeracion de ventas/compras para que la
primera factura real sea 001-001-000000001.
"""
import json
import os
from datetime import date, datetime, time
from decimal import Decimal

from sqlalchemy import inspect, text

from app.extensions import db

CONSERVAR = {"users", "roles", "company_settings", "sri_config"}

REINICIAR_NUMERACION = ("sales", "purchase_invoices", "retenciones", "notas_credito")

# Nombres legibles para la pantalla de confirmacion.
ETIQUETAS = {
    "products": "Productos",
    "customers": "Clientes",
    "suppliers": "Proveedores",
    "categories": "Categorías",
    "branches": "Bodegas / locales",
    "branch_stock": "Stock por bodega",
    "sales": "Ventas / facturas",
    "sale_details": "Detalle de ventas",
    "payments": "Pagos de clientes",
    "purchase_invoices": "Facturas de compra",
    "purchase_invoice_details": "Detalle de compras",
    "supplier_payments": "Pagos a proveedores",
    "supplier_orders": "Pedidos a proveedores",
    "supplier_order_details": "Detalle de pedidos",
    "inventory_movements": "Movimientos de inventario",
    "delivery_guides": "Guías de remisión",
    "delivery_guide_details": "Detalle de guías",
    "dispatch_guides": "Despachos a bodega",
    "dispatch_guide_details": "Detalle de despachos",
    "notas_credito": "Notas de crédito",
    "notas_credito_detalles": "Detalle de notas de crédito",
    "retenciones": "Retenciones",
    "expenses": "Gastos",
    "employees": "Personal",
    "attendance": "Asistencia",
    "leave_requests": "Vacaciones / permisos",
    "advances": "Adelantos / préstamos",
    "caja_dias": "Aperturas / cierres de caja",
    "sellers": "Vendedores",
    "commission_payments": "Pagos de comisiones",
    "sales_goals": "Metas de ventas",
    "stock_transfers": "Transferencias entre bodegas",
    "stock_transfer_details": "Detalle de transferencias",
    "conteos_inventario": "Conteos de inventario",
    "conteo_detalles": "Detalle de conteos",
    "audit_logs": "Auditoría",
    "push_subscriptions": "Suscripciones de notificaciones",
    "user_categories": "Categorías por usuario",
}


def _serializar(valor):
    if isinstance(valor, (datetime, date, time)):
        return valor.isoformat()
    if isinstance(valor, Decimal):
        return str(valor)
    if isinstance(valor, bytes):
        return valor.decode("utf-8", errors="replace")
    return valor


def tablas_a_borrar():
    inspector = inspect(db.engine)
    return [t for t in inspector.get_table_names() if t not in CONSERVAR]


def conteos():
    inspector = inspect(db.engine)
    resultado = {}
    for tabla in inspector.get_table_names():
        try:
            resultado[tabla] = db.session.execute(text(f"SELECT COUNT(*) FROM `{tabla}`")).scalar()
        except Exception:  # noqa: BLE001
            db.session.rollback()
            resultado[tabla] = None
    return resultado


def facturas_autorizadas():
    from app.models import Sale
    return Sale.query.filter(Sale.sri_status == "autorizada").count()


def crear_respaldo_json(carpeta):
    """Escribe todas las filas en un .json y devuelve la ruta."""
    os.makedirs(carpeta, exist_ok=True)
    nombre = f"reset_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    ruta = os.path.join(carpeta, nombre)
    inspector = inspect(db.engine)
    datos = {}
    for tabla in inspector.get_table_names():
        filas = db.session.execute(text(f"SELECT * FROM `{tabla}`")).fetchall()
        datos[tabla] = [
            {clave: _serializar(valor) for clave, valor in fila._mapping.items()}
            for fila in filas
        ]
    with open(ruta, "w", encoding="utf-8") as archivo:
        json.dump(datos, archivo, ensure_ascii=False, indent=2, default=str)
    return ruta


def vaciar():
    """Borra todas las tablas no conservadas y reinicia contadores."""
    tablas = tablas_a_borrar()
    dialecto = db.engine.dialect.name

    with db.engine.begin() as conexion:
        if dialecto == "mysql":
            conexion.execute(text("SET FOREIGN_KEY_CHECKS = 0"))
        elif dialecto == "sqlite":
            conexion.execute(text("PRAGMA foreign_keys = OFF"))

        for tabla in tablas:
            conexion.execute(text(f"DELETE FROM `{tabla}`"))

        if dialecto == "mysql":
            for tabla in tablas:
                conexion.execute(text(f"ALTER TABLE `{tabla}` AUTO_INCREMENT = 1"))
        elif dialecto == "sqlite":
            existe = conexion.execute(text(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='sqlite_sequence'"
            )).first()
            if existe:
                for tabla in tablas:
                    conexion.execute(
                        text("DELETE FROM sqlite_sequence WHERE name = :tabla"),
                        {"tabla": tabla},
                    )

        if dialecto == "mysql":
            conexion.execute(text("SET FOREIGN_KEY_CHECKS = 1"))
        elif dialecto == "sqlite":
            conexion.execute(text("PRAGMA foreign_keys = ON"))

    db.session.remove()
    return tablas
