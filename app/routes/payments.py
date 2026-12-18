from datetime import date
from decimal import Decimal, InvalidOperation

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app.extensions import db
from app.models import Cliente, METODOS_PAGO, Pago
from app.services.panel import registrar_pago

payments_bp = Blueprint("payments", __name__, url_prefix="/pagos")


@payments_bp.route("/")
@login_required
def index():
    q = (request.args.get("q") or "").strip()
    mes = (request.args.get("mes") or "").strip()  # YYYY-MM

    query = Pago.query.join(Cliente)
    if q:
        patron = f"%{q}%"
        query = query.filter(db.or_(
            Cliente.nombre_comercial.ilike(patron),
            Cliente.ruc.ilike(patron),
            Pago.referencia.ilike(patron),
        ))
    if len(mes) == 7 and mes[4] == "-":
        try:
            anio, m = int(mes[:4]), int(mes[5:7])
            inicio = date(anio, m, 1)
            fin = date(anio + (1 if m == 12 else 0), 1 if m == 12 else m + 1, 1)
            query = query.filter(Pago.fecha_pago >= inicio, Pago.fecha_pago < fin)
        except ValueError:
            mes = ""

    pagos = query.order_by(Pago.fecha_pago.desc(), Pago.id.desc()).limit(400).all()
    clientes = Cliente.query.filter(Cliente.estado != "cancelado").order_by(
        Cliente.nombre_comercial.asc()
    ).all()
    return render_template(
        "payments/list.html",
        pagos=pagos,
        clientes=clientes,
        q=q, mes=mes,
        total=round(sum(float(p.monto or 0) for p in pagos), 2),
        metodos=METODOS_PAGO,
        hoy=date.today().isoformat(),
    )


@payments_bp.route("/nuevo", methods=["POST"])
@login_required
def nuevo():
    cliente_id = request.form.get("cliente_id", type=int)
    cliente = db.session.get(Cliente, cliente_id) if cliente_id else None
    if not cliente:
        flash("Selecciona un cliente válido.", "danger")
        return redirect(url_for("payments.index"))
    try:
        monto = Decimal((request.form.get("monto") or "0").replace(",", "."))
        if monto <= 0:
            raise InvalidOperation
    except InvalidOperation:
        flash("Ingresa un monto válido mayor a 0.", "danger")
        return redirect(url_for("payments.index"))

    metodo = request.form.get("metodo") or "transferencia"
    if metodo not in METODOS_PAGO:
        metodo = "transferencia"
    registrar_pago(
        cliente,
        monto,
        request.form.get("fecha_pago") or date.today(),
        metodo,
        referencia=request.form.get("referencia"),
        notas=request.form.get("notas"),
        admin=current_user,
    )
    flash(f"Pago registrado para {cliente.nombre_comercial}.", "success")
    return redirect(url_for("clients.detail", cliente_id=cliente.id))
