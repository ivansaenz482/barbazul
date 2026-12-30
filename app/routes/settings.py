import os
import os
import uuid
from datetime import date

from flask import (Blueprint, render_template, request, redirect, url_for,
                   flash, current_app, send_file, abort)
from flask_login import login_required
from werkzeug.utils import secure_filename

from app.extensions import db
from app.models import CompanySetting, User, CajaDia
from app.utils import role_required, resolver_ruta_upload, normalizar_color

settings_bp = Blueprint("settings", __name__, url_prefix="/configuracion")


def _allowed_logo(filename):
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    return ext in current_app.config["ALLOWED_LOGO_EXTENSIONS"]


@settings_bp.route("/")
@login_required
@role_required("administrador")
def settings_page():
    from app.utils import FONDOS_SISTEMA
    company = CompanySetting.actual()
    usuarios = User.query.order_by(User.full_name).all()
    cajas_hoy = CajaDia.query.filter_by(fecha=date.today()).order_by(CajaDia.id).all()
    logo_etiqueta_disponible = bool(
        company and company.etiqueta_logo_path
        and resolver_ruta_upload(company.etiqueta_logo_path, current_app.config["LOGO_FOLDER"])
    )
    return render_template("settings_page.html", company=company, fondos=FONDOS_SISTEMA,
                           usuarios=usuarios, cajas_hoy=cajas_hoy,
                           logo_etiqueta_disponible=logo_etiqueta_disponible)


@settings_bp.route("/nombre", methods=["POST"])
@login_required
@role_required("administrador")
def save_name():
    company = CompanySetting.actual()
    if not company:
        company = CompanySetting()
        db.session.add(company)
    company.system_name = request.form.get("system_name", "").strip() or None
    db.session.commit()
    flash("Nombre del sistema actualizado.", "success")
    return redirect(url_for("settings.settings_page"))


@settings_bp.route("/colores-usuarios", methods=["POST"])
@login_required
@role_required("administrador")
def save_colores_usuarios():
    """El administrador asigna un color a cada usuario y a cada caja abierta hoy."""
    for u in User.query.all():
        if f"color_{u.user_id}_reset" in request.form:
            u.color = None
        elif f"color_{u.user_id}" in request.form:
            color = normalizar_color(request.form.get(f"color_{u.user_id}"))
            if color:
                u.color = color
    for caja in CajaDia.query.filter(CajaDia.fecha == date.today()).all():
        if f"color_caja_{caja.id}_reset" in request.form:
            caja.color = None
        elif f"color_caja_{caja.id}" in request.form:
            color = normalizar_color(request.form.get(f"color_caja_{caja.id}"))
            if color:
                caja.color = color
    db.session.commit()
    flash("Colores de usuarios y cajas actualizados.", "success")
    return redirect(url_for("settings.settings_page"))


@settings_bp.route("/fondo", methods=["POST"])
@login_required
@role_required("administrador")
def save_fondo():
    from app.utils import FONDOS_SISTEMA
    company = CompanySetting.actual()
    if not company:
        company = CompanySetting()
        db.session.add(company)
    fondo = (request.form.get("color_fondo") or "").strip()
    if fondo not in FONDOS_SISTEMA:
        fondo = "azul"
    company.color_fondo = fondo
    db.session.commit()
    flash("Color de fondo actualizado.", "success")
    return redirect(url_for("settings.settings_page"))


@settings_bp.route("/venta-sin-stock", methods=["POST"])
@login_required
@role_required("administrador")
def save_venta_sin_stock():
    company = CompanySetting.actual()
    if not company:
        company = CompanySetting()
        db.session.add(company)
    company.permitir_venta_sin_stock = request.form.get("permitir_venta_sin_stock") == "on"
    db.session.commit()
    if company.permitir_venta_sin_stock:
        flash("Configuración guardada: ahora SÍ se puede vender sin stock (con advertencia).", "success")
    else:
        flash("Configuración guardada: NO se puede vender sin stock suficiente.", "success")
    return redirect(url_for("settings.settings_page"))


@settings_bp.route("/fidelidad", methods=["POST"])
@login_required
@role_required("administrador")
def save_fidelidad():
    company = CompanySetting.actual()
    if not company:
        company = CompanySetting()
        db.session.add(company)
    try:
        company.puntos_por_dolar = max(0, int(request.form.get("puntos_por_dolar") or 0))
    except (ValueError, TypeError):
        company.puntos_por_dolar = 1
    try:
        vp = float(request.form.get("valor_punto") or 0)
        company.valor_punto = max(0.0, vp)
    except (ValueError, TypeError):
        company.valor_punto = 0.01
    db.session.commit()
    flash("Configuración de puntos de fidelidad guardada.", "success")
    return redirect(url_for("settings.settings_page"))


@settings_bp.route("/cedula-api", methods=["POST"])
@login_required
@role_required("administrador")
def save_cedula_api():
    company = CompanySetting.actual()
    if not company:
        company = CompanySetting()
        db.session.add(company)
    company.cedula_api_url = request.form.get("cedula_api_url", "").strip() or None
    company.cedula_api_token = request.form.get("cedula_api_token", "").strip() or None
    company.cedula_api_header = request.form.get("cedula_api_header", "").strip() or "Authorization"
    db.session.commit()
    flash("Configuración de la API de cédula/RUC guardada.", "success")
    return redirect(url_for("settings.settings_page"))


@settings_bp.route("/logo", methods=["GET"])
@login_required
def company_logo():
    company = CompanySetting.actual()
    ruta = resolver_ruta_upload(company.logo_path, current_app.config["LOGO_FOLDER"]) if company else None
    if not ruta:
        abort(404)
    return send_file(ruta)


@settings_bp.route("/logo/subir", methods=["POST"])
@login_required
@role_required("administrador")
def logo_upload():
    file = request.files.get("logo")
    if not file or not file.filename:
        flash("Selecciona una imagen para el logo.", "danger")
        return redirect(url_for("settings.settings_page"))

    if not _allowed_logo(file.filename):
        flash("Formato no permitido. Usa PNG, JPG, JPEG, WEBP o GIF.", "danger")
        return redirect(url_for("settings.settings_page"))

    os.makedirs(current_app.config["LOGO_FOLDER"], exist_ok=True)
    filename = secure_filename(file.filename)
    unique_name = f"logo_{uuid.uuid4().hex}_{filename}"
    save_path = os.path.join(current_app.config["LOGO_FOLDER"], unique_name)
    file.save(save_path)

    company = CompanySetting.actual()
    if not company:
        company = CompanySetting()
        db.session.add(company)

    ruta_anterior = resolver_ruta_upload(company.logo_path, current_app.config["LOGO_FOLDER"])
    if ruta_anterior and os.path.exists(ruta_anterior):
        try:
            os.remove(ruta_anterior)
        except OSError:
            pass

    company.logo_path = save_path
    db.session.commit()
    flash("Logo actualizado correctamente.", "success")
    return redirect(url_for("settings.settings_page"))


@settings_bp.route("/logo/eliminar", methods=["POST"])
@login_required
@role_required("administrador")
def logo_delete():
    company = CompanySetting.actual()
    if company and company.logo_path:
        ruta_actual = resolver_ruta_upload(company.logo_path, current_app.config["LOGO_FOLDER"])
        if ruta_actual and os.path.exists(ruta_actual):
            try:
                os.remove(ruta_actual)
            except OSError:
                pass
        company.logo_path = None
        db.session.commit()
        flash("Logo eliminado.", "info")
    return redirect(url_for("settings.settings_page"))


# ---------------------------------------------------------------------
# Logo para etiquetas (blanco y negro, por cliente)
# ---------------------------------------------------------------------
def _procesar_logo_etiqueta_bw(img):
    """Convierte un logo a blanco/negro de alto contraste con trazo reforzado para térmica."""
    from PIL import Image, ImageOps, ImageFilter
    if img.mode in ("RGBA", "LA", "P"):
        rgba = img.convert("RGBA")
        fondo = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        fondo.alpha_composite(rgba)
        img = fondo.convert("RGB")
    else:
        img = img.convert("RGB")
    gris = img.convert("L")
    max_dim = max(gris.size)
    if max_dim <= 0:
        raise ValueError("Imagen vacía")
    # Normalizar a buena resolución para que el trazo reforzado sea nítido al imprimir
    if max_dim < 900:
        escala = 900.0 / max_dim
        gris = gris.resize((max(1, round(gris.width * escala)), max(1, round(gris.height * escala))),
                           Image.LANCZOS)
    elif max_dim > 1100:
        escala = 1100.0 / max_dim
        gris = gris.resize((max(1, round(gris.width * escala)), max(1, round(gris.height * escala))),
                           Image.LANCZOS)
    gris = ImageOps.autocontrast(gris, cutoff=0)
    gris = gris.filter(ImageFilter.UnsharpMask(radius=2.2, percent=180, threshold=2))
    # Tinta negra sobre blanco con umbral ligeramente más oscuro para no perder líneas finas
    bw = gris.point(lambda v: 0 if v < 185 else 255, mode="L")
    # Engrosar un poco el trazo negro (más resaltado y definido en impresora térmica)
    bw = bw.filter(ImageFilter.MinFilter(5))
    # Recortar márgenes blancos para que el logo ocupe el espacio disponible (mismo tamaño de etiqueta)
    bbox = ImageOps.invert(bw).getbbox()
    if bbox:
        pad = 8
        x0 = max(0, bbox[0] - pad); y0 = max(0, bbox[1] - pad)
        x1 = min(bw.width, bbox[2] + pad); y1 = min(bw.height, bbox[3] + pad)
        bw = bw.crop((x0, y0, x1, y1))
    if max(bw.size) > 900:
        bw = bw.resize((max(1, round(bw.width * 900.0 / max(bw.size))),
                        max(1, round(bw.height * 900.0 / max(bw.size)))), Image.LANCZOS)
        # Volver a negro puro tras el escalado para conservar máxima definición
        bw = bw.point(lambda v: 0 if v < 128 else 255, mode="L")
    return bw


def _convertir_logo_etiqueta_bw(file):
    """Guarda la imagen subida convertida a blanco y negro puro (PNG) reforzado."""
    from PIL import Image
    img = Image.open(file.stream)
    bw = _procesar_logo_etiqueta_bw(img)
    os.makedirs(current_app.config["LOGO_FOLDER"], exist_ok=True)
    nombre = f"etiqueta_logo_v2_{uuid.uuid4().hex}.png"
    ruta = os.path.join(current_app.config["LOGO_FOLDER"], nombre)
    bw.save(ruta, format="PNG", optimize=True)
    return ruta


@settings_bp.route("/logo-etiqueta", methods=["GET"])
@login_required
def company_logo_etiqueta():
    company = CompanySetting.actual()
    ruta = resolver_ruta_upload(company.etiqueta_logo_path, current_app.config["LOGO_FOLDER"]) if company else None
    if not ruta:
        abort(404)
    # Los logos guardados con la versión anterior se procesan una vez y se sirven reforzados
    if "_v2_" not in os.path.basename(ruta):
        ruta_mejorada = ruta + ".v2.png"
        try:
            if (not os.path.isfile(ruta_mejorada)
                    or os.path.getmtime(ruta_mejorada) < os.path.getmtime(ruta)):
                from PIL import Image
                with Image.open(ruta) as img:
                    procesado = _procesar_logo_etiqueta_bw(img)
                procesado.save(ruta_mejorada, format="PNG", optimize=True)
            ruta = ruta_mejorada
        except Exception:  # noqa: BLE001
            pass
    return send_file(ruta)


@settings_bp.route("/logo-etiqueta/subir", methods=["POST"])
@login_required
@role_required("administrador")
def logo_etiqueta_upload():
    file = request.files.get("logo_etiqueta")
    if not file or not file.filename:
        flash("Selecciona una imagen para el logo de etiquetas.", "danger")
        return redirect(url_for("settings.settings_page"))
    if not _allowed_logo(file.filename):
        flash("Formato no permitido. Usa PNG, JPG, JPEG, WEBP o GIF.", "danger")
        return redirect(url_for("settings.settings_page"))
    try:
        save_path = _convertir_logo_etiqueta_bw(file)
    except Exception:  # noqa: BLE001
        flash("No se pudo leer la imagen del logo de etiquetas.", "danger")
        return redirect(url_for("settings.settings_page"))

    company = CompanySetting.actual()
    if not company:
        company = CompanySetting()
        db.session.add(company)
    ruta_anterior = resolver_ruta_upload(company.etiqueta_logo_path, current_app.config["LOGO_FOLDER"])
    if ruta_anterior and os.path.exists(ruta_anterior):
        try:
            os.remove(ruta_anterior)
        except OSError:
            pass
    company.etiqueta_logo_path = save_path
    company.etiqueta_logo_activo = True
    db.session.commit()
    flash("Logo para etiquetas guardado en blanco y negro y activado.", "success")
    return redirect(url_for("settings.settings_page"))


@settings_bp.route("/logo-etiqueta/activar", methods=["POST"])
@login_required
@role_required("administrador")
def logo_etiqueta_activar():
    company = CompanySetting.actual()
    if not company or not company.etiqueta_logo_path:
        flash("Primero sube un logo para etiquetas.", "warning")
        return redirect(url_for("settings.settings_page"))
    company.etiqueta_logo_activo = request.form.get("etiqueta_logo_activo") == "on"
    db.session.commit()
    flash("Logo en etiquetas " + ("activado." if company.etiqueta_logo_activo else "desactivado."), "info")
    return redirect(url_for("settings.settings_page"))


@settings_bp.route("/logo-etiqueta/eliminar", methods=["POST"])
@login_required
@role_required("administrador")
def logo_etiqueta_delete():
    company = CompanySetting.actual()
    if company and company.etiqueta_logo_path:
        ruta_actual = resolver_ruta_upload(company.etiqueta_logo_path, current_app.config["LOGO_FOLDER"])
        if ruta_actual and os.path.exists(ruta_actual):
            try:
                os.remove(ruta_actual)
            except OSError:
                pass
        company.etiqueta_logo_path = None
        company.etiqueta_logo_activo = False
        db.session.commit()
        flash("Logo de etiquetas eliminado.", "info")
    return redirect(url_for("settings.settings_page"))
