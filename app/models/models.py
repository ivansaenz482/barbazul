from datetime import date, datetime

from flask_login import UserMixin
from werkzeug.security import check_password_hash, generate_password_hash

from app.extensions import db, login_manager

PLANES = {
    "mensual": "Mensual",
    "anual": "Anual",
    "personalizado": "Personalizado",
}

ESTADOS_CLIENTE = {
    "activo": "Activo",
    "prueba": "Prueba",
    "suspendido": "Suspendido",
    "cancelado": "Cancelado",
}

METODOS_PAGO = {
    "transferencia": "Transferencia",
    "efectivo": "Efectivo",
    "tarjeta": "Tarjeta",
    "paypal": "PayPal",
    "otro": "Otro",
}

PALETA = [
    "#0E7490", "#2563EB", "#7C3AED", "#DB2777",
    "#EA580C", "#059669", "#0891B2", "#4F46E5",
]

MODOS_SISTEMA = {
    "activo": "Activo",
    "solo_lectura": "Solo lectura",
    "suspendido": "Suspendido",
}


class Admin(db.Model, UserMixin):
    __tablename__ = "panel_admins"

    id = db.Column(db.Integer, primary_key=True)
    nombre = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(150), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    activo = db.Column(db.Boolean, default=True, nullable=False)
    creado_en = db.Column(db.DateTime, default=datetime.now, nullable=False)
    ultimo_acceso = db.Column(db.DateTime)

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

    @property
    def is_active(self):
        return bool(self.activo)

    def get_id(self):
        return str(self.id)

    @property
    def iniciales(self):
        partes = (self.nombre or "").strip().split()
        if len(partes) >= 2:
            return (partes[0][0] + partes[-1][0]).upper()
        return (self.nombre or "A")[:2].upper()


@login_manager.user_loader
def load_user(user_id):
    try:
        return db.session.get(Admin, int(user_id))
    except (TypeError, ValueError):
        return None


class Cliente(db.Model):
    __tablename__ = "panel_clientes"

    id = db.Column(db.Integer, primary_key=True)
    nombre_comercial = db.Column(db.String(150), nullable=False)
    razon_social = db.Column(db.String(200))
    ruc = db.Column(db.String(20))
    contacto_nombre = db.Column(db.String(120))
    contacto_email = db.Column(db.String(120))
    contacto_telefono = db.Column(db.String(30))
    direccion = db.Column(db.String(250))

    plan = db.Column(db.String(20), default="mensual", nullable=False)
    precio = db.Column(db.Numeric(10, 2), default=32.00, nullable=False)
    fecha_inicio = db.Column(db.Date, default=date.today)
    proximo_pago = db.Column(db.Date)

    estado = db.Column(db.String(20), default="activo", nullable=False)

    app_url = db.Column(db.String(250))
    metricas_token = db.Column(db.String(128))

    # Control remoto del sistema del cliente (Fase 2)
    control_token = db.Column(db.String(128))
    modo_sistema = db.Column(db.String(20), default="activo", nullable=False)
    mensaje_suspension = db.Column(db.String(255))
    ultimo_control_en = db.Column(db.DateTime)
    ultimo_error_control = db.Column(db.String(255))

    color = db.Column(db.String(20), default="#0E7490")
    notas = db.Column(db.Text)

    creado_en = db.Column(db.DateTime, default=datetime.now, nullable=False)
    actualizado_en = db.Column(db.DateTime, default=datetime.now, onupdate=datetime.now)

    pagos = db.relationship(
        "Pago", back_populates="cliente", cascade="all, delete-orphan",
        order_by="Pago.fecha_pago.desc()",
    )
    metricas = db.relationship(
        "Metrica", back_populates="cliente", cascade="all, delete-orphan",
    )

    # ------------------------------------------------------------------
    # Presentacion / logica de negocio
    # ------------------------------------------------------------------
    @property
    def iniciales(self):
        partes = (self.nombre_comercial or "").strip().split()
        if len(partes) >= 2:
            return (partes[0][0] + partes[1][0]).upper()
        return (self.nombre_comercial or "C")[:2].upper()

    @property
    def plan_label(self):
        return PLANES.get(self.plan, self.plan or "—")

    @property
    def estado_label(self):
        return ESTADOS_CLIENTE.get(self.estado, self.estado or "—")

    @property
    def mrr(self):
        """Ingreso mensual equivalente: anual se divide para 12."""
        if self.estado != "activo":
            return 0.0
        try:
            precio = float(self.precio or 0)
        except (TypeError, ValueError):
            precio = 0.0
        if self.plan == "anual":
            return round(precio / 12.0, 2)
        return round(precio, 2)

    @property
    def dias_para_pago(self):
        if not self.proximo_pago:
            return None
        return (self.proximo_pago - date.today()).days

    @property
    def estado_pago(self):
        if self.estado == "cancelado":
            return "cancelado"
        dias = self.dias_para_pago
        if dias is None:
            return "sin_fecha"
        if dias < 0:
            return "vencido"
        if dias <= 5:
            return "por_vencer"
        return "al_dia"

    @property
    def ultimo_pago(self):
        return (
            Pago.query.filter_by(cliente_id=self.id)
            .order_by(Pago.fecha_pago.desc(), Pago.id.desc())
            .first()
        )

    # ------------------------------------------------------------------
    # Metricas del sistema del cliente
    # ------------------------------------------------------------------
    @property
    def ultima_metrica(self):
        return (
            Metrica.query.filter_by(cliente_id=self.id)
            .order_by(Metrica.capturada_en.desc(), Metrica.id.desc())
            .first()
        )

    @property
    def estado_sistema(self):
        m = self.ultima_metrica
        if not m:
            return "sin_datos"
        if not m.ok:
            return "offline"
        if m.capturada_en:
            horas = (datetime.now() - m.capturada_en).total_seconds() / 3600.0
            if horas > 24:
                return "desactualizado"
        return "online"

    @property
    def estado_sistema_label(self):
        return {
            "online": "En línea",
            "offline": "Sin conexión",
            "desactualizado": "Desactualizado",
            "sin_datos": "Sin datos",
        }.get(self.estado_sistema, "Sin datos")

    # ------------------------------------------------------------------
    # Control remoto (licencia) del sistema del cliente
    # ------------------------------------------------------------------
    @property
    def modo_sistema_label(self):
        return MODOS_SISTEMA.get(self.modo_sistema or "activo", self.modo_sistema or "Activo")

    @property
    def control_configurado(self):
        return bool(self.app_url and self.control_token)


class Pago(db.Model):
    __tablename__ = "panel_pagos"

    id = db.Column(db.Integer, primary_key=True)
    cliente_id = db.Column(db.Integer, db.ForeignKey("panel_clientes.id"), nullable=False, index=True)
    monto = db.Column(db.Numeric(10, 2), nullable=False, default=0)
    fecha_pago = db.Column(db.Date, nullable=False, default=date.today)
    periodo_desde = db.Column(db.Date)
    periodo_hasta = db.Column(db.Date)
    metodo = db.Column(db.String(20), default="transferencia")
    referencia = db.Column(db.String(120))
    notas = db.Column(db.Text)
    creado_por = db.Column(db.Integer, db.ForeignKey("panel_admins.id"))
    creado_en = db.Column(db.DateTime, default=datetime.now, nullable=False)

    cliente = db.relationship("Cliente", back_populates="pagos")
    admin = db.relationship("Admin")

    @property
    def metodo_label(self):
        return METODOS_PAGO.get(self.metodo, self.metodo or "—")


class Metrica(db.Model):
    """Cada consulta a /api/metricas de un cliente (historial para graficas)."""
    __tablename__ = "panel_metricas"

    id = db.Column(db.Integer, primary_key=True)
    cliente_id = db.Column(db.Integer, db.ForeignKey("panel_clientes.id"), nullable=False, index=True)
    capturada_en = db.Column(db.DateTime, default=datetime.now, nullable=False, index=True)

    ok = db.Column(db.Boolean, default=False, nullable=False)
    estado_texto = db.Column(db.String(30))
    codigo_http = db.Column(db.Integer)
    latencia_ms = db.Column(db.Integer)

    usuarios_activos = db.Column(db.Integer)
    ventas_mes = db.Column(db.Numeric(12, 2), default=0)
    facturas_mes = db.Column(db.Integer)
    notas_venta_mes = db.Column(db.Integer)
    productos_total = db.Column(db.Integer)
    productos_stock_bajo = db.Column(db.Integer)

    ultimo_acceso = db.Column(db.DateTime)
    certificado_vence = db.Column(db.Date)
    certificado_estado = db.Column(db.String(40))
    sri_ambiente = db.Column(db.String(30))
    ultimo_respaldo = db.Column(db.Date)

    version = db.Column(db.String(40))
    mensaje_error = db.Column(db.String(300))
    payload_json = db.Column(db.Text)

    cliente = db.relationship("Cliente", back_populates="metricas")


class Actividad(db.Model):
    """Bitacora de acciones del administrador del panel."""
    __tablename__ = "panel_actividad"

    id = db.Column(db.Integer, primary_key=True)
    admin_id = db.Column(db.Integer, db.ForeignKey("panel_admins.id"))
    admin_nombre = db.Column(db.String(120))
    accion = db.Column(db.String(80), nullable=False)
    detalle = db.Column(db.String(400))
    cliente_id = db.Column(db.Integer, db.ForeignKey("panel_clientes.id"))
    creado_en = db.Column(db.DateTime, default=datetime.now, nullable=False, index=True)

    admin = db.relationship("Admin")
    cliente = db.relationship("Cliente")
