from datetime import datetime, timedelta
from app.extensions import db


class Employee(db.Model):
    """Personal del negocio (vendedor, chofer, administrador, bodeguero...)."""
    __tablename__ = "employees"

    employee_id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(150), nullable=False)
    role = db.Column(
        db.Enum("vendedor", "chofer", "administrador", "bodeguero", "mecanico", "otro"),
        nullable=False, default="vendedor")
    phone = db.Column(db.String(20))
    base_salary = db.Column(db.Numeric(12, 2), default=0)
    active = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=datetime.now)

    # --- Control de asistencia ---
    pin_hash = db.Column(db.String(255))          # PIN para marcar por QR
    work_start = db.Column(db.Time)               # hora de entrada esperada
    work_end = db.Column(db.Time)                 # hora de salida esperada
    lunch_minutes = db.Column(db.Integer, default=60)
    tolerance_minutes = db.Column(db.Integer, default=10)
    # Dias laborables ISO: 1=lunes ... 7=domingo. Ej: "1,2,3,4,5"
    work_days = db.Column(db.String(20), default="1,2,3,4,5")

    expenses = db.relationship("Expense", backref="employee")

    def role_label(self):
        return {
            "vendedor": "Vendedor",
            "chofer": "Chofer",
            "administrador": "Administrador",
            "bodeguero": "Bodeguero",
            "mecanico": "Mecánico",
            "otro": "Otro",
        }.get(self.role, self.role)

    # ------------------------- PIN -------------------------
    def set_pin(self, pin):
        import bcrypt
        pin = str(pin or "").strip()
        if not pin:
            self.pin_hash = None
            return
        self.pin_hash = bcrypt.hashpw(pin.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")

    def check_pin(self, pin):
        import bcrypt
        if not self.pin_hash or not pin:
            return False
        try:
            return bcrypt.checkpw(str(pin).encode("utf-8"), self.pin_hash.encode("utf-8"))
        except (ValueError, TypeError):
            return False

    def has_pin(self):
        return bool(self.pin_hash)

    # ---------------------- HORARIO ------------------------
    def work_day_numbers(self):
        if not self.work_days:
            return {1, 2, 3, 4, 5}
        dias = set()
        for parte in self.work_days.split(","):
            try:
                n = int(parte)
                if 1 <= n <= 7:
                    dias.add(n)
            except ValueError:
                pass
        return dias or {1, 2, 3, 4, 5}

    def works_on(self, dia):
        return dia.isoweekday() in self.work_day_numbers()

    def schedule_label(self):
        if not self.work_start or not self.work_end:
            return "Sin horario"
        nombres = {1: "Lun", 2: "Mar", 3: "Mié", 4: "Jue", 5: "Vie", 6: "Sáb", 7: "Dom"}
        dias = ", ".join(nombres[d] for d in sorted(self.work_day_numbers()))
        return (f"{self.work_start.strftime('%H:%M')}–{self.work_end.strftime('%H:%M')}"
                f" ({dias})")

    def daily_expected_hours(self):
        if not self.work_start or not self.work_end:
            return None
        base = datetime(2000, 1, 1)
        inicio = datetime.combine(base.date(), self.work_start)
        fin = datetime.combine(base.date(), self.work_end)
        if fin <= inicio:
            fin += timedelta(days=1)
        minutos = (fin - inicio).total_seconds() / 60 - (self.lunch_minutes or 0)
        return round(max(0, minutos) / 60, 2)


# Tipos/categorias de gasto del negocio (clave, etiqueta visible)
CATEGORIAS_GASTO = [
    ("sueldos", "Sueldos / Personal"),
    ("arriendo", "ARRIENDO"),
    ("agua", "AGUA"),
    ("luz", "LUZ"),
    ("internet", "INTERNET"),
    ("alimentacion", "ALIMENTACION"),
    ("anticipos", "ANTICIPOS / ADELANTOS"),
    ("gastos_oficina", "GASTOS OFICINA / PAPELERIA"),
    ("gastos_local", "GASTOS DEL LOCAL / MANTENIMIENTO"),
    ("embalaje_bodega", "EMBALAJE Y BODEGA"),
    ("limpieza_aseo", "LIMPIEZA Y ASEO"),
    ("transporte", "TRANSPORTE"),
    ("casa", "CASA"),
    ("otros", "OTROS GASTOS"),
]
CATEGORIA_GASTO_LABEL = dict(CATEGORIAS_GASTO)


def etiqueta_categoria_gasto(category):
    """Etiqueta visible de una categoria (predefinida o escrita manualmente)."""
    return CATEGORIA_GASTO_LABEL.get(category, category or "Otros")


def categorias_gasto_disponibles():
    """Categorias predefinidas + las personalizadas que ya se usaron en gastos."""
    lista = list(CATEGORIAS_GASTO)
    vistas = {k for k, _ in lista}
    try:
        filas = (db.session.query(Expense.category)
                 .filter(Expense.category.isnot(None), Expense.category != "")
                 .distinct().order_by(Expense.category).all())
        for (cat,) in filas:
            if cat and cat not in vistas:
                lista.append((cat, cat))
                vistas.add(cat)
    except Exception:  # noqa: BLE001
        pass
    return lista


class Expense(db.Model):
    """Gasto del negocio (sueldos, luz, arriendo, etc.)."""
    __tablename__ = "expenses"

    expense_id = db.Column(db.Integer, primary_key=True)
    expense_date = db.Column(db.Date, nullable=False)
    # VARCHAR (no ENUM): acepta los tipos predefinidos y una categoria escrita manualmente
    category = db.Column(db.String(100), nullable=False, default="otros")
    description = db.Column(db.String(255))
    amount = db.Column(db.Numeric(12, 2), nullable=False, default=0)
    employee_id = db.Column(db.Integer, db.ForeignKey("employees.employee_id"))
    # Caja (usuario/punto) de la que salio el efectivo del gasto
    caja_user_id = db.Column(db.Integer, db.ForeignKey("users.user_id"))
    # Vendedor / responsable seleccionado para el gasto (para cuadrar caja y vendedor)
    seller_id = db.Column(db.Integer, db.ForeignKey("sellers.seller_id"))
    payment_method = db.Column(db.Enum("efectivo", "transferencia", "cheque", "otro"), default="efectivo")
    created_by = db.Column(db.Integer, db.ForeignKey("users.user_id"), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.now)

    creator = db.relationship("User", foreign_keys=[created_by])
    caja_user = db.relationship("User", foreign_keys=[caja_user_id])
    seller = db.relationship("Seller", foreign_keys=[seller_id])

    def category_label(self):
        return etiqueta_categoria_gasto(self.category)

    def payment_method_label(self):
        return {
            "efectivo": "Efectivo",
            "transferencia": "Transferencia",
            "cheque": "Cheque",
            "otro": "Otro",
        }.get(self.payment_method, self.payment_method)


class Attendance(db.Model):
    """Asistencia del personal (entrada / salida por dia)."""
    __tablename__ = "attendance"
    __table_args__ = (
        db.UniqueConstraint("employee_id", "date", name="uq_attendance_employee_date"),
    )

    attendance_id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("employees.employee_id"), nullable=False)
    date = db.Column(db.Date, nullable=False)
    check_in = db.Column(db.Time)
    check_out = db.Column(db.Time)
    lunch_out = db.Column(db.Time)   # salida a almorzar
    lunch_in = db.Column(db.Time)    # regreso del almuerzo
    notes = db.Column(db.String(255))
    created_by = db.Column(db.Integer, db.ForeignKey("users.user_id"))
    created_at = db.Column(db.DateTime, default=datetime.now)
    source = db.Column(db.String(20), default="manual")   # manual | qr
    edited_by = db.Column(db.Integer, db.ForeignKey("users.user_id"))
    edited_at = db.Column(db.DateTime)
    ip = db.Column(db.String(45))                         # IP de la marcacion por QR

    employee = db.relationship("Employee", backref="attendance")

    # --------------------- utilidades ----------------------
    def _combinar(self, hora):
        if not hora:
            return None
        return datetime.combine(self.date, hora)

    def _entrada_dt(self):
        return self._combinar(self.check_in)

    def _salida_dt(self):
        salida = self._combinar(self.check_out)
        entrada = self._entrada_dt()
        if salida and entrada and salida < entrada:
            salida += timedelta(days=1)
        return salida

    def horas(self):
        entrada = self._entrada_dt()
        salida = self._salida_dt()
        if not entrada or not salida:
            return None
        segundos = (salida - entrada).total_seconds()
        if self.lunch_out and self.lunch_in:
            lo = self._combinar(self.lunch_out)
            li = self._combinar(self.lunch_in)
            if li < lo:
                li += timedelta(days=1)
            segundos -= max(0, (li - lo).total_seconds())
        return round(max(0, segundos) / 3600, 2)

    def horas_almuerzo(self):
        if not (self.lunch_out and self.lunch_in):
            return None
        lo = self._combinar(self.lunch_out)
        li = self._combinar(self.lunch_in)
        if li < lo:
            li += timedelta(days=1)
        return round((li - lo).total_seconds() / 60, 0)

    def expected_hours(self):
        emp = self.employee
        if not emp or not emp.work_start or not emp.work_end:
            return None
        inicio = self._combinar(emp.work_start)
        fin = self._combinar(emp.work_end)
        if fin <= inicio:
            fin += timedelta(days=1)
        minutos = (fin - inicio).total_seconds() / 60 - (emp.lunch_minutes or 0)
        return round(max(0, minutos) / 60, 2)

    def late_minutes(self):
        """Minutos de atraso, contados despues de la tolerancia configurada."""
        emp = self.employee
        if not self.check_in or not emp or not emp.work_start:
            return None
        programada = self._combinar(emp.work_start) + timedelta(minutes=emp.tolerance_minutes or 0)
        real = self._combinar(self.check_in)
        return max(0, int((real - programada).total_seconds() // 60))

    def early_leave_minutes(self):
        """Minutos que salio antes de la hora programada."""
        emp = self.employee
        if not self.check_out or not emp or not emp.work_end:
            return None
        programada = self._combinar(emp.work_end)
        inicio = self._combinar(emp.work_start)
        if inicio and programada <= inicio:
            programada += timedelta(days=1)
        real = self._salida_dt()
        return max(0, int((programada - real).total_seconds() // 60))

    def overtime_minutes(self):
        """Minutos trabajados despues de la hora de salida programada."""
        emp = self.employee
        if not self.check_out or not emp or not emp.work_end:
            return None
        programada = self._combinar(emp.work_end)
        inicio = self._combinar(emp.work_start)
        if inicio and programada <= inicio:
            programada += timedelta(days=1)
        real = self._salida_dt()
        return max(0, int((real - programada).total_seconds() // 60))

    def estado_label(self):
        if not self.check_in:
            return "Sin entrada"
        if not self.check_out:
            return "Dentro"
        return "Completada"


class LeaveRequest(db.Model):
    """Vacaciones y permisos del personal."""
    __tablename__ = "leave_requests"

    leave_id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("employees.employee_id"), nullable=False)
    type = db.Column(db.Enum("vacaciones", "permiso", "enfermedad", "otro"), nullable=False, default="permiso")
    start_date = db.Column(db.Date, nullable=False)
    end_date = db.Column(db.Date, nullable=False)
    reason = db.Column(db.String(255))
    status = db.Column(db.Enum("pendiente", "aprobado", "rechazado"), default="pendiente")
    created_by = db.Column(db.Integer, db.ForeignKey("users.user_id"))
    created_at = db.Column(db.DateTime, default=datetime.now)

    employee = db.relationship("Employee", backref="leaves")

    def dias(self):
        return (self.end_date - self.start_date).days + 1

    def type_label(self):
        return {
            "vacaciones": "Vacaciones",
            "permiso": "Permiso",
            "enfermedad": "Enfermedad",
            "otro": "Otro",
        }.get(self.type, self.type)

    def status_label(self):
        return {"pendiente": "Pendiente", "aprobado": "Aprobado", "rechazado": "Rechazado"}.get(self.status, self.status)


class Advance(db.Model):
    """Adelantos y prestamos de sueldo al personal."""
    __tablename__ = "advances"

    advance_id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("employees.employee_id"), nullable=False)
    date = db.Column(db.Date, nullable=False)
    amount = db.Column(db.Numeric(12, 2), nullable=False, default=0)
    kind = db.Column(db.Enum("adelanto", "prestamo"), default="adelanto")
    description = db.Column(db.String(255))
    status = db.Column(db.Enum("pendiente", "descontado"), default="pendiente")
    created_by = db.Column(db.Integer, db.ForeignKey("users.user_id"))
    created_at = db.Column(db.DateTime, default=datetime.now)

    employee = db.relationship("Employee", backref="advances")

    def kind_label(self):
        return {"adelanto": "Adelanto", "prestamo": "Préstamo"}.get(self.kind, self.kind)

    def status_label(self):
        return {"pendiente": "Pendiente", "descontado": "Descontado"}.get(self.status, self.status)
