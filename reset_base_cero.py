"""
Deja la base de datos EN CERO para empezar a facturar en produccion con el SRI
o para migrar la informacion desde otro sistema.

QUE CONSERVA
------------
  - users            (usuarios y contrasenas)
  - roles            (perfiles)
  - company_settings (empresa, logo, marca)
  - sri_config       (RUC, certificado, ambiente, punto de emision)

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
  - Se niega a reiniciar la numeracion si ya hay facturas AUTORIZADAS por el SRI.
    Usa --forzar solo si sabes exactamente lo que haces.

USO
---
    python reset_base_cero.py

Tambien se puede hacer desde el sistema:
    Administracion -> Respaldos -> "Dejar el sistema en cero"
"""
import argparse
import sys

from sqlalchemy import text

from app import create_app
from app.extensions import db
from app.reset_utils import (CONSERVAR, conteos, crear_respaldo_json,
                             facturas_autorizadas, tablas_a_borrar, vaciar)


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

    carpeta = app.config.get("BACKUP_FOLDER") or "backups"
    try:
        ruta = crear_respaldo_json(carpeta)
        print(f"Respaldo JSON: {ruta}")
        return ruta
    except Exception as error:  # noqa: BLE001
        print(f"ERROR: tampoco se pudo crear el respaldo JSON: {error}")
        return None


def main():
    parser = argparse.ArgumentParser(description="Deja la base de datos en cero.")
    parser.add_argument("--forzar", action="store_true",
                        help="Permite continuar aunque existan facturas autorizadas por el SRI.")
    args = parser.parse_args()

    app = create_app()

    with app.app_context():
        print(f"Base de datos: {app.config['DB_NAME']}")
        print(f"Servidor: {app.config['DB_HOST']}:{app.config['DB_PORT']}")
        print()

        todos = conteos()
        tablas = tablas_a_borrar()
        print("Se borraran estas tablas:")
        for tabla in tablas:
            print(f"  - {tabla:<30} {todos.get(tabla, '?')} registro(s)")
        print()
        print("Se conservan: " + ", ".join(sorted(CONSERVAR)))
        print()

        autorizadas = facturas_autorizadas()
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
        borradas = vaciar()
        print(f"Listo: {len(borradas)} tabla(s) vaciadas.")

        print()
        print("Verificacion final:")
        for tabla in ("users", "roles", "company_settings", "sri_config",
                      "sales", "purchase_invoices", "products", "customers",
                      "suppliers", "employees"):
            try:
                total = db.session.execute(text(f"SELECT COUNT(*) FROM `{tabla}`")).scalar()
                print(f"  {tabla:<20} {total}")
            except Exception:  # noqa: BLE001
                db.session.rollback()
                print(f"  {tabla:<20} (no existe)")

        print()
        print("La base quedo en cero. La proxima factura sera 001-001-000000001.")
        print(f"Respaldo guardado en: {ruta}")


if __name__ == "__main__":
    main()
