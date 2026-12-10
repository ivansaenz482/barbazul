import os
from flask import (Blueprint, render_template, redirect, url_for, flash, send_file,
                   abort, request)
from flask_login import login_required
from werkzeug.utils import secure_filename

from app.backup_utils import create_backup, list_backups, _backup_folder
from app.reset_utils import (conteos, facturas_autorizadas, crear_respaldo_json,
                             vaciar, CONSERVAR, tablas_a_borrar, ETIQUETAS)
from app.utils import role_required

backups_bp = Blueprint("backups", __name__, url_prefix="/respaldos")


@backups_bp.route("/")
@login_required
@role_required("administrador")
def backups_page():
    backups = list_backups()
    return render_template("backups_page.html", backups=backups)


@backups_bp.route("/nuevo", methods=["POST"])
@login_required
@role_required("administrador")
def backup_new():
    ok, mensaje, _ = create_backup()
    flash(mensaje, "success" if ok else "danger")
    return redirect(url_for("backups.backups_page"))


@backups_bp.route("/<path:filename>/descargar")
@login_required
@role_required("administrador")
def backup_download(filename):
    filename = secure_filename(filename)
    folder = _backup_folder()
    filepath = os.path.join(folder, filename)

    # Evitar descargar archivos fuera de la carpeta de respaldos
    if not os.path.abspath(filepath).startswith(os.path.abspath(folder)) or not os.path.isfile(filepath):
        abort(404)

    return send_file(filepath, as_attachment=True, download_name=filename)


@backups_bp.route("/<path:filename>/eliminar", methods=["POST"])
@login_required
@role_required("administrador")
def backup_delete(filename):
    filename = secure_filename(filename)
    folder = _backup_folder()
    filepath = os.path.join(folder, filename)

    if os.path.abspath(filepath).startswith(os.path.abspath(folder)) and os.path.isfile(filepath):
        os.remove(filepath)
        flash(f"Respaldo '{filename}' eliminado.", "info")
    else:
        flash("Ese respaldo no existe.", "danger")

    return redirect(url_for("backups.backups_page"))


# =====================================================================
# DEJAR EL SISTEMA EN CERO (para migrar desde otro sistema)
# =====================================================================

@backups_bp.route("/base-cero")
@login_required
@role_required("administrador")
def base_cero():
    todos = conteos()
    filas = []
    for tabla in tablas_a_borrar():
        total = todos.get(tabla)
        if total:
            filas.append({"tabla": tabla, "etiqueta": ETIQUETAS.get(tabla, tabla.replace("_", " ").title()),
                          "total": total})
    filas.sort(key=lambda f: (-f["total"], f["etiqueta"]))
    return render_template(
        "base_cero.html",
        filas=filas,
        conservar=[ETIQUETAS.get(t, t) for t in sorted(CONSERVAR)],
        autorizadas=facturas_autorizadas(),
        total_registros=sum(f["total"] for f in filas),
    )


@backups_bp.route("/base-cero/respaldo")
@login_required
@role_required("administrador")
def base_cero_respaldo():
    """Descarga un JSON con TODA la base antes de borrar."""
    ruta = crear_respaldo_json(_backup_folder())
    return send_file(ruta, as_attachment=True, download_name=os.path.basename(ruta))


@backups_bp.route("/base-cero", methods=["POST"])
@login_required
@role_required("administrador")
def base_cero_ejecutar():
    if (request.form.get("confirmacion") or "").strip() != "BORRAR":
        flash("Escribe BORRAR en mayúsculas para confirmar.", "danger")
        return redirect(url_for("backups.base_cero"))

    if request.form.get("respaldo_descargado") != "on":
        flash("Primero descarga el respaldo y marca la casilla de confirmación.", "danger")
        return redirect(url_for("backups.base_cero"))

    if facturas_autorizadas():
        flash("Hay facturas autorizadas por el SRI: no se puede reiniciar la numeración.", "danger")
        return redirect(url_for("backups.base_cero"))

    # Respaldo del lado del servidor antes de borrar (JSON, siempre disponible).
    try:
        crear_respaldo_json(_backup_folder())
    except Exception:  # noqa: BLE001
        flash("No se pudo crear el respaldo del servidor. No se borró nada.", "danger")
        return redirect(url_for("backups.base_cero"))

    borradas = vaciar()
    flash(f"Base de datos en cero: {len(borradas)} tabla(s) vaciadas. "
          "La primera factura será 001-001-000000001.", "success")
    return redirect(url_for("backups.base_cero"))
