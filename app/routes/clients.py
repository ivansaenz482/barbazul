import random
import secrets
from datetime import date
from decimal import Decimal, InvalidOperation

from flask import (Blueprint, abort, flash, redirect, render_template, request,
                   url_for)
from flask_login import current_user, login_required

from app.extensions import db
from app.models import (Actividad, Cliente, ESTADOS_CLIENTE, Metrica, Pago,
                        PALETA, PLANES)
from app.services.panel import (add_months, enviar_control, meses_por_plan,
                                parse_fecha, registrar_actividad, registrar_pago,
                                sincronizar_cliente)

clients_bp = Blueprint("clients", __name__, url_prefix="/clientes")


def _valores_iniciales(cliente=None):
    if cliente and cliente.id:
        return {
            "nombre_comercial": cliente.nombre_comercial or "",
            "razon_social": cliente.razon_social or "",
            "ruc": cliente.ruc or "",
            "contacto_nombre": cliente.contacto_nombre or "",
            "contacto_email": cliente.contacto_email or "",
            "contacto_telefono": cliente.contacto_telefono or "",
            "direccion": cliente.direccion or "",
            "plan": cliente.plan or "mensual",
            "precio": f"{float(cliente.precio or 0):.2f}",
            "fecha_inicio": cliente.fecha_inicio.isoformat() if cliente.fecha_inicio else "",
            "proximo_pago": cliente.proximo_pago.isoformat() if cliente.proximo_pago else "",
            "estado": cliente.estado or "activo",
            "app_url": cliente.app_url or "",
            "metricas_token": cliente.metricas_token or "",
            "control_token": cliente.control_token or "",
            "color": cliente.color or "#0E7490",
            "notas": cliente.notas or "",
        }
    hoy = date.today()
    return {
        "nombre_comercial": "",
        "razon_social": "",
        "ruc": "",
        "contacto_nombre": "",
        "contacto_email": "",
        "contacto_telefono": "",
        "direccion": "",
        "plan": "mensual",
        "precio": "32.00",
        "fecha_inicio": hoy.isoformat(),
        "proximo_pago": add_months(hoy, 1).isoformat(),
        "estado": "activo",
        "app_url": "",
        "metricas_token": "",
        "control_token": "",
        "color": random.choice(PALETA),
        "notas": "",
    }


def _normalizar_url(url):
    url = (url or "").strip().rstrip("/")
    if not url:
        return None
    if not url.lower().startswith(("http://", "https://")):
        url = "https://" + url
    return url[:250]


def _guardar_desde_form(cliente, es_nuevo):
    form = request.form
    errores = []

    nombre = (form.get("nombre_comercial") or "").strip()
    if not nombre:
        errores.append("El nombre comercial es obligatorio.")

    plan = (form.get("plan") or "mensual").strip()
    if plan not in PLANES:
        plan = "mensual"

    estado = (form.get("estado") or "activo").strip()
    if estado not in ESTADOS_CLIENTE:
        estado = "activo"

    precio_texto = (form.get("precio") or "").strip().replace(",", ".")
    if not precio_texto:
        precio_texto = "335" if plan == "anual" else "32"
    try:
        precio = Decimal(precio_texto).quantize(Decimal("0.01"))
        if precio < 0:
            raise InvalidOperation
    except InvalidOperation:
        errores.append("El precio debe ser un número válido.")
        precio = Decimal("0.00")

    fecha_inicio = parse_fecha(form.get("fecha_inicio")) or date.today()
    proximo_pago = parse_fecha(form.get("proximo_pago"))
    if not proximo_pago:
        base = cliente.proximo_pago if (not es_nuevo and cliente.proximo_pago) else fecha_inicio
        proximo_pago = add_months(base, meses_por_plan(plan))

    color = (form.get("color") or "").strip()
    if color not in PALETA:
        color = random.choice(PALETA)

    token = (form.get("metricas_token") or "").strip()
    if not token:
        if es_nuevo or not cliente.metricas_token:
            token = secrets.token_urlsafe(32)
        else:
            token = cliente.metricas_token

    token_control = (form.get("control_token") or "").strip()
    if not token_control:
        if es_nuevo or not cliente.control_token:
            token_control = secrets.token_urlsafe(32)
        else:
            token_control = cliente.control_token

    if errores:
        for e in errores:
            flash(e, "danger")
        return False

    if es_nuevo:
        cliente.color = color
        db.session.add(cliente)

    cliente.nombre_comercial = nombre[:150]
    cliente.razon_social = (form.get("razon_social") or "").strip()[:200] or None
    cliente.ruc = (form.get("ruc") or "").strip()[:20] or None
    cliente.contacto_nombre = (form.get("contacto_nombre") or "").strip()[:120] or None
    cliente.contacto_email = (form.get("contacto_email") or "").strip()[:120] or None
    cliente.contacto_telefono = (form.get("contacto_telefono") or "").strip()[:30] or None
    cliente.direccion = (form.get("direccion") or "").strip()[:250] or None
    cliente.plan = plan
    cliente.precio = precio
    cliente.fecha_inicio = fecha_inicio
    cliente.proximo_pago = proximo_pago
    cliente.estado = estado
    cliente.app_url = _normalizar_url(form.get("app_url"))
    cliente.metricas_token = token[:128]
    cliente.control_token = token_control[:128]
    if es_nuevo:
        cliente.modo_sistema = "activo"
    cliente.notas = (form.get("notas") or "").strip() or None

    accion = "cliente_creado" if es_nuevo else "cliente_actualizado"
    registrar_actividad(
        current_user, accion, f"{cliente.nombre_comercial}", cliente_id=cliente.id
    )
    db.session.commit()
    return True


@clients_bp.route("/")
@login_required
def index():
    q = (request.args.get("q") or "").strip()
    estado = (request.args.get("estado") or "").strip()
    plan = (request.args.get("plan") or "").strip()

    query = Cliente.query
    if q:
        patron = f"%{q}%"
        query = query.filter(db.or_(
            Cliente.nombre_comercial.ilike(patron),
            Cliente.razon_social.ilike(patron),
            Cliente.ruc.ilike(patron),
            Cliente.contacto_nombre.ilike(patron),
            Cliente.contacto_email.ilike(patron),
        ))
    if estado in ESTADOS_CLIENTE:
        query = query.filter(Cliente.estado == estado)
    if plan in PLANES:
        query = query.filter(Cliente.plan == plan)

    clientes = query.order_by(Cliente.nombre_comercial.asc()).all()
    return render_template(
        "clients/list.html",
        clientes=clientes,
        q=q, estado=estado, plan=plan,
        plan_total=Cliente.query.count(),
        planes=PLANES, estados=ESTADOS_CLIENTE,
    )


@clients_bp.route("/nuevo", methods=["GET", "POST"])
@login_required
def nuevo():
    cliente = Cliente()
    valores = _valores_iniciales()
    if request.method == "POST":
        valores = {k: request.form.get(k, "") for k in valores}
        if _guardar_desde_form(cliente, es_nuevo=True):
            flash(f"Cliente «{cliente.nombre_comercial}» creado correctamente.", "success")
            return redirect(url_for("clients.detail", cliente_id=cliente.id))
        valores["color"] = request.form.get("color") or valores.get("color") or "#0E7490"
    return render_template(
        "clients/form.html", cliente=cliente, valores=valores, es_nuevo=True,
        planes=PLANES, estados=ESTADOS_CLIENTE, paleta=PALETA,
    )


@clients_bp.route("/<int:cliente_id>/editar", methods=["GET", "POST"])
@login_required
def editar(cliente_id):
    cliente = db.session.get(Cliente, cliente_id) or abort(404)
    valores = _valores_iniciales(cliente)
    if request.method == "POST":
        valores = {k: request.form.get(k, "") for k in valores}
        if _guardar_desde_form(cliente, es_nuevo=False):
            flash("Cambios guardados.", "success")
            return redirect(url_for("clients.detail", cliente_id=cliente.id))
        valores["color"] = request.form.get("color") or cliente.color or "#0E7490"
    return render_template(
        "clients/form.html", cliente=cliente, valores=valores, es_nuevo=False,
        planes=PLANES, estados=ESTADOS_CLIENTE, paleta=PALETA,
    )


@clients_bp.route("/<int:cliente_id>")
@login_required
def detail(cliente_id):
    cliente = db.session.get(Cliente, cliente_id) or abort(404)
    metricas = (
        Metrica.query.filter_by(cliente_id=cliente.id)
        .order_by(Metrica.capturada_en.desc(), Metrica.id.desc())
        .limit(30).all()
    )
    pagos = (
        Pago.query.filter_by(cliente_id=cliente.id)
        .order_by(Pago.fecha_pago.desc(), Pago.id.desc()).all()
    )
    actividad = (
        Actividad.query.filter_by(cliente_id=cliente.id)
        .order_by(Actividad.creado_en.desc()).limit(12).all()
    )
    return render_template(
        "clients/detail.html",
        cliente=cliente, metricas=metricas, ultima=metricas[0] if metricas else None,
        pagos=pagos, actividad=actividad,
        total_pagado=round(sum(float(p.monto or 0) for p in pagos), 2),
        estados=ESTADOS_CLIENTE,
    )


@clients_bp.route("/<int:cliente_id>/pago", methods=["POST"])
@login_required
def registrar_pago_cliente(cliente_id):
    cliente = db.session.get(Cliente, cliente_id) or abort(404)
    try:
        monto = Decimal((request.form.get("monto") or "0").replace(",", "."))
        if monto <= 0:
            raise InvalidOperation
    except InvalidOperation:
        flash("Ingresa un monto válido mayor a 0.", "danger")
        return redirect(url_for("clients.detail", cliente_id=cliente.id))

    fecha_pago = parse_fecha(request.form.get("fecha_pago")) or date.today()
    metodo = request.form.get("metodo") or "transferencia"
    if metodo not in ("transferencia", "efectivo", "tarjeta", "paypal", "otro"):
        metodo = "transferencia"
    pago = registrar_pago(
        cliente, monto, fecha_pago, metodo,
        referencia=request.form.get("referencia"),
        notas=request.form.get("notas"),
        admin=current_user,
    )
    flash(
        f"Pago de ${float(pago.monto):,.2f} registrado. Próximo pago: "
        f"{pago.periodo_hasta.strftime('%d/%m/%Y') if pago.periodo_hasta else '—'}.",
        "success",
    )
    return redirect(url_for("clients.detail", cliente_id=cliente.id))


@clients_bp.route("/<int:cliente_id>/estado", methods=["POST"])
@login_required
def cambiar_estado(cliente_id):
    cliente = db.session.get(Cliente, cliente_id) or abort(404)
    nuevo_estado = (request.form.get("estado") or "").strip()
    if nuevo_estado not in ESTADOS_CLIENTE:
        flash("Estado no válido.", "danger")
        return redirect(url_for("clients.detail", cliente_id=cliente.id))
    anterior = cliente.estado
    cliente.estado = nuevo_estado
    registrar_actividad(
        current_user, "estado_cliente",
        f"{cliente.nombre_comercial}: {ESTADOS_CLIENTE.get(anterior, anterior)} → "
        f"{ESTADOS_CLIENTE.get(nuevo_estado, nuevo_estado)}",
        cliente_id=cliente.id,
    )
    db.session.commit()
    flash(f"Estado actualizado a «{ESTADOS_CLIENTE[nuevo_estado]}».", "success")
    return redirect(url_for("clients.detail", cliente_id=cliente.id))


@clients_bp.route("/<int:cliente_id>/sincronizar", methods=["POST"])
@login_required
def sincronizar(cliente_id):
    cliente = db.session.get(Cliente, cliente_id) or abort(404)
    m = sincronizar_cliente(cliente)
    if m.ok:
        flash("Métricas del sistema actualizadas correctamente.", "success")
    else:
        flash(f"No se pudo obtener las métricas: {m.mensaje_error}", "danger")
    return redirect(url_for("clients.detail", cliente_id=cliente.id))


@clients_bp.route("/<int:cliente_id>/token", methods=["POST"])
@login_required
def regenerar_token(cliente_id):
    cliente = db.session.get(Cliente, cliente_id) or abort(404)
    cliente.metricas_token = secrets.token_urlsafe(32)
    registrar_actividad(
        current_user, "token_regenerado",
        f"Token de métricas regenerado para {cliente.nombre_comercial}",
        cliente_id=cliente.id,
    )
    db.session.commit()
    flash(
        "Token regenerado. Copia el nuevo token y actualiza la variable "
        "METRICAS_TOKEN en el sistema del cliente.",
        "warning",
    )
    return redirect(url_for("clients.detail", cliente_id=cliente.id))


@clients_bp.route("/<int:cliente_id>/control", methods=["POST"])
@login_required
def controlar(cliente_id):
    """Envía al sistema del cliente la orden de reactivar, solo lectura o suspender."""
    cliente = db.session.get(Cliente, cliente_id) or abort(404)
    accion = (request.form.get("accion") or "").strip().lower()
    if accion not in ("reactivar", "solo_lectura", "suspender"):
        flash("Acción de control no válida.", "danger")
        return redirect(url_for("clients.detail", cliente_id=cliente.id))

    ok, detalle = enviar_control(
        cliente, accion, request.form.get("mensaje") or "", admin=current_user
    )
    if ok:
        flash(detalle, "success")
    else:
        flash(f"No se pudo cambiar el modo del sistema: {detalle}", "danger")
    return redirect(url_for("clients.detail", cliente_id=cliente.id))


@clients_bp.route("/<int:cliente_id>/control-token", methods=["POST"])
@login_required
def regenerar_control_token(cliente_id):
    cliente = db.session.get(Cliente, cliente_id) or abort(404)
    cliente.control_token = secrets.token_urlsafe(32)
    registrar_actividad(
        current_user, "control_token_regenerado",
        f"Token de control regenerado para {cliente.nombre_comercial}",
        cliente_id=cliente.id,
    )
    db.session.commit()
    flash(
        "Token de control regenerado. Copia el nuevo token y actualiza la variable "
        "CONTROL_TOKEN en el sistema del cliente.",
        "warning",
    )
    return redirect(url_for("clients.detail", cliente_id=cliente.id))
