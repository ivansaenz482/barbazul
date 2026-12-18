from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app.extensions import db
from app.models import Admin, Cliente, Pago, Metrica
from app.services.panel import registrar_actividad

settings_bp = Blueprint("settings", __name__, url_prefix="/configuracion")


@settings_bp.route("/", methods=["GET", "POST"])
@login_required
def index():
    if request.method == "POST":
        accion = request.form.get("accion") or ""
        if accion == "perfil":
            nombre = (request.form.get("nombre") or "").strip()
            email = (request.form.get("email") or "").strip().lower()
            if len(nombre) < 3:
                flash("El nombre debe tener al menos 3 caracteres.", "danger")
            elif "@" not in email or "." not in email.split("@")[-1]:
                flash("Escribe un correo válido.", "danger")
            else:
                existente = Admin.query.filter(
                    db.func.lower(Admin.email) == email, Admin.id != current_user.id
                ).first()
                if existente:
                    flash("Ese correo ya lo usa otro administrador.", "danger")
                else:
                    current_user.nombre = nombre
                    current_user.email = email
                    registrar_actividad(current_user, "perfil_actualizado", "Actualizó su perfil")
                    db.session.commit()
                    flash("Perfil actualizado.", "success")
            return redirect(url_for("settings.index"))

        if accion == "password":
            actual = request.form.get("actual") or ""
            nueva = request.form.get("nueva") or ""
            confirmar = request.form.get("confirmar") or ""
            if not current_user.check_password(actual):
                flash("La contraseña actual no es correcta.", "danger")
            elif len(nueva) < 8:
                flash("La nueva contraseña debe tener al menos 8 caracteres.", "danger")
            elif nueva != confirmar:
                flash("La nueva contraseña y su confirmación no coinciden.", "danger")
            else:
                current_user.set_password(nueva)
                registrar_actividad(current_user, "password_cambiada", "Cambió su contraseña")
                db.session.commit()
                flash("Contraseña actualizada correctamente.", "success")
            return redirect(url_for("settings.index"))

    return render_template(
        "settings.html",
        total_clientes=Cliente.query.count(),
        total_pagos=Pago.query.count(),
        total_metricas=Metrica.query.count(),
    )
