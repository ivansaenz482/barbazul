from flask import Blueprint, jsonify, render_template, redirect, url_for, current_app, send_from_directory, request
from flask_login import login_required, current_user
from app.extensions import db
from app.models import Product, Customer, Role, Category, CompanySetting, SriConfig

main_bp = Blueprint("main", __name__)


@main_bp.route("/catalogo")
def catalogo():
    """Catalogo publico de productos (sin iniciar sesion). Los clientes ven precios y consultan."""
    q = request.args.get("q", "").strip()[:100]
    cat = request.args.get("categoria", "").strip()
    page = max(1, request.args.get("page", 1, type=int) or 1)
    por_pagina = 24

    query = Product.query.filter_by(active=True)
    if q:
        for tok in q.split()[:5]:
            like = f"%{tok}%"
            query = query.filter(db.or_(
                Product.name.ilike(like),
                Product.sku.ilike(like),
                Product.barcode.ilike(like),
                Product.brand.ilike(like),
            ))
    if cat.isdigit():
        query = query.filter(Product.category_id == int(cat))
    paginacion = query.order_by(Product.name).paginate(page=page, per_page=por_pagina, error_out=False)
    if paginacion.pages and page > paginacion.pages:
        paginacion = query.order_by(Product.name).paginate(
            page=paginacion.pages, per_page=por_pagina, error_out=False)

    company = CompanySetting.actual()
    sri = SriConfig.actual()
    telefono = (sri.telefono if sri and sri.telefono else None)
    categorias = (
        Category.query
        .join(Product, Product.category_id == Category.category_id)
        .filter(Product.active.is_(True))
        .distinct()
        .order_by(Category.name)
        .all()
    )
    return render_template("catalogo.html", productos=paginacion.items,
                           paginacion=paginacion, categorias=categorias,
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
        from app.alerts_utils import get_bodega_no_local_products
        bodega_no_local = get_bodega_no_local_products()
        return render_template("dashboard_admin.html", user=current_user,
                               cajas_abiertas=cajas_abiertas, puntos=puntos, hoy=hoy.isoformat(),
                               bodega_no_local=bodega_no_local)
    return render_template("dashboard_personal.html", user=current_user)
