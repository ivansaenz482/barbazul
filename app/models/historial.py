"""
Historial de ventas importado de SISCOM (tablas separadas).

Estas tablas guardan las ventas historicas sin tocar las tablas operativas
(sales, sale_details, payments): no afectan stock, caja, secuenciales SRI ni
reportes actuales. Cada venta conserva su emisor/RUC original para mantener el
multi-RUC en el historial.
"""
from app.extensions import db


class HistorialVenta(db.Model):
    __tablename__ = "hist_ventas"

    # Se usa el IDVenta original de SISCOM como clave primaria.
    id = db.Column(db.Integer, primary_key=True)
    anio = db.Column(db.Integer, nullable=False, index=True)
    fecha = db.Column(db.DateTime, nullable=False, index=True)
    numero = db.Column(db.Integer)
    numero_documento = db.Column(db.String(40))
    documento = db.Column(db.String(20), index=True)  # factura / nota_venta
    documento_label = db.Column(db.String(40))
    estado = db.Column(db.String(20), index=True)  # activa / anulada / inactiva
    anulada = db.Column(db.Boolean, default=False)
    anulacion_fecha = db.Column(db.DateTime)
    anulacion_motivo = db.Column(db.String(255))

    # Emisor / RUC original (multi-RUC)
    ruc_emisor = db.Column(db.String(20), index=True)
    emisor_nombre = db.Column(db.String(150))
    establecimiento = db.Column(db.String(10))
    punto_emision = db.Column(db.String(10))
    secuencial = db.Column(db.String(20))
    clave_acceso = db.Column(db.String(80), index=True)
    sri_autorizado = db.Column(db.Boolean, default=False)
    sri_fecha = db.Column(db.DateTime)
    ambiente = db.Column(db.String(20))

    # Cliente
    cliente_tipo = db.Column(db.String(20))
    cliente_legacy_id = db.Column(db.Integer)
    cliente_nombre = db.Column(db.String(200))
    cliente_identificacion = db.Column(db.String(30), index=True)
    customer_id = db.Column(db.Integer, db.ForeignKey("customers.customer_id"))

    # Vendedor
    vendedor_legacy_id = db.Column(db.Integer)
    vendedor_nombre = db.Column(db.String(150), index=True)

    # Pago y totales
    payment_type = db.Column(db.String(20), default="contado")
    forma_pago = db.Column(db.String(30))
    forma_pago_label = db.Column(db.String(60))
    base_imponible = db.Column(db.Numeric(12, 2), default=0)
    base_0 = db.Column(db.Numeric(12, 2), default=0)
    iva = db.Column(db.Numeric(12, 2), default=0)
    total = db.Column(db.Numeric(12, 2), default=0)
    saldo = db.Column(db.Numeric(12, 2), default=0)
    observacion = db.Column(db.String(500))

    customer = db.relationship("Customer", foreign_keys=[customer_id])
    detalles = db.relationship(
        "HistorialVentaDetalle", backref="venta", cascade="all, delete-orphan",
        order_by="HistorialVentaDetalle.linea")
    pagos = db.relationship(
        "HistorialVentaPago", backref="venta", cascade="all, delete-orphan",
        order_by="HistorialVentaPago.linea")

    def estado_label(self):
        return {
            "activa": "Activa",
            "anulada": "Anulada",
            "inactiva": "Inactiva",
        }.get(self.estado, (self.estado or "").capitalize())


class HistorialVentaDetalle(db.Model):
    __tablename__ = "hist_venta_detalles"

    id = db.Column(db.Integer, primary_key=True)
    venta_id = db.Column(db.Integer, db.ForeignKey("hist_ventas.id", ondelete="CASCADE"),
                         nullable=False, index=True)
    legacy_detalle_id = db.Column(db.Integer)
    linea = db.Column(db.Integer)
    legacy_articulo_id = db.Column(db.Integer)
    product_id = db.Column(db.Integer, db.ForeignKey("products.product_id"))
    codigo = db.Column(db.String(60))
    nombre = db.Column(db.String(250))
    cantidad = db.Column(db.Numeric(12, 2), default=0)
    precio_unitario = db.Column(db.Numeric(12, 4), default=0)
    descuento_pct = db.Column(db.Numeric(5, 2), default=0)
    iva_pct = db.Column(db.Numeric(5, 2), default=0)
    total_linea = db.Column(db.Numeric(12, 2), default=0)
    estado_registro = db.Column(db.String(2))

    product = db.relationship("Product")


class HistorialCompra(db.Model):
    __tablename__ = "hist_compras"

    # Se usa el IDCompra original de SISCOM como clave primaria.
    id = db.Column(db.Integer, primary_key=True)
    anio = db.Column(db.Integer, nullable=False, index=True)
    fecha = db.Column(db.DateTime, nullable=False, index=True)
    numero = db.Column(db.Integer)
    numero_factura = db.Column(db.String(80))
    serie_secuencia = db.Column(db.String(40))
    autorizacion = db.Column(db.String(80))
    fecha_factura = db.Column(db.DateTime)
    estado = db.Column(db.String(20), index=True)  # activa / inactiva
    pagada = db.Column(db.Boolean, default=False)

    proveedor_legacy_id = db.Column(db.Integer)
    proveedor_nombre = db.Column(db.String(200))
    proveedor_identificacion = db.Column(db.String(30), index=True)
    supplier_id = db.Column(db.Integer, db.ForeignKey("suppliers.supplier_id"))

    payment_type = db.Column(db.String(20), default="contado")
    forma_pago = db.Column(db.String(30))
    forma_pago_label = db.Column(db.String(60))
    base = db.Column(db.Numeric(12, 2), default=0)
    subtotal_0 = db.Column(db.Numeric(12, 2), default=0)
    iva = db.Column(db.Numeric(12, 2), default=0)
    iva_pct = db.Column(db.Numeric(5, 2), default=0)
    retencion_fuente = db.Column(db.Numeric(12, 2), default=0)
    retencion_iva = db.Column(db.Numeric(12, 2), default=0)
    total = db.Column(db.Numeric(12, 2), default=0)
    saldo = db.Column(db.Numeric(12, 2), default=0)
    fecha_vencimiento = db.Column(db.DateTime)
    observacion = db.Column(db.String(500))

    supplier = db.relationship("Supplier", foreign_keys=[supplier_id])
    detalles = db.relationship(
        "HistorialCompraDetalle", backref="compra", cascade="all, delete-orphan",
        order_by="HistorialCompraDetalle.linea")
    pagos = db.relationship(
        "HistorialCompraPago", backref="compra", cascade="all, delete-orphan",
        order_by="HistorialCompraPago.linea")

    def estado_label(self):
        return {"activa": "Activa", "inactiva": "Inactiva"}.get(
            self.estado, (self.estado or "").capitalize())


class HistorialCompraDetalle(db.Model):
    __tablename__ = "hist_compra_detalles"

    id = db.Column(db.Integer, primary_key=True)
    compra_id = db.Column(db.Integer, db.ForeignKey("hist_compras.id", ondelete="CASCADE"),
                          nullable=False, index=True)
    legacy_detalle_id = db.Column(db.Integer)
    linea = db.Column(db.Integer)
    legacy_articulo_id = db.Column(db.Integer)
    product_id = db.Column(db.Integer, db.ForeignKey("products.product_id"))
    codigo = db.Column(db.String(60))
    nombre = db.Column(db.String(250))
    cantidad = db.Column(db.Numeric(12, 2), default=0)
    precio_unitario = db.Column(db.Numeric(12, 4), default=0)
    descuento_pct = db.Column(db.Numeric(5, 2), default=0)
    total_linea = db.Column(db.Numeric(12, 2), default=0)
    estado_registro = db.Column(db.String(2))

    product = db.relationship("Product")


class HistorialCompraPago(db.Model):
    __tablename__ = "hist_compra_pagos"

    id = db.Column(db.Integer, primary_key=True)
    compra_id = db.Column(db.Integer, db.ForeignKey("hist_compras.id", ondelete="CASCADE"),
                          nullable=False, index=True)
    legacy_pago_id = db.Column(db.Integer)
    linea = db.Column(db.Integer)
    forma_pago = db.Column(db.String(30))
    forma_pago_label = db.Column(db.String(100))
    tipo_cancelacion_id = db.Column(db.Integer)
    monto = db.Column(db.Numeric(12, 2), default=0)
    saldo = db.Column(db.Numeric(12, 2), default=0)
    referencia = db.Column(db.String(100))
    fecha_pago = db.Column(db.DateTime)
    estado_registro = db.Column(db.String(2))


class HistorialArticuloMarca(db.Model):
    """Marca original de SISCOM por IDArticulo (para reportes de ventas historicas)."""
    __tablename__ = "hist_articulo_marcas"

    legacy_articulo_id = db.Column(db.Integer, primary_key=True)
    marca = db.Column(db.String(100), index=True)


class HistorialVentaPago(db.Model):
    __tablename__ = "hist_venta_pagos"

    id = db.Column(db.Integer, primary_key=True)
    venta_id = db.Column(db.Integer, db.ForeignKey("hist_ventas.id", ondelete="CASCADE"),
                         nullable=False, index=True)
    legacy_pago_id = db.Column(db.Integer)
    linea = db.Column(db.Integer)
    forma_pago = db.Column(db.String(30))
    forma_pago_label = db.Column(db.String(100))
    tipo_cancelacion_id = db.Column(db.Integer)
    codigo_forma_pago = db.Column(db.Integer)
    monto = db.Column(db.Numeric(12, 2), default=0)
    referencia = db.Column(db.String(100))
    plazo_texto = db.Column(db.String(40))
    fecha_pago = db.Column(db.DateTime)
