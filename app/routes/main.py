from flask import Blueprint, jsonify, render_template, redirect, url_for, current_app, send_from_directory, request
from flask_login import login_required, current_user
from app.models import Product, Customer, Role, Category, CompanySetting, SriConfig

main_bp = Blueprint("main", __name__)


@main_bp.route("/catalogo")
def catalogo():
    """Catalogo publico de productos (sin iniciar sesion). Los clientes ven precios y consultan."""
    q = request.args.get("q", "").strip()
    cat = request.args.get("categoria", "").strip()

    query = Product.query.filter_by(active=True)
    if q:
        like = f"%{q}%"
        query = query.filter((Product.name.ilike(like)) | (Product.sku.ilike(like)) | (Product.barcode.ilike(like)))
    if cat.isdigit():
        query = query.filter(Product.category_id == int(cat))
    productos = query.order_by(Product.name).all()

    company = CompanySetting.actual()
    sri = SriConfig.actual()
    telefono = (sri.telefono if sri and sri.telefono else None)
    return render_template("catalogo.html", productos=productos,
                           categorias=Category.query.order_by(Category.name).all(),
                           company=company, telefono=telefono, q=q, selected_cat=cat)


@main_bp.route("/manifest.webmanifest")
def manifest():
    resp = send_from_directory(current_app.static_folder, "manifest.webmanifest",
                               mimetype="application/manifest+json")
    return resp


@main_bp.route("/sw.js")
def service_worker():
    resp = send_from_directory(current_app.static_folder, "sw.js",
                               mimetype="application/javascript")
    resp.headers["Service-Worker-Allowed"] = "/"
    resp.headers["Cache-Control"] = "no-cache"
    return resp


@main_bp.route("/")
def index():
    if current_user.is_authenticated:
        return redirect(url_for("main.dashboard"))
    return redirect(url_for("auth.login"))


@main_bp.route("/dashboard")
@login_required
def dashboard():
    if current_user.is_admin():
        from app.extensions import db
        from app.models import CajaDia, User
        from app.routes.cajas import _resumen_dia, _apertura_sugerida
        from app.utils import fecha_local
        hoy = fecha_local()
        usuarios_activos = User.query.filter_by(active=True).order_by(User.full_name).all()
        cajas_hoy = {c.user_id: c for c in CajaDia.query.filter_by(fecha=hoy).all()}
        cajas_abiertas = []
        puntos = []
        for u in usuarios_activos:
            caja = cajas_hoy.get(u.user_id)
            abierta = bool(caja and caja.monto_cierre is None)
            cerrada = bool(caja and caja.monto_cierre is not None)
            apertura = float(caja.monto_apertura or 0) if caja else _apertura_sugerida(u.user_id, hoy)
            cobros, gastos, _lista, esperado = _resumen_dia(u.user_id, hoy, apertura)
            if abierta:
                cajas_abiertas.append({
                    "user": u, "caja": caja, "punto": caja.punto or "—",
                    "apertura": round(apertura, 2), "cobros": round(cobros, 2),
                    "gastos": round(gastos, 2), "esperado": round(esperado, 2),
                    "color": (caja.color or u.color or ""),
                })
            puntos.append({
                "user": u, "caja": caja, "abierta": abierta, "cerrada": cerrada,
                "punto": caja.punto if caja and caja.punto else "—",
                "apertura": round(apertura, 2),
            })
        return render_template("dashboard_admin.html", user=current_user,
                               cajas_abiertas=cajas_abiertas, puntos=puntos, hoy=hoy.isoformat())
    return render_template("dashboard_personal.html", user=current_user)
