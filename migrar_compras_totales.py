"""
Migracion: desglose de IVA en las facturas de compra.

Agrega a `purchase_invoices`:
  - subtotal        suma de las lineas (sin IVA)
  - iva_porcentaje  % de IVA aplicado
  - iva_amount      valor del IVA

`total_amount` sigue siendo el total de la factura (con IVA), que es lo que se
paga al proveedor. Las facturas anteriores se completan con
subtotal = total_amount e IVA = 0, para no alterar saldos ya registrados.

La app tambien aplica estas columnas sola al arrancar (app/esquema.py).

Uso local:  python migrar_compras_totales.py
"""
from app import create_app
from app.esquema import asegurar_columnas_compras
from app.extensions import db

app = create_app()


def main():
    with app.app_context():
        print("Base: " + app.config["DB_NAME"])
        db.create_all()
        print("Columnas de facturas de compra:")
        agregadas = asegurar_columnas_compras()
        if not agregadas:
            print("  = ya estaban todas")
        print("Listo. Desglose de IVA instalado.")


if __name__ == "__main__":
    main()
