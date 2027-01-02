from datetime import datetime

from app.extensions import db


class BiometricDevice(db.Model):
    """Lector/programa puente autorizado para enviar marcaciones de huella."""
    __tablename__ = "biometric_devices"

    device_id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    key_hash = db.Column(db.String(64), nullable=False, unique=True, index=True)
    active = db.Column(db.Boolean, default=True, nullable=False)
    last_seen_at = db.Column(db.DateTime)
    last_ip = db.Column(db.String(45))
    created_at = db.Column(db.DateTime, default=datetime.now)
    created_by = db.Column(db.Integer, db.ForeignKey("users.user_id"))

    def esta_en_linea(self, segundos=45):
        if not self.last_seen_at:
            return False
        return (datetime.now() - self.last_seen_at).total_seconds() <= segundos


class EmployeeFingerprint(db.Model):
    """Plantilla de huella cifrada de un empleado."""
    __tablename__ = "employee_fingerprints"

    fingerprint_id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey("employees.employee_id"),
                            nullable=False, index=True)
    label = db.Column(db.String(60), nullable=False, default="Huella")
    template_enc = db.Column(db.Text, nullable=False)
    template_hash = db.Column(db.String(64), nullable=False, index=True)
    active = db.Column(db.Boolean, default=True, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.now)
    created_by = db.Column(db.Integer, db.ForeignKey("users.user_id"))

    employee = db.relationship(
        "Employee",
        backref=db.backref("fingerprints", lazy="dynamic", cascade="all, delete-orphan"),
    )
