from datetime import datetime

from app.extensions import db


class FacturaRecibida(db.Model):
    """Factura de proveedor recibida por correo (XML adjunto) pendiente de revisar."""
    __tablename__ = "facturas_recibidas"

    id = db.Column(db.Integer, primary_key=True)
    origen = db.Column(db.String(20), default="email")
    clave = db.Column(db.String(60), unique=True, index=True)
    proveedor = db.Column(db.String(150))
    ruc = db.Column(db.String(20))
    numero = db.Column(db.String(50))
    fecha = db.Column(db.Date)
    subtotal = db.Column(db.Numeric(12, 2), default=0)
    iva = db.Column(db.Numeric(12, 2), default=0)
    total = db.Column(db.Numeric(12, 2), default=0)
    datos = db.Column(db.Text)          # JSON completo de la factura (incluye el XML)
    adjunto = db.Column(db.String(200))
    estado = db.Column(db.Enum("pendiente", "importada", "ignorada", "error"),
                       default="pendiente", index=True)
    mensaje = db.Column(db.String(300))
    compra_id = db.Column(db.Integer, db.ForeignKey("purchase_invoices.invoice_id"))
    created_at = db.Column(db.DateTime, default=datetime.now)
    importada_at = db.Column(db.DateTime)

    compra = db.relationship("PurchaseInvoice")

    def estado_label(self):
        return {
            "pendiente": "Pendiente",
            "importada": "Importada",
            "ignorada": "Ignorada",
            "error": "Error",
        }.get(self.estado, self.estado)
