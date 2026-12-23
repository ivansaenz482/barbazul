"""
Consulta del historial de ventas importado de SISCOM (tablas separadas).
"""
from datetime import datetime

from flask import Blueprint, render_template, request, abort, url_for
from flask_login import login_required
from sqlalchemy import func, or_, case

from app.extensions import db
from app.models import HistorialVenta, HistorialCompra
from app.utils import role_required

historial_bp = Blueprint("historial", __name__, url_prefix="/historial")

PER_PAGE = 50


def _parse_fecha(valor):
    valor = (valor or "").strip()
    if not valor:
        return None
    try:
        return datetime.strptime(valor, "%Y-%m-%d")
    except ValueError:
        return None


def _filtros_desde_args(args, anios_disponibles):
    estado = (args.get("estado") or "activa").strip().lower()
    if estado not in ("activa", "anulada", "inactiva", "todas"):
        estado = "activa"
    ruc = (args.get("ruc") or "").strip()
    documento = (args.get("documento") or "").strip().lower()
    if documento not in ("factura", "nota_venta"):
        documento = ""
    vendedor = (args.get("vendedor") or "").strip()
    q = (args.get("q") or "").strip()[:80]
    anio_raw = (args.get("anio") or "").strip()
    anio = int(anio_raw) if anio_raw.isdigit() else (anios_disponibles[0] if anios_disponibles else None)
    if anios_disponibles and anio not in anios_disponibles:
        anio = anios_disponibles[0]
    desde = _parse_fecha(args.get("desde"))
    hasta = _parse_fecha(args.get("hasta"))
    return {
        "anio": anio, "estado": estado, "ruc": ruc, "documento": documento,
        "vendedor": vendedor, "q": q,
        "desde": desde.strftime("%Y-%m-%d") if desde else "",
        "hasta": hasta.strftime("%Y-%m-%d") if hasta else "",
    }, desde, hasta


def _aplicar_filtros(query, filtros, desde, hasta):
    HV = HistorialVenta
    if filtros["anio"] is not None:
        query = query.filter(HV.anio == filtros["anio"])
    if filtros["estado"] != "todas":
        query = query.filter(HV.estado == filtros["estado"])
    if filtros["ruc"] == "__sin_ruc__":
        query = query.filter(HV.ruc_emisor.is_(None))
    elif filtros["ruc"]:
        query = query.filter(HV.ruc_emisor == filtros["ruc"])
    if filtros["documento"]:
        query = query.filter(HV.documento == filtros["documento"])
    if filtros["vendedor"]:
        query = query.filter(HV.vendedor_nombre == filtros["vendedor"])
    if desde:
        query = query.filter(HV.fecha >= desde)
    if hasta:
        query = query.filter(HV.fecha < datetime.combine(hasta, datetime.max.time()))
    q = filtros["q"]
    if q:
        like = f"%{q.lower()}%"
        condiciones = [
            func.lower(func.coalesce(HV.cliente_nombre, "")).like(like),
            func.lower(func.coalesce(HV.cliente_identificacion, "")).like(like),
            func.lower(func.coalesce(HV.numero_documento, "")).like(like),
            func.lower(func.coalesce(HV.clave_acceso, "")).like(like),
            func.lower(func.coalesce(HV.vendedor_nombre, "")).like(like),
            func.lower(func.coalesce(HV.ruc_emisor, "")).like(like),
            func.lower(func.coalesce(HV.emisor_nombre, "")).like(like),
        ]
        if q.isdigit():
            condiciones.append(HV.id == int(q))
            condiciones.append(HV.numero == int(q))
        query = query.filter(or_(*condiciones))
    return query


@historial_bp.route("/")
@login_required
@role_required("administrador")
def historial_ventas():
    HV = HistorialVenta
    anios = [r[0] for r in db.session.query(HV.anio).distinct().order_by(HV.anio.desc()).all()]
    filtros, desde, hasta = _filtros_desde_args(request.args, anios)
    anio = filtros["anio"]

    # Resumen general del año (solo lectura)
    resumen = {"anio": anio, "por_ruc": []}
    if anio is not None:
        total_n, total_monto = db.session.query(
            func.count(HV.id), func.coalesce(func.sum(HV.total), 0)
        ).filter(HV.anio == anio, HV.estado == "activa").one()
        resumen["ventas_activas"] = int(total_n or 0)
        resumen["total_activo"] = float(total_monto or 0)
        resumen["ticket_promedio"] = round(resumen["total_activo"] / total_n, 2) if total_n else 0.0

        notas_n, notas_monto = db.session.query(
            func.count(HV.id), func.coalesce(func.sum(HV.total), 0)
        ).filter(HV.anio == anio, HV.estado == "activa", HV.documento == "nota_venta").one()
        resumen["notas_count"] = int(notas_n or 0)
        resumen["notas_total"] = float(notas_monto or 0)

        anul_n, anul_monto = db.session.query(
            func.count(HV.id), func.coalesce(func.sum(HV.total), 0)
        ).filter(HV.anio == anio, HV.estado == "anulada").one()
        resumen["anuladas_count"] = int(anul_n or 0)
        resumen["anuladas_total"] = float(anul_monto or 0)

        inact_n, inact_monto = db.session.query(
            func.count(HV.id), func.coalesce(func.sum(HV.total), 0)
        ).filter(HV.anio == anio, HV.estado == "inactiva").one()
        resumen["inactivas_count"] = int(inact_n or 0)
        resumen["inactivas_total"] = float(inact_monto or 0)

        filas_ruc = db.session.query(
            HV.ruc_emisor, HV.emisor_nombre, func.count(HV.id), func.coalesce(func.sum(HV.total), 0)
        ).filter(
            HV.anio == anio, HV.estado == "activa", HV.documento == "factura",
            HV.ruc_emisor.isnot(None)
        ).group_by(HV.ruc_emisor, HV.emisor_nombre).order_by(func.count(HV.id).desc()).all()
        resumen["por_ruc"] = [
            {"ruc": r[0], "nombre": r[1], "count": int(r[2] or 0), "total": float(r[3] or 0)}
            for r in filas_ruc
        ]

    # Consulta paginada con filtros
    query = _aplicar_filtros(HistorialVenta.query, filtros, desde, hasta)
    filtrado_n, filtrado_total = query.with_entities(
        func.count(HV.id), func.coalesce(func.sum(HV.total), 0)
    ).one()
    try:
        page = max(1, int(request.args.get("page", 1)))
    except (TypeError, ValueError):
        page = 1
    paginacion = query.order_by(HV.fecha.desc(), HV.id.desc()).paginate(
        page=page, per_page=PER_PAGE, error_out=False)

    rucs = db.session.query(HV.ruc_emisor, HV.emisor_nombre).filter(
        HV.anio == anio, HV.ruc_emisor.isnot(None)
    ).distinct().order_by(HV.ruc_emisor).all()
    vendedores = [r[0] for r in db.session.query(HV.vendedor_nombre).filter(
        HV.anio == anio, HV.vendedor_nombre.isnot(None)
    ).distinct().order_by(HV.vendedor_nombre).all()]
    hay_notas = db.session.query(HV.id).filter(
        HV.anio == anio, HV.documento == "nota_venta"
    ).first() is not None

    base_params = {k: v for k, v in filtros.items() if v not in ("", None)}
    url_anterior = url_for("historial.historial_ventas", page=paginacion.prev_num, **base_params) if paginacion.has_prev else None
    url_siguiente = url_for("historial.historial_ventas", page=paginacion.next_num, **base_params) if paginacion.has_next else None

    return render_template(
        "historial_ventas.html",
        paginacion=paginacion, ventas=paginacion.items,
        resumen=resumen, filtros=filtros,
        filtrado_count=int(filtrado_n or 0), filtrado_total=float(filtrado_total or 0),
        anios=anios, rucs=rucs, vendedores=vendedores, hay_notas=hay_notas,
        url_anterior=url_anterior, url_siguiente=url_siguiente,
    )


@historial_bp.route("/venta/<int:venta_id>")
@login_required
@role_required("administrador")
def historial_venta_detalle(venta_id):
    venta = db.session.get(HistorialVenta, venta_id)
    if not venta:
        abort(404)
    return render_template("historial_venta_detalle.html", venta=venta)


@historial_bp.route("/compras")
@login_required
@role_required("administrador")
def historial_compras():
    HC = HistorialCompra
    anios = [r[0] for r in db.session.query(HC.anio).distinct().order_by(HC.anio.desc()).all()]
    estado = (request.args.get("estado") or "activa").strip().lower()
    if estado not in ("activa", "inactiva", "todas"):
        estado = "activa"
    q = (request.args.get("q") or "").strip()[:80]
    anio_raw = (request.args.get("anio") or "").strip()
    anio = int(anio_raw) if anio_raw.isdigit() else (anios[0] if anios else None)
    if anios and anio not in anios:
        anio = anios[0]
    desde = _parse_fecha(request.args.get("desde"))
    hasta = _parse_fecha(request.args.get("hasta"))
    filtros = {
        "anio": anio, "estado": estado, "q": q,
        "desde": desde.strftime("%Y-%m-%d") if desde else "",
        "hasta": hasta.strftime("%Y-%m-%d") if hasta else "",
    }

    resumen = {"anio": anio}
    if anio is not None:
        n, m = db.session.query(
            func.count(HC.id), func.coalesce(func.sum(HC.total), 0)
        ).filter(HC.anio == anio, HC.estado == "activa").one()
        resumen["activas"] = int(n or 0)
        resumen["total_activo"] = float(m or 0)
        saldo = db.session.query(func.coalesce(func.sum(HC.saldo), 0)).filter(
            HC.anio == anio, HC.estado == "activa").scalar()
        resumen["saldo_activo"] = float(saldo or 0)
        n_in, m_in = db.session.query(
            func.count(HC.id), func.coalesce(func.sum(HC.total), 0)
        ).filter(HC.anio == anio, HC.estado == "inactiva").one()
        resumen["inactivas"] = int(n_in or 0)
        resumen["total_inactivo"] = float(m_in or 0)

    query = HC.query
    if anio is not None:
        query = query.filter(HC.anio == anio)
    if estado != "todas":
        query = query.filter(HC.estado == estado)
    if desde:
        query = query.filter(HC.fecha >= desde)
    if hasta:
        query = query.filter(HC.fecha < datetime.combine(hasta, datetime.max.time()))
    if q:
        like = f"%{q.lower()}%"
        condiciones = [
            func.lower(func.coalesce(HC.proveedor_nombre, "")).like(like),
            func.lower(func.coalesce(HC.proveedor_identificacion, "")).like(like),
            func.lower(func.coalesce(HC.numero_factura, "")).like(like),
            func.lower(func.coalesce(HC.autorizacion, "")).like(like),
            func.lower(func.coalesce(HC.observacion, "")).like(like),
        ]
        if q.isdigit():
            condiciones.append(HC.id == int(q))
            condiciones.append(HC.numero == int(q))
        query = query.filter(or_(*condiciones))

    filtrado_n, filtrado_total = query.with_entities(
        func.count(HC.id), func.coalesce(func.sum(HC.total), 0)).one()
    try:
        page = max(1, int(request.args.get("page", 1)))
    except (TypeError, ValueError):
        page = 1
    paginacion = query.order_by(HC.fecha.desc(), HC.id.desc()).paginate(
        page=page, per_page=PER_PAGE, error_out=False)
    base_params = {k: v for k, v in filtros.items() if v not in ("", None)}
    url_anterior = url_for("historial.historial_compras", page=paginacion.prev_num, **base_params) if paginacion.has_prev else None
    url_siguiente = url_for("historial.historial_compras", page=paginacion.next_num, **base_params) if paginacion.has_next else None
    return render_template(
        "historial_compras.html", paginacion=paginacion, compras=paginacion.items,
        resumen=resumen, filtros=filtros, filtrado_count=int(filtrado_n or 0),
        filtrado_total=float(filtrado_total or 0), anios=anios,
        url_anterior=url_anterior, url_siguiente=url_siguiente,
    )


@historial_bp.route("/compra/<int:compra_id>")
@login_required
@role_required("administrador")
def historial_compra_detalle(compra_id):
    compra = db.session.get(HistorialCompra, compra_id)
    if not compra:
        abort(404)
    return render_template("historial_compra_detalle.html", compra=compra)
