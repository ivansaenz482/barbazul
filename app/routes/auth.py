from datetime import datetime

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required, login_user, logout_user

from app.extensions import db
from app.models import Admin
from app.services.panel import registrar_actividad

auth_bp = Blueprint("auth", __name__)


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("dashboard.panel"))

    if request.method == "POST":
        email = (request.form.get("email") or "").strip().lower()
        password = request.form.get("password") or ""
        recordar = request.form.get("recordar") == "on"
        admin = Admin.query.filter(db.func.lower(Admin.email) == email).first()
        if admin and admin.activo and admin.check_password(password):
            login_user(admin, remember=recordar)
            admin.ultimo_acceso = datetime.now()
            registrar_actividad(admin, "login", "Ingreso al Panel Maestro")
            db.session.commit()
            flash(f"Bienvenido de nuevo, {admin.nombre.split()[0]}.", "success")
            siguiente = request.args.get("next") or ""
            if (siguiente.startswith("/") and not siguiente.startswith("//")
                    and "\\" not in siguiente and not siguiente.startswith("/\\")):
                return redirect(siguiente)
            return redirect(url_for("dashboard.panel"))
        flash("Correo o contraseña incorrectos.", "danger")

    return render_template("login.html", hay_admin=Admin.query.first() is not None)


@auth_bp.route("/setup", methods=["GET", "POST"])
def setup():
    """Primer uso: crea el administrador inicial solo si no existe ninguno."""
    if Admin.query.first():
        flash("El panel ya está configurado. Inicia sesión.", "info")
        return redirect(url_for("auth.login"))

    valores = {"nombre": "", "email": ""}
    if request.method == "POST":
        nombre = (request.form.get("nombre") or "").strip()
        email = (request.form.get("email") or "").strip().lower()
        password = request.form.get("password") or ""
        confirmar = request.form.get("confirmar") or ""
        valores = {"nombre": nombre, "email": email}
        errores = []
        if len(nombre) < 3:
            errores.append("Escribe tu nombre completo.")
        if "@" not in email or "." not in email.split("@")[-1]:
            errores.append("Escribe un correo válido.")
        if len(password) < 8:
            errores.append("La contraseña debe tener al menos 8 caracteres.")
        if password != confirmar:
            errores.append("Las contraseñas no coinciden.")
        if Admin.query.filter(db.func.lower(Admin.email) == email).first():
            errores.append("Ese correo ya está registrado.")
        if errores:
            for e in errores:
                flash(e, "danger")
        else:
            admin = Admin(nombre=nombre, email=email, activo=True)
            admin.set_password(password)
            db.session.add(admin)
            db.session.flush()
            registrar_actividad(admin, "setup", "Creó la cuenta de administrador del panel")
            db.session.commit()
            flash("Cuenta creada. Ya puedes iniciar sesión.", "success")
            return redirect(url_for("auth.login"))

    return render_template("setup.html", valores=valores)


@auth_bp.route("/salir", methods=["POST"])
@login_required
def logout():
    admin = current_user
    registrar_actividad(admin, "logout", "Salió del Panel Maestro")
    db.session.commit()
    logout_user()
    flash("Sesión cerrada correctamente.", "info")
    return redirect(url_for("auth.login"))
