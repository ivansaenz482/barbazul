from flask import Blueprint, flash, redirect, render_template, url_for
from flask_login import login_required

from app.models import Cliente
from app.services.panel import sincronizar_cliente

metrics_bp = Blueprint("metrics", __name__, url_prefix="/metricas")


@metrics_bp.route("/")
@login_required
def index():
    clientes = Cliente.query.order_by(Cliente.nombre_comercial.asc()).all()
    filas = []
    for c in clientes:
        filas.append({"cliente": c, "metrica": c.ultima_metrica})
    total = len(filas)
    online = sum(1 for f in filas if f["cliente"].estado_sistema == "online")
    offline = sum(1 for f in filas if f["cliente"].estado_sistema == "offline")
    sin_datos = sum(
        1 for f in filas
        if f["cliente"].estado_sistema in ("sin_datos", "desactualizado")
    )
    return render_template(
        "metrics/list.html",
        filas=filas, total=total, online=online, offline=offline, sin_datos=sin_datos,
    )


@metrics_bp.route("/sincronizar", methods=["POST"])
@login_required
def sync_all():
    clientes = Cliente.query.filter(
        Cliente.estado != "cancelado", Cliente.app_url.isnot(None)
    ).all()
    if not clientes:
        flash("No hay clientes con URL de sistema configurada.", "info")
        return redirect(url_for("metrics.index"))

    ok = 0
    fallos = 0
    for c in clientes:
        m = sincronizar_cliente(c)
        if m.ok:
            ok += 1
        else:
            fallos += 1
    if fallos:
        flash(f"Sincronización terminada: {ok} en línea, {fallos} con problemas.", "warning")
    else:
        flash(f"Métricas actualizadas para {ok} cliente(s).", "success")
    return redirect(url_for("metrics.index"))
