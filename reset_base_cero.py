"""
Deja la base de datos EN CERO para empezar a facturar en produccion con el SRI.

QUE CONSERVA
------------
  - users          (usuarios y contrasenas)
  - roles          (perfiles)
  - company_settings (empresa, logo, marca)
  - sri_config     (RUC, certificado, ambiente, punto de emision)

QUE BORRA
---------
  Ventas, compras, productos, clientes, proveedores, personal, asistencias,
  gastos, caja, guias, notas de credito, retenciones, movimientos de inventario,
  conteos, transferencias, metas, comisiones, auditoria y suscripciones push.

NUMERACION
----------
  Reinicia el AUTO_INCREMENT de sales, purchase_invoices, retenciones y
  notas_credito. Como la clave de acceso del SRI usa el ID de la venta
  (sale_id), la primera factura real quedara como 001-001-000000001.

SEGURIDAD
---------
  - Genera un respaldo ANTES de borrar (mysqldump; si no existe, un JSON).
  - Exige escribir BORRAR para confirmar.
  - Se niega a reiniciar la numeracion si ya hay facturas AUTORIZADAS por el SRI,
    porque el SRI no permite repetir ni saltar secuenciales. Usa --forzar solo
    si sabes exactamente lo que haces.

USO
---
    python reset_base_cero.py

En Railway (SSH):
    /opt/venv/bin/python reset_base_cero.py
"""
import argparse
import json
import os
import sys
from datetime import date, datetime, time
from decimal import Decimal

from sqlalchemy import inspect, text

from app import create_app
from app.extensions import db
from app.models import Sale

# Tablas que NO se tocan.
CONSERVAR = {"users", "roles", "company_settings", "sri_config"}

# Tablas cuyo contador se reinicia para que la numeracion del SRI empiece en 1.
REINICIAR_NUMERACION = ("sales", "purchase_invoices", "retenciones", "notas_credito")


def _serializar(valor):
    if isinstance(valor, (datetime, date, time)):
        return valor.isoformat()
    if isinstance(valor, Decimal):
        return str(valor)
    if isinstance(valor, bytes):
        return valor.decode("utf-8", errors="replace")
    return valor


def _tablas_a_borrar(inspector):
    return [t for t in inspector.get_table_names() if t not in CONSERVAR]


def _conteos(inspector):
    conteos = {}
    for tabla in inspector.get_table_names():
        try:
            total = db.session.execute(text(f"SELECT COUNT(*) FROM `{tabla}`")).scalar()
        except Exception:
            db.session.rollback()
            total = "?"
        conteos[tabla] = total
    return conteos


def _respaldo_json(inspector, carpeta):
    os.makedirs(carpeta, exist_ok=True)
    nombre = f"reset_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    ruta = os.path.join(carpeta, nombre)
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


def _respaldo(app):
    """Intenta mysqldump; si no esta disponible, escribe un JSON. Devuelve la ruta o None."""
    try:
        from app.backup_utils import create_backup
        ok, mensaje, ruta = create_backup()
        if ok and ruta:
            print(f"Respaldo SQL: {ruta}")
            return ruta
        print(f"Aviso: mysqldump no disponible ({mensaje}).")
    except Exception as error:  # noqa: BLE001
        print(f"Aviso: no se pudo usar mysqldump ({error}).")

    inspector = inspect(db.engine)
    carpeta = app.config.get("BACKUP_FOLDER") or "backups"
    try:
        ruta = _respaldo_json(inspector, carpeta)
        print(f"Respaldo JSON: {ruta}")
        return ruta
    except Exception as error:  # noqa: BLE001
        print(f"ERROR: tampoco se pudo crear el respaldo JSON: {error}")
        return None


def _facturas_autorizadas():
    return Sale.query.filter(Sale.sri_status == "autorizada").count()


def _vaciar(inspector):
    tablas = _tablas_a_borrar(inspector)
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


def main():
    parser = argparse.ArgumentParser(description="Deja la base de datos en cero.")
    parser.add_argument("--forzar", action="store_true",
                        help="Permite continuar aunque existan facturas autorizadas por el SRI.")
    args = parser.parse_args()

    app = create_app()

    with app.app_context():
        inspector = inspect(db.engine)
        print(f"Base de datos: {app.config['DB_NAME']}")
        print(f"Servidor: {app.config['DB_HOST']}:{app.config['DB_PORT']}")
        print()

        conteos = _conteos(inspector)
        tablas = _tablas_a_borrar(inspector)
        print("Se borraran estas tablas:")
        for tabla in tablas:
            print(f"  - {tabla:<28} {conteos.get(tabla, '?')} registro(s)")
        print()
        print("Se conservan: " + ", ".join(sorted(CONSERVAR)))
        print()

        autorizadas = _facturas_autorizadas()
        if autorizadas and not args.forzar:
            print(f"BLOQUEADO: hay {autorizadas} factura(s) AUTORIZADA(S) por el SRI.")
            print("Reiniciar la numeracion haria que el SRI rechace las siguientes facturas")
            print("por secuencial repetido o saltado.")
            print("Si de verdad quieres continuar, ejecuta:  python reset_base_cero.py --forzar")
            sys.exit(2)

        print("Escribe BORRAR (en mayusculas) para confirmar. Cualquier otra cosa cancela.")
        confirmacion = input("> ").strip()
        if confirmacion != "BORRAR":
            print("Cancelado. No se borro nada.")
            sys.exit(1)

        print()
        print("Generando respaldo...")
        ruta = _respaldo(app)
        if not ruta:
            print("Cancelado: no se pudo crear el respaldo. No se borro nada.")
            sys.exit(3)

        print()
        print("Borrando datos...")
        borradas = _vaciar(inspector)
        print(f"Listo: {len(borradas)} tabla(s) vaciadas.")

        inspector = inspect(db.engine)
        print()
        print("Verificacion final:")
        for tabla in ("users", "roles", "company_settings", "sri_config",
                      "sales", "purchase_invoices", "products", "customers",
                      "suppliers", "employees"):
            if tabla in inspector.get_table_names():
                total = db.session.execute(text(f"SELECT COUNT(*) FROM `{tabla}`")).scalar()
                print(f"  {tabla:<20} {total}")

        print()
        print("La base quedo en cero. La proxima factura sera 001-001-000000001.")
        print(f"Respaldo guardado en: {ruta}")


if __name__ == "__main__":
    main()
