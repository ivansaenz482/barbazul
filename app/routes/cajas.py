"""
Caja por punto (usuario): el administrador asigna el fondo (apertura) de cada
caja, registra el cierre del dia, y el valor del cierre arranca la caja del
dia siguiente. Los gastos se pueden cargar a la caja de un usuario.

Incluye arqueo por denominaciones (billetes y monedas) y un acta de cierre
lista para imprimir y firmar.
"""
import json
from datetime import datetime, date, time

from flask import Blueprint, render_template, request, redirect, url_for, flash, abort
from flask_login import login_required, current_user
from sqlalchemy import func

from app.extensions import db
from app.models import User, Payment, Sale, Expense, CajaDia, CompanySetting, NotaCredito
from app.models.sales import ETIQUETAS_METODO_PAGO
from app.utils import role_required, normalizar_color, fecha_local, ahora_local
from app.audit import registrar
from app.dinero import parsear_monto, redondear, como_float, centavos

cajas_bp = Blueprint("cajas", __name__, url_prefix="/cajas")

# Denominaciones del dolar (Ecuador). (clave, valor, etiqueta, tipo)
DENOMINACIONES = [
    ("100", 100.00, "Billete de $100", "billete"),
    ("50", 50.00, "Billete de $50", "billete"),
    ("20", 20.00, "Billete de $20", "billete"),
    ("10", 10.00, "Billete de $10", "billete"),
    ("5", 5.00, "Billete de $5", "billete"),
    ("2", 2.00, "Moneda de $2", "moneda"),
    ("1", 1.00, "Moneda de $1", "moneda"),
    ("050", 0.50, "Moneda de 50 centavos", "moneda"),
    ("025", 0.25, "Moneda de 25 centavos", "moneda"),
    ("010", 0.10, "Moneda de 10 centavos", "moneda"),
    ("005", 0.05, "Moneda de 5 centavos", "moneda"),
    ("001", 0.01, "Moneda de 1 centavo", "moneda"),
]


def _rango(fecha):
    return datetime.combine(fecha, time.min), datetime.combine(fecha, time.max)


def _num(valor):
    """Lee un monto escrito por el usuario (acepta 1.234,56 y 12,50)."""
    monto = parsear_monto(valor, 0)
    return como_float(monto) if monto is not None else 0.0


def _fecha_arg(valor):
    try:
        return datetime.strptime((valor or "").strip(), "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None


def _filtro_caja_pago(user_id):
    """Pago pertenece a la caja indicada: caja_user_id del pago o, si es antiguo, quien lo registro / dueno de la venta."""
    return func.coalesce(Payment.caja_user_id, Payment.registered_by, Sale.user_id) == user_id


def _pagos_de_caja(user_id, fecha):
    ini, fin = _rango(fecha)
    return (Payment.query.join(Sale)
            .filter(_filtro_caja_pago(user_id),
                    Payment.payment_date >= ini, Payment.payment_date <= fin)
            .order_by(Payment.payment_date.asc(), Payment.payment_id.asc()).all())


def _pagos_efectivo(user_id, fecha):
    ini, fin = _rango(fecha)
    return (Payment.query.join(Sale)
            .filter(_filtro_caja_pago(user_id),
                    Payment.payment_date >= ini, Payment.payment_date <= fin,
                    Payment.payment_method == "efectivo")
            .order_by(Payment.payment_date.asc(), Payment.payment_id.asc()).all())


def _cobros_efectivo(user_id, fecha):
    return round(sum(float(p.amount or 0) for p in _pagos_efectivo(user_id, fecha)), 2)


def _resumen_metodos(user_id, fecha):
    """Totales por metodo detallado (tarjeta debito/credito, DeUna, otros bancos...), no efectivo y por vendedor."""
    pagos = _pagos_de_caja(user_id, fecha)
    totales = {}
    total_general = 0.0
    total_efectivo = 0.0
    por_vendedor = {}
    for p in pagos:
        monto = float(p.amount or 0)
        total_general += monto
        clave = p.clave_metodo_detallado()
        if clave == "efectivo":
            total_efectivo += monto
        totales[clave] = totales.get(clave, 0.0) + monto

        venta = p.sale
        if venta and venta.vendedor:
            nombre_v = venta.vendedor.name
        elif venta and venta.seller:
            nombre_v = venta.seller.full_name
        else:
            nombre_v = "Sin vendedor"
        v = por_vendedor.setdefault(nombre_v, {
            "vendedor": nombre_v, "total": 0.0, "efectivo": 0.0, "tarjeta": 0.0,
            "deuna": 0.0, "transferencia": 0.0, "otros": 0.0,
        })
        v["total"] += monto
        if clave == "efectivo":
            v["efectivo"] += monto
        elif clave.startswith("tarjeta"):
            v["tarjeta"] += monto
        elif clave == "transferencia_deuna":
            v["deuna"] += monto
        elif clave.startswith("transferencia"):
            v["transferencia"] += monto
        else:
            v["otros"] += monto

    por_metodo = {}
    for k in list(ETIQUETAS_METODO_PAGO.keys()) + sorted(k for k in totales if k not in ETIQUETAS_METODO_PAGO):
        if k in totales:
            por_metodo[k] = round(totales[k], 2)
    vendedores = []
    for v in por_vendedor.values():
        for campo in ("total", "efectivo", "tarjeta", "deuna", "transferencia", "otros"):
            v[campo] = round(v[campo], 2)
        vendedores.append(v)
    vendedores.sort(key=lambda x: (-x["total"], x["vendedor"]))
    total_general = round(total_general, 2)
    total_efectivo = round(total_efectivo, 2)
    return {
        "pagos": pagos,
        "por_metodo": por_metodo,
        "total_efectivo": total_efectivo,
        "total_no_efectivo": round(total_general - total_efectivo, 2),
        "total_general": total_general,
        "por_vendedor": vendedores,
    }


def _cobros_por_metodo(user_id, fecha):
    return _resumen_metodos(user_id, fecha)["por_metodo"]


def _gastos_caja(user_id, fecha):
    gs = (Expense.query
          .filter(Expense.caja_user_id == user_id, Expense.expense_date == fecha)
          .order_by(Expense.expense_id.desc()).all())
    return round(sum(float(g.amount or 0) for g in gs), 2), gs


def _caja_de(user_id, fecha):
    return CajaDia.query.filter_by(user_id=user_id, fecha=fecha).first()


def _apertura_sugerida(user_id, fecha):
    prev = (CajaDia.query
            .filter(CajaDia.user_id == user_id, CajaDia.fecha < fecha, CajaDia.monto_cierre.isnot(None))
            .order_by(CajaDia.fecha.desc()).first())
    if not prev:
        return 0.0
    # Si al cerrar se definio el "suelto para manana", ese es el fondo sugerido;
    # si no, se mantiene la regla anterior: el cierre completo pasa a la apertura.
    suelto = getattr(prev, "suelto_manana", None)
    if suelto is not None:
        return float(suelto)
    return float(prev.monto_cierre) if prev.monto_cierre is not None else 0.0


def _cargar_arqueo(caja):
    """Devuelve el dict {clave_denominacion: cantidad} guardado en la caja."""
    if not caja or not caja.detalle_arqueo:
        return {}
    try:
        data = json.loads(caja.detalle_arqueo)
    except (TypeError, ValueError):
        return {}
    detalle = {}
    for clave, cantidad in (data or {}).items():
        try:
            cantidad = int(cantidad)
        except (TypeError, ValueError):
            continue
        if cantidad > 0:
            detalle[str(clave)] = cantidad
    return detalle


def _lineas_arqueo(detalle):
    """Convierte el detalle en lineas legibles con subtotales y total."""
    lineas = []
    total = 0.0
    for clave, valor, etiqueta, tipo in DENOMINACIONES:
        cantidad = int((detalle or {}).get(clave, 0) or 0)
        if cantidad <= 0:
            continue
        subtotal = round(cantidad * valor, 2)
        total = round(total + subtotal, 2)
        lineas.append({
            "clave": clave, "valor": valor, "etiqueta": etiqueta,
            "tipo": tipo, "cantidad": cantidad, "subtotal": subtotal,
        })
    return lineas, total


def _leer_arqueo(form):
    """Lee los campos denom_* del formulario y devuelve (detalle, total)."""
    detalle = {}
    total = 0.0
    for clave, valor, _etiqueta, _tipo in DENOMINACIONES:
        raw = (form.get(f"denom_{clave}") or "").strip()
        try:
            cantidad = int(raw) if raw else 0
        except ValueError:
            cantidad = 0
        if cantidad > 0:
            detalle[clave] = cantidad
            total = round(total + cantidad * valor, 2)
    return detalle, total


def _devoluciones_efectivo_caja(user_id, fecha):
    """Notas de credito/devoluciones con salida de efectivo desde la caja indicada."""
    return (NotaCredito.query
            .filter(NotaCredito.caja_user_id == user_id,
                    NotaCredito.fecha == fecha,
                    NotaCredito.reembolso_efectivo > 0,
                    db.or_(NotaCredito.sri_status != "rechazada", NotaCredito.sri_status.is_(None)))
            .order_by(NotaCredito.fecha.desc(), NotaCredito.nc_id.desc()).all())


def _total_devoluciones_efectivo(user_id, fecha):
    return round(sum(float(n.reembolso_efectivo or 0) for n in _devoluciones_efectivo_caja(user_id, fecha)), 2)


def _resumen_dia(user_id, fecha, apertura):
    cobros = _cobros_efectivo(user_id, fecha)
    gastos, lista_gastos = _gastos_caja(user_id, fecha)
    devoluciones = _total_devoluciones_efectivo(user_id, fecha)
    esperado = round(apertura + cobros - gastos - devoluciones, 2)
    return cobros, gastos, lista_gastos, esperado


@cajas_bp.route("/")
@login_required
@role_required("administrador")
def cajas_list():
    fecha = _fecha_arg(request.args.get("fecha")) or fecha_local()

    usuarios = User.query.filter(User.active.is_(True)).order_by(User.full_name).all()
    filas = []
    tot_apertura = tot_cobros = tot_gastos = tot_esperado = tot_cierre = tot_diferencia = 0.0
    tot_no_efectivo = tot_general = tot_devoluciones = 0.0
    cerradas = pendientes = 0

    for u in usuarios:
        caja = _caja_de(u.user_id, fecha)
        apertura = float(caja.monto_apertura) if caja else _apertura_sugerida(u.user_id, fecha)
        cierre = float(caja.monto_cierre) if (caja and caja.monto_cierre is not None) else None
        cobros, gastos, lista_gastos, esperado = _resumen_dia(u.user_id, fecha, apertura)
        resumen_pagos = _resumen_metodos(u.user_id, fecha)
        lista_devoluciones = _devoluciones_efectivo_caja(u.user_id, fecha)
        total_dev = round(sum(float(n.reembolso_efectivo or 0) for n in lista_devoluciones), 2)
        diferencia = round(cierre - esperado, 2) if cierre is not None else None
        filas.append({
            "user": u,
            "punto": (caja.punto if caja else ""),
            "apertura": apertura,
            "cobros": cobros,
            "por_metodo": resumen_pagos["por_metodo"],
            "total_no_efectivo": resumen_pagos["total_no_efectivo"],
            "total_general": resumen_pagos["total_general"],
            "por_vendedor": resumen_pagos["por_vendedor"],
            "devoluciones": total_dev,
            "devoluciones_lista": lista_devoluciones,
            "gastos": gastos,
            "gastos_lista": lista_gastos,
            "esperado": esperado,
            "cierre": cierre,
            "suelto_manana": (float(caja.suelto_manana) if (caja and caja.suelto_manana is not None) else None),
            "diferencia": diferencia,
            "notas": (caja.notas if caja else ""),
            "arqueo": _cargar_arqueo(caja),
            "cerrada": cierre is not None,
            "cerrado_at": (caja.cerrado_at if caja else None),
            "color": ((caja.color if caja and caja.color else None) or (u.color or "")),
            "color_caja": (caja.color if caja and caja.color else ""),
        })
        tot_apertura += apertura
        tot_cobros += cobros
        tot_no_efectivo += resumen_pagos["total_no_efectivo"]
        tot_general += resumen_pagos["total_general"]
        tot_devoluciones += total_dev
        tot_gastos += gastos
        tot_esperado += esperado
        if cierre is not None:
            cerradas += 1
            tot_cierre += cierre
            tot_diferencia += diferencia
        else:
            pendientes += 1

    return render_template(
        "cajas_list.html", filas=filas, fecha=fecha.strftime("%Y-%m-%d"),
        denominaciones=DENOMINACIONES, etiquetas_metodo=ETIQUETAS_METODO_PAGO,
        tot_apertura=round(tot_apertura, 2), tot_cobros=round(tot_cobros, 2),
        tot_no_efectivo=round(tot_no_efectivo, 2), tot_general=round(tot_general, 2),
        tot_devoluciones=round(tot_devoluciones, 2),
        tot_gastos=round(tot_gastos, 2), tot_esperado=round(tot_esperado, 2),
        tot_cierre=round(tot_cierre, 2), tot_diferencia=round(tot_diferencia, 2),
        cerradas=cerradas, pendientes=pendientes,
        generated_at=ahora_local().strftime("%d/%m/%Y %H:%M"),
    )


@cajas_bp.route("/guardar", methods=["POST"])
@login_required
@role_required("administrador")
def caja_guardar():
    try:
        user_id = int(request.form.get("user_id"))
    except (TypeError, ValueError):
        user_id = None
    fecha = _fecha_arg(request.form.get("fecha"))

    if not user_id or not fecha:
        flash("Datos de caja inválidos.", "danger")
        return redirect(url_for("cajas.cajas_list"))

    if not User.query.get(user_id):
        flash("El usuario de la caja no existe.", "danger")
        return redirect(url_for("cajas.cajas_list", fecha=fecha.strftime("%Y-%m-%d")))

    caja = _caja_de(user_id, fecha)
    if not caja:
        caja = CajaDia(user_id=user_id, fecha=fecha)
        db.session.add(caja)

    apertura_txt = (request.form.get("monto_apertura") or "").strip()
    if apertura_txt:
        apertura = _num(apertura_txt)
    elif caja.monto_apertura is not None:
        # Si no se envia el campo, no se borra el fondo ya registrado.
        apertura = _num(caja.monto_apertura)
    else:
        apertura = _num(_apertura_sugerida(user_id, fecha))
    if apertura < 0:
        apertura = 0.0
    punto = (request.form.get("punto") or "").strip()
    notas = (request.form.get("notas") or "").strip() or None

    detalle, total_arqueo = _leer_arqueo(request.form)
    cierre_txt = (request.form.get("monto_cierre") or "").strip()

    # Si se contaron denominaciones, mandan ellas; si no, el valor manual.
    if detalle:
        monto_cierre = total_arqueo
    elif cierre_txt:
        monto_cierre = _num(cierre_txt)
    else:
        monto_cierre = None

    # Guardar con diferencia sin justificar no es un cierre confiable.
    if monto_cierre is not None:
        _cobros, _gastos, _lista, esperado = _resumen_dia(user_id, fecha, apertura)
        diferencia = round(monto_cierre - esperado, 2)
        if centavos(diferencia) != 0 and not notas:
            flash(
                f"El cierre de {User.query.get(user_id).full_name} tiene una diferencia de "
                f"${diferencia:,.2f}. Escribe una nota justificando la diferencia para guardarlo.",
                "danger",
            )
            return redirect(url_for("cajas.cajas_list", fecha=fecha.strftime("%Y-%m-%d")))

    suelto_txt = (request.form.get("suelto_manana") or "").strip()
    suelto_manana = None
    if monto_cierre is not None and suelto_txt:
        suelto_manana = max(0.0, _num(suelto_txt))
        if suelto_manana > monto_cierre + 0.009:
            flash("El suelto para mañana no puede ser mayor que el efectivo contado del cierre.", "danger")
            return redirect(url_for("cajas.cajas_list", fecha=fecha.strftime("%Y-%m-%d")))

    caja.monto_apertura = apertura
    caja.monto_cierre = monto_cierre
    caja.suelto_manana = suelto_manana if monto_cierre is not None else None
    caja.detalle_arqueo = json.dumps(detalle, ensure_ascii=False) if (detalle and monto_cierre is not None) else None
    caja.punto = punto or caja.punto
    caja.notas = notas
    caja.registrado_por = current_user.user_id
    if request.form.get("color_caja_reset") == "1":
        caja.color = None
    elif "color_caja" in request.form:
        color = normalizar_color(request.form.get("color_caja"))
        if color:
            caja.color = color

    if monto_cierre is not None:
        if caja.cerrado_at is None:
            caja.cerrado_at = ahora_local().replace(tzinfo=None)
            caja.cerrado_por = current_user.user_id
    else:
        # Al borrar el cierre, la caja vuelve a quedar abierta.
        caja.cerrado_at = None
        caja.cerrado_por = None

    db.session.commit()
    registrar(
        "caja_actualizada",
        detalle=f"Caja de usuario #{user_id} actualizada ({fecha.strftime('%d/%m/%Y')})"
                + (f" · cierre ${monto_cierre:,.2f}" if monto_cierre is not None else " · abierta"),
        entidad="caja",
    )
    if monto_cierre is not None:
        flash("Caja cerrada y arqueo guardado correctamente.", "success")
    else:
        flash("Caja actualizada (abierta).", "success")
    return redirect(url_for("cajas.cajas_list", fecha=fecha.strftime("%Y-%m-%d")))


@cajas_bp.route("/abrir", methods=["POST"])
@login_required
@role_required("administrador")
def caja_abrir():
    """El administrador da apertura a la caja de un punto de venta (usuario activo)."""
    try:
        user_id = int(request.form.get("user_id"))
    except (TypeError, ValueError):
        user_id = None
    fecha = _fecha_arg(request.form.get("fecha")) or fecha_local()
    usuario = User.query.get(user_id) if user_id else None
    if not usuario or not usuario.active:
        flash("Selecciona un punto de venta / usuario activo.", "danger")
        return redirect(url_for("main.dashboard"))

    caja = _caja_de(usuario.user_id, fecha)
    if caja and caja.monto_cierre is not None:
        flash(f"La caja de {usuario.full_name} ya está cerrada para el {fecha.strftime('%d/%m/%Y')}.",
              "warning")
        return redirect(url_for("cajas.cajas_list", fecha=fecha.strftime("%Y-%m-%d")))

    if not caja:
        caja = CajaDia(user_id=usuario.user_id, fecha=fecha)
        db.session.add(caja)
    monto_txt = (request.form.get("monto_apertura") or "").strip()
    if monto_txt:
        apertura = _num(monto_txt)
    elif caja.monto_apertura is not None:
        apertura = _num(caja.monto_apertura)
    else:
        apertura = _num(_apertura_sugerida(usuario.user_id, fecha))
    caja.monto_apertura = max(0.0, apertura)
    caja.punto = (request.form.get("punto") or "").strip()[:50] or caja.punto
    caja.registrado_por = current_user.user_id
    db.session.commit()
    registrar(
        "caja_abierta",
        detalle=f"Caja abierta para {usuario.full_name} ({fecha.strftime('%d/%m/%Y')}) · fondo ${caja.monto_apertura:.2f}",
        entidad="caja", entidad_id=usuario.user_id,
    )
    flash(f"Caja abierta para {usuario.full_name} con fondo de ${float(caja.monto_apertura or 0):,.2f}.",
          "success")
    return redirect(url_for("cajas.cajas_list", fecha=fecha.strftime("%Y-%m-%d")))


@cajas_bp.route("/mi-caja")
@login_required
def mi_caja():
    fecha = fecha_local()
    caja = _caja_de(current_user.user_id, fecha)
    apertura = float(caja.monto_apertura) if caja else _apertura_sugerida(current_user.user_id, fecha)
    cobros, gastos, lista_gastos, esperado = _resumen_dia(current_user.user_id, fecha, apertura)
    cierre = float(caja.monto_cierre) if (caja and caja.monto_cierre is not None) else None
    diferencia = round(cierre - esperado, 2) if cierre is not None else None
    detalle = _cargar_arqueo(caja)
    lineas, total_arqueo = _lineas_arqueo(detalle)
    resumen_pagos = _resumen_metodos(current_user.user_id, fecha)
    devoluciones_lista = _devoluciones_efectivo_caja(current_user.user_id, fecha)
    devoluciones = round(sum(float(n.reembolso_efectivo or 0) for n in devoluciones_lista), 2)

    return render_template(
        "mi_caja.html", fecha=fecha, apertura=apertura, cobros=cobros,
        gastos=gastos, gastos_lista=lista_gastos, esperado=esperado, caja=caja,
        devoluciones=devoluciones, devoluciones_lista=devoluciones_lista,
        cierre=cierre, diferencia=diferencia, lineas_arqueo=lineas,
        total_arqueo=total_arqueo, denominaciones=DENOMINACIONES,
        pagos=_pagos_efectivo(current_user.user_id, fecha),
        por_metodo=resumen_pagos["por_metodo"],
        total_no_efectivo=resumen_pagos["total_no_efectivo"],
        total_general=resumen_pagos["total_general"],
        por_vendedor=resumen_pagos["por_vendedor"],
        etiquetas_metodo=ETIQUETAS_METODO_PAGO,
    )


@cajas_bp.route("/cierre/<int:user_id>/<fecha>")
@login_required
def caja_cierre_acta(user_id, fecha):
    """Acta de cierre imprimible. El admin ve cualquiera; el cajero solo la suya."""
    dia = _fecha_arg(fecha)
    if not dia:
        abort(404)
    if not current_user.is_admin() and current_user.user_id != user_id:
        abort(403)

    user = User.query.get_or_404(user_id)
    caja = _caja_de(user_id, dia)
    if not caja or caja.monto_cierre is None:
        flash("Esa caja todavía no está cerrada.", "warning")
        return redirect(url_for("cajas.mi_caja") if user_id == current_user.user_id else url_for("cajas.cajas_list"))

    apertura = float(caja.monto_apertura or 0)
    cobros, gastos, lista_gastos, esperado = _resumen_dia(user_id, dia, apertura)
    cierre = float(caja.monto_cierre)
    detalle = _cargar_arqueo(caja)
    lineas, total_arqueo = _lineas_arqueo(detalle)
    resumen_pagos = _resumen_metodos(user_id, dia)
    devoluciones_lista = _devoluciones_efectivo_caja(user_id, dia)
    devoluciones = round(sum(float(n.reembolso_efectivo or 0) for n in devoluciones_lista), 2)

    return render_template(
        "caja_cierre_acta.html", user=user, caja=caja, fecha=dia,
        apertura=apertura, cobros=cobros, gastos=gastos, gastos_lista=lista_gastos,
        devoluciones=devoluciones, devoluciones_lista=devoluciones_lista,
        esperado=esperado, cierre=cierre, diferencia=round(cierre - esperado, 2),
        lineas_arqueo=lineas, total_arqueo=total_arqueo,
        pagos=_pagos_efectivo(user_id, dia), por_metodo=resumen_pagos["por_metodo"],
        total_no_efectivo=resumen_pagos["total_no_efectivo"],
        total_general=resumen_pagos["total_general"],
        por_vendedor=resumen_pagos["por_vendedor"],
        etiquetas_metodo=ETIQUETAS_METODO_PAGO,
        company=CompanySetting.actual(),
        generated_at=ahora_local().strftime("%d/%m/%Y %H:%M"),
    )


@cajas_bp.route("/cerrar", methods=["POST"])
@login_required
@role_required("administrador")
def caja_cerrar():
    """Cierre rapido desde el panel del Dashboard, con suelto para manana."""
    try:
        user_id = int(request.form.get("user_id"))
    except (TypeError, ValueError):
        user_id = None
    fecha = _fecha_arg(request.form.get("fecha")) or fecha_local()
    usuario = User.query.get(user_id) if user_id else None
    if not usuario:
        flash("Usuario de caja no válido.", "danger")
        return redirect(url_for("main.dashboard"))

    caja = _caja_de(usuario.user_id, fecha)
    if not caja or caja.monto_cierre is not None:
        flash(f"La caja de {usuario.full_name} no está abierta para el {fecha.strftime('%d/%m/%Y')}.",
              "warning")
        return redirect(url_for("cajas.cajas_list", fecha=fecha.strftime("%Y-%m-%d")))

    cierre_txt = (request.form.get("monto_cierre") or "").strip()
    if not cierre_txt:
        flash("Escribe el efectivo contado para cerrar la caja.", "danger")
        return redirect(url_for("main.dashboard") + "#cajas-admin")
    monto_cierre = round(max(0.0, _num(cierre_txt)), 2)

    apertura = float(caja.monto_apertura or 0)
    _cobros, _gastos, _lista, esperado = _resumen_dia(usuario.user_id, fecha, apertura)
    diferencia = round(monto_cierre - esperado, 2)
    notas = (request.form.get("notas") or "").strip() or None
    if centavos(diferencia) != 0 and not notas:
        flash(
            f"El cierre de {usuario.full_name} tiene una diferencia de ${diferencia:,.2f}. "
            "Escribe una nota justificando la diferencia para cerrarlo.",
            "danger",
        )
        return redirect(url_for("main.dashboard") + "#cajas-admin")

    suelto_txt = (request.form.get("suelto_manana") or "").strip()
    suelto_manana = None
    if suelto_txt:
        suelto_manana = round(max(0.0, _num(suelto_txt)), 2)
        if suelto_manana > monto_cierre + 0.009:
            flash("El suelto para mañana no puede ser mayor que el efectivo contado del cierre.", "danger")
            return redirect(url_for("main.dashboard") + "#cajas-admin")

    caja.monto_cierre = monto_cierre
    caja.suelto_manana = suelto_manana
    caja.notas = notas
    caja.cerrado_at = ahora_local().replace(tzinfo=None)
    caja.cerrado_por = current_user.user_id
    db.session.commit()
    registrar(
        "caja_cerrada",
        detalle=(f"Caja cerrada para {usuario.full_name} ({fecha.strftime('%d/%m/%Y')}) · "
                 f"contado ${monto_cierre:,.2f}"
                 + (f" · suelto mañana ${suelto_manana:,.2f}" if suelto_manana is not None else "")),
        entidad="caja", entidad_id=usuario.user_id,
    )
    if suelto_manana is not None:
        flash(f"Caja de {usuario.full_name} cerrada con ${monto_cierre:,.2f}. "
              f"Suelto para mañana: ${suelto_manana:,.2f}.", "success")
    else:
        flash(f"Caja de {usuario.full_name} cerrada con ${monto_cierre:,.2f}.", "success")
    return redirect(url_for("main.dashboard") + "#cajas-admin")
