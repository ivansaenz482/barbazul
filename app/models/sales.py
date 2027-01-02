from datetime import datetime
from app.extensions import db


class Sale(db.Model):
    __tablename__ = "sales"

    sale_id = db.Column(db.Integer, primary_key=True)
    customer_id = db.Column(db.Integer, db.ForeignKey("customers.customer_id"), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey("users.user_id"), nullable=False)
    vendedor_id = db.Column(db.Integer, db.ForeignKey("sellers.seller_id"))
    # Mecanico (personal) que realizo el trabajo facturado
    mecanico_id = db.Column(db.Integer, db.ForeignKey("employees.employee_id"))
    # Monto/aporte que corresponde pagar al mecanico por esta venta
    mecanico_pago = db.Column(db.Numeric(12, 2), default=0)
    # Bodega/sucursal desde la que se hizo la venta (de donde se descuenta el stock)
    bodega = db.Column(db.String(30), default="local")
    sale_date = db.Column(db.DateTime, default=datetime.now)
    payment_type = db.Column(db.Enum("efectivo", "credito"), nullable=False)
    document_type = db.Column(
        db.Enum("factura", "nota_venta_autorizada", "nota_pedido", "proforma"),
        nullable=False, default="nota_venta_autorizada")
    due_date = db.Column(db.Date)
    total_amount = db.Column(db.Numeric(12, 2), default=0)
    total_cost = db.Column(db.Numeric(12, 2), default=0)
    # % de IVA con el que se emitio la factura (0 en notas de venta y proformas)
    iva_porcentaje = db.Column(db.Numeric(5, 2), default=0)
    status = db.Column(db.Enum("pendiente", "pagado", "vencido"), default="pendiente")
    liquidada = db.Column(db.Boolean, default=True)
    liquidated_by = db.Column(db.Integer, db.ForeignKey("users.user_id"))
    liquidated_at = db.Column(db.DateTime)
    dispatch_id = db.Column(db.Integer, db.ForeignKey("dispatch_guides.dispatch_id"))
    sri_status = db.Column(db.Enum("pendiente", "autorizada", "rechazada"), default="pendiente")
    sri_clave_acceso = db.Column(db.String(80))
    # Emisor/RUC con el que se emitio esta factura (multi-RUC) y su secuencial SRI
    sri_emisor_id = db.Column(db.Integer, db.ForeignKey("sri_config.id"))
    sri_secuencial = db.Column(db.Integer)
    # Ultimo XML generado/enviado (firmado). Se reutiliza tal cual para no
    # cambiar la clave de acceso de un comprobante ya autorizado o enviado.
    sri_xml = db.Column(db.Text)
    sri_enviado_at = db.Column(db.DateTime)
    sri_autorizado_at = db.Column(db.DateTime)
    sri_autorizado_by = db.Column(db.Integer, db.ForeignKey("users.user_id"))

    customer = db.relationship("Customer", backref="sales")
    seller = db.relationship("User", foreign_keys=[user_id], backref="sales")
    vendedor = db.relationship("Seller", foreign_keys=[vendedor_id], backref="sales")
    mecanico = db.relationship("Employee", foreign_keys=[mecanico_id])
    sri_emisor = db.relationship("SriConfig", foreign_keys=[sri_emisor_id])
    liquidator = db.relationship("User", foreign_keys=[liquidated_by])
    details = db.relationship("SaleDetail", backref="sale", cascade="all, delete-orphan")
    payments = db.relationship("Payment", backref="sale", cascade="all, delete-orphan")

    def utilidad(self):
        return float(self.total_amount) - float(self.total_cost)

    def pagado_total(self):
        return round(sum(float(p.amount) for p in self.payments), 2)

    def saldo_pendiente(self):
        return round(float(self.total_amount) - self.pagado_total(), 2)

    def desglosa_iva(self):
        """Solo la factura muestra el IVA desglosado."""
        return self.document_type == "factura"

    def iva_pct(self):
        if not self.desglosa_iva():
            return 0.0
        from app.impuestos import iva_porcentaje_actual
        return float(self.iva_porcentaje or 0) or iva_porcentaje_actual()

    def subtotal_sin_iva(self):
        if not self.desglosa_iva():
            return float(self.total_amount or 0)
        from app.impuestos import desglose_iva
        return float(desglose_iva(self.total_amount, self.iva_porcentaje or None)[0])

    def iva_monto(self):
        if not self.desglosa_iva():
            return 0.0
        from app.impuestos import desglose_iva
        return float(desglose_iva(self.total_amount, self.iva_porcentaje or None)[1])

    def document_type_label(self):
        return {
            "factura": "Factura",
            "nota_venta_autorizada": "Nota de Venta Autorizada",
            "nota_pedido": "Nota de Pedido",
            "proforma": "Proforma",
        }.get(self.document_type, self.document_type)

    def sri_status_label(self):
        return {
            "pendiente": "Pendiente",
            "autorizada": "Autorizada",
            "rechazada": "Rechazada",
        }.get(self.sri_status, "Pendiente")


class SaleDetail(db.Model):
    __tablename__ = "sale_details"

    detail_id = db.Column(db.Integer, primary_key=True)
    sale_id = db.Column(db.Integer, db.ForeignKey("sales.sale_id"), nullable=False)
    product_id = db.Column(db.Integer, db.ForeignKey("products.product_id"), nullable=False)
    quantity = db.Column(db.Integer, nullable=False)
    unit_price = db.Column(db.Numeric(10, 2), nullable=False)
    unit_cost = db.Column(db.Numeric(10, 2), nullable=False)

    product = db.relationship("Product")

    @property
    def subtotal(self):
        """Cantidad x precio redondeado al centavo."""
        from app.dinero import redondear
        return float(redondear(redondear(self.unit_price) * self.quantity))


class Payment(db.Model):
    __tablename__ = "payments"

    payment_id = db.Column(db.Integer, primary_key=True)
    sale_id = db.Column(db.Integer, db.ForeignKey("sales.sale_id"), nullable=False)
    payment_date = db.Column(db.DateTime, default=datetime.now)
    amount = db.Column(db.Numeric(12, 2), nullable=False)
    payment_method = db.Column(db.Enum("efectivo", "cheque", "transferencia", "tarjeta", "otro"), default="efectivo")
    card_type = db.Column(db.String(20))  # debito / credito (cuando payment_method == tarjeta)
    transfer_bank = db.Column(db.String(20))  # guayaquil / pichincha / deuna (cuando payment_method == transferencia)
    receipt_number = db.Column(db.String(50))
    registered_by = db.Column(db.Integer, db.ForeignKey("users.user_id"), nullable=False)
    # Caja (usuario dueno de la caja) que recibio/cobro este pago.
    # Puede ser distinta al usuario de la venta cuando un abono se cobra despues.
    caja_user_id = db.Column(db.Integer, db.ForeignKey("users.user_id"))

    caja_user = db.relationship("User", foreign_keys=[caja_user_id])

    def metodo_label(self):
        if self.payment_method == "tarjeta":
            if self.card_type == "credito":
                return "Tarjeta de Crédito"
            if self.card_type == "debito":
                return "Tarjeta de Débito"
            return "Tarjeta"
        if self.payment_method == "transferencia":
            banco = {
                "guayaquil": "Banco de Guayaquil",
                "pichincha": "Banco Pichincha",
                "deuna": "DeUna",
            }.get((self.transfer_bank or "").strip().lower())
            return f"Transferencia · {banco}" if banco else "Transferencia"
        return {
            "efectivo": "Efectivo", "cheque": "Cheque",
            "transferencia": "Transferencia", "otro": "Otro",
        }.get(self.payment_method, (self.payment_method or "Otro").capitalize())

    def clave_metodo_detallado(self):
        """Clave para agrupar pagos: separa tarjeta debito/credito y banco de transferencia (DeUna)."""
        metodo = self.payment_method or "otro"
        if metodo == "tarjeta":
            ct = (self.card_type or "").strip().lower()
            if ct == "debito":
                return "tarjeta_debito"
            if ct == "credito":
                return "tarjeta_credito"
            return "tarjeta"
        if metodo == "transferencia":
            banco = (self.transfer_bank or "").strip().lower()
            if banco in ("guayaquil", "pichincha", "deuna"):
                return "transferencia_" + banco
            return "transferencia"
        return metodo


ETIQUETAS_METODO_PAGO = {
    "efectivo": "Efectivo",
    "tarjeta_debito": "Tarjeta de Débito",
    "tarjeta_credito": "Tarjeta de Crédito",
    "tarjeta": "Tarjeta (sin tipo)",
    "transferencia_guayaquil": "Transferencia Guayaquil",
    "transferencia_pichincha": "Transferencia Pichincha",
    "transferencia_deuna": "DeUna",
    "transferencia": "Transferencia (sin banco)",
    "cheque": "Cheque",
    "otro": "Otro",
}


class InventoryMovement(db.Model):
    __tablename__ = "inventory_movements"

    movement_id = db.Column(db.Integer, primary_key=True)
    product_id = db.Column(db.Integer, db.ForeignKey("products.product_id"), nullable=False)
    movement_type = db.Column(db.Enum("entrada", "salida", "ajuste"), nullable=False)
    quantity = db.Column(db.Integer, nullable=False)
    reference_type = db.Column(db.Enum("compra", "venta", "ajuste_manual", "pedido_proveedor", "nota_credito", "transferencia"), nullable=False)
    reference_id = db.Column(db.Integer)
    movement_date = db.Column(db.DateTime, default=datetime.now)
    user_id = db.Column(db.Integer, db.ForeignKey("users.user_id"), nullable=False)
    notes = db.Column(db.String(255))

    product = db.relationship("Product")
    user = db.relationship("User")
