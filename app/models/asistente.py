from datetime import datetime

from app.extensions import db


class AsistenteConversacion(db.Model):
    """Cada pregunta hecha a MEGAN y su respuesta (para mejorar y medir uso)."""
    __tablename__ = "asistente_conversaciones"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.user_id"))
    pregunta = db.Column(db.String(500), nullable=False)
    respuesta = db.Column(db.Text)
    modo = db.Column(db.String(20), default="local")   # local | ia | aprendido
    herramientas = db.Column(db.String(200))
    util = db.Column(db.Boolean)                        # feedback del usuario
    created_at = db.Column(db.DateTime, default=datetime.now, index=True)

    user = db.relationship("User")

    def util_label(self):
        if self.util is None:
            return "Sin calificar"
        return "Útil" if self.util else "No útil"


class AsistenteConocimiento(db.Model):
    """Respuestas aprobadas por el negocio: MEGAN las usa y aprende de ellas."""
    __tablename__ = "asistente_conocimiento"

    id = db.Column(db.Integer, primary_key=True)
    pregunta = db.Column(db.String(300), nullable=False)
    respuesta = db.Column(db.Text, nullable=False)
    activo = db.Column(db.Boolean, default=True)
    usos = db.Column(db.Integer, default=0)
    creado_por = db.Column(db.Integer, db.ForeignKey("users.user_id"))
    created_at = db.Column(db.DateTime, default=datetime.now)
    updated_at = db.Column(db.DateTime, default=datetime.now, onupdate=datetime.now)

    autor = db.relationship("User")
