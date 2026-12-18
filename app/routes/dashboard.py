from datetime import date, timedelta
from decimal import Decimal

from flask import Blueprint, redirect, render_template, url_for
from flask_login import current_user, login_required

from app.extensions import db
from app.models import Actividad, Cliente, Pago, PLANES
from app.services.panel import add_months, resumen_clientes

dashboard_bp = Blueprint("dashboard", __name__)

MESES_CORTOS = ["ene", "feb", "mar", "abr", "may", "jun",
                "jul", "ago", "sep", "oct", "nov", "dic"]


@dashboard_bp.route("/")
def index():
    if current_user.is_authenticated:
        return redirect(url_for("dashboard.panel"))
    return redirect(url_for("auth.login"))


def _orden_prioridad(cliente):
    prioridad = {
        "vencido": 0,
        "por_vencer": 1,
        "sin_fecha": 2,
        "al_dia": 3,
        "cancelado": 4,
    }.get(cliente.estado_pago, 5)
    activo = 0 if cliente.estado in ("activo", "prueba") else 1
    return (activo, prioridad, cliente.proximo_pago or date.max, cliente.nombre_comercial.lower())


@dashboard_bp.route("/panel")
@login_required
def panel():
    hoy = date.today()
    clientes = Cliente.query.all()
    resumen = resumen_clientes()

    inicio_mes = hoy.replace(day=1)
    pagos_mes = Pago.query.filter(Pago.fecha_pago >= inicio_mes, Pago.fecha_pago <= hoy).all()
    ingresos_mes = round(sum(float(p.monto or 0) for p in pagos_mes), 2)

    # Ingresos de los ultimos 6 meses para la grafica
    meses = []
    cursor = inicio_mes
    for _ in range(6):
        meses.append(cursor)
        cursor = add_months(cursor, -1)
    meses.reverse()
    labels_grafica = []
    datos_grafica = []
    for m in meses:
        fin = add_months(m, 1)
        total = db.session.query(db.func.coalesce(db.func.sum(Pago.monto), 0)).filter(
            Pago.fecha_pago >= m, Pago.fecha_pago < fin
        ).scalar()
        labels_grafica.append(f"{MESES_CORTOS[m.month - 1]} {str(m.year)[2:]}")
        datos_grafica.append(round(float(total or 0), 2))

    # Distribucion por plan (solo activos y pruebas)
    planes = {}
    for clave in PLANES:
        planes[clave] = sum(
            1 for c in clientes
            if c.plan == clave and c.estado in ("activo", "prueba")
        )
    if not any(planes.values()):
        planes = {"mensual": 1, "anual": 0, "personalizado": 0}

    # Sistemas y alertas
    estados_sistema = {"online": 0, "offline": 0, "desactualizado": 0, "sin_datos": 0}
    for c in clientes:
        if c.estado != "cancelado":
            estados_sistema[c.estado_sistema] = estados_sistema.get(c.estado_sistema, 0) + 1

    vigentes = [c for c in clientes if c.estado in ("activo", "prueba")]
    vencidos = sorted(
        [c for c in vigentes if c.proximo_pago and c.proximo_pago < hoy],
        key=lambda c: c.proximo_pago,
    )
    por_vencer = sorted(
        [c for c in vigentes if c.proximo_pago and hoy <= c.proximo_pago <= hoy + timedelta(days=7)],
        key=lambda c: c.proximo_pago,
    )
    offline = [c for c in vigentes if c.estado_sistema == "offline"]

    clientes_ordenados = sorted(clientes, key=_orden_prioridad)
    pagos_recientes = (
        Pago.query.order_by(Pago.fecha_pago.desc(), Pago.id.desc()).limit(6).all()
    )
    actividad = (
        Actividad.query.order_by(Actividad.creado_en.desc(), Actividad.id.desc()).limit(7).all()
    )

    return render_template(
        "dashboard.html",
        resumen=resumen,
        ingresos_mes=ingresos_mes,
        pagos_mes_count=len(pagos_mes),
        clientes_total=resumen["total"],
        vencidos=vencidos,
        por_vencer=por_vencer,
        offline=offline,
        estados_sistema=estados_sistema,
        clientes=clientes_ordenados[:8],
        pagos_recientes=pagos_recientes,
        actividad=actividad,
        labels_grafica=labels_grafica,
        datos_grafica=datos_grafica,
        planes=planes,
    )
