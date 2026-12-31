"""
Consulta del historial de ventas importado de SISCOM (tablas separadas).
"""
import io
import re
from calendar import monthrange
from datetime import datetime

from flask import Blueprint, render_template, request, abort, url_for, send_file
from flask_login import login_required
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter
from sqlalchemy import func, or_, and_, case

from app.extensions import db
from app.models import (HistorialVenta, HistorialCompra, HistorialVentaDetalle,
                        HistorialVentaPago, HistorialCompraDetalle, HistorialCompraPago,
                        Sale, SaleDetail, Payment, Product, Customer, Seller, User, SriConfig)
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
        m_fact = re.match(r"^\s*(\d{3})-(\d{3})-(\d+)\s*$", q)
        if m_fact:
            try:
                n_sec = int(m_fact.group(3))
                variantes = [str(n_sec).zfill(p) for p in range(len(m_fact.group(3)), max(len(m_fact.group(3)), 12) + 1)]
                if str(n_sec) not in variantes:
                    variantes.append(str(n_sec))
                g1, g2, _sec = m_fact.groups()
                vars_full = [f"{g1}-{g2}-{v}" for v in variantes]
                condiciones.append(and_(
                    HV.establecimiento == g1,
                    HV.punto_emision == g2,
                    or_(
                        HV.numero_documento.in_(vars_full),
                        HV.secuencial.in_(variantes),
                        HV.numero == n_sec,
                    ),
                ))
            except ValueError:
                pass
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
        excel_url=url_for("historial.historial_ventas_excel", **base_params),
        mensual_url=url_for("historial.historial_mensual", anio=anio) if anio else url_for("historial.historial_mensual"),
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
        m_fact = re.match(r"^\s*(\d{3})-(\d{3})-(\d+)\s*$", q)
        if m_fact:
            try:
                n_sec = int(m_fact.group(3))
                variantes = [str(n_sec).zfill(p) for p in range(len(m_fact.group(3)), max(len(m_fact.group(3)), 12) + 1)]
                if str(n_sec) not in variantes:
                    variantes.append(str(n_sec))
                g1, g2, _sec = m_fact.groups()
                vars_full = [f"{g1}-{g2}-{v}" for v in variantes]
                condiciones.append(or_(
                    HC.numero_factura.in_(variantes),
                    HC.numero_factura.in_(vars_full),
                    HC.serie_secuencia.in_(vars_full),
                ))
            except ValueError:
                pass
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
        excel_url=url_for("historial.historial_compras_excel", **base_params),
    )


@historial_bp.route("/compra/<int:compra_id>")
@login_required
@role_required("administrador")
def historial_compra_detalle(compra_id):
    compra = db.session.get(HistorialCompra, compra_id)
    if not compra:
        abort(404)
    return render_template("historial_compra_detalle.html", compra=compra)


# =====================================================================
# VENTAS 2026 MES A MES (SISCOM + NovaSysT) Y EXPORTACION PARA AUDITORIA
# =====================================================================

MESES_NOMBRE = ["", "Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio",
                "Julio", "Agosto", "Septiembre", "Octubre", "Noviembre", "Diciembre"]


def _anios_historial_ventas():
    return [r[0] for r in db.session.query(HistorialVenta.anio).distinct()
            .order_by(HistorialVenta.anio.desc()).all()]


def _anio_desde_request(default=2026):
    anios = _anios_historial_ventas()
    valor = (request.args.get("anio") or "").strip()
    if valor.isdigit():
        return int(valor)
    if default in anios:
        return default
    return anios[0] if anios else default


def _resumen_mensual_anual(anio):
    """Resumen por mes de 2026: SISCOM importado + ventas nuevas de NovaSysT."""
    HV = HistorialVenta
    S = Sale
    inicio = datetime(anio, 1, 1)
    fin = datetime(anio + 1, 1, 1)

    meses = {}
    for m in range(1, 13):
        meses[m] = {
            "mes": m, "nombre": MESES_NOMBRE[m],
            "siscom_count": 0, "siscom_total": 0.0,
            "nova_count": 0, "nova_total": 0.0,
            "facturas_count": 0, "facturas_total": 0.0,
            "notas_count": 0, "notas_total": 0.0,
            "anuladas_count": 0, "anuladas_total": 0.0,
            "inactivas_count": 0, "inactivas_total": 0.0,
        }
    por_ruc = {}

    def _ruc_fila(ruc, nombre):
        key = (ruc or "", nombre or "")
        if key not in por_ruc:
            por_ruc[key] = {
                "ruc": ruc or "", "nombre": nombre or "",
                "siscom_count": 0, "siscom_total": 0.0,
                "nova_count": 0, "nova_total": 0.0,
            }
        return por_ruc[key]

    # --- Historial SISCOM ---
    filas = (db.session.query(
        HV.fecha, HV.estado, HV.documento, HV.ruc_emisor, HV.emisor_nombre, HV.total
    ).filter(HV.fecha >= inicio, HV.fecha < fin).all())
    for fecha, estado, doc, ruc, nombre, total in filas:
        if not fecha:
            continue
        row = meses[fecha.month]
        monto = float(total or 0)
        if estado == "activa":
            row["siscom_count"] += 1
            row["siscom_total"] += monto
            if doc == "factura":
                row["facturas_count"] += 1
                row["facturas_total"] += monto
                if ruc:
                    f = _ruc_fila(ruc, nombre)
                    f["siscom_count"] += 1
                    f["siscom_total"] += monto
            else:
                row["notas_count"] += 1
                row["notas_total"] += monto
        elif estado == "anulada":
            row["anuladas_count"] += 1
            row["anuladas_total"] += monto
        elif estado == "inactiva":
            row["inactivas_count"] += 1
            row["inactivas_total"] += monto

    # --- Ventas operativas de NovaSysT (liquidadas, sin proformas) ---
    filas_n = (db.session.query(
        S.sale_date, S.document_type, S.total_amount,
        SriConfig.ruc, SriConfig.razon_social, SriConfig.alias
    ).outerjoin(SriConfig, S.sri_emisor_id == SriConfig.id)
     .filter(S.sale_date >= inicio, S.sale_date < fin,
             S.liquidada == True, S.document_type != "proforma")  # noqa: E712
     .all())
    for fecha, doc, total, ruc, razon, alias in filas_n:
        if not fecha:
            continue
        row = meses[fecha.month]
        monto = float(total or 0)
        row["nova_count"] += 1
        row["nova_total"] += monto
        if doc == "factura":
            row["facturas_count"] += 1
            row["facturas_total"] += monto
            if ruc:
                f = _ruc_fila(ruc, razon or alias or ruc)
                f["nova_count"] += 1
                f["nova_total"] += monto
        else:
            row["notas_count"] += 1
            row["notas_total"] += monto

    lista = []
    totales = {k: 0.0 for k in ("siscom_count", "siscom_total", "nova_count", "nova_total",
                                "facturas_count", "facturas_total", "notas_count", "notas_total",
                                "anuladas_count", "anuladas_total", "inactivas_count", "inactivas_total")}
    for m in range(1, 13):
        row = meses[m]
        for k in totales:
            if k.endswith("_count"):
                row[k] = int(row[k])
                totales[k] += row[k]
            else:
                row[k] = round(row[k], 2)
                totales[k] += row[k]
        row["total_count"] = row["siscom_count"] + row["nova_count"]
        row["total_total"] = round(row["siscom_total"] + row["nova_total"], 2)
        row["ticket"] = round(row["total_total"] / row["total_count"], 2) if row["total_count"] else 0.0
        row["desde"] = f"{anio}-{m:02d}-01"
        row["hasta"] = f"{anio}-{m:02d}-{monthrange(anio, m)[1]:02d}"
        lista.append(row)
    totales["total_count"] = totales["siscom_count"] + totales["nova_count"]
    totales["total_total"] = round(totales["siscom_total"] + totales["nova_total"], 2)
    totales["ticket"] = round(totales["total_total"] / totales["total_count"], 2) if totales["total_count"] else 0.0
    for k in list(totales):
        if k.endswith("_total") or k == "ticket":
            totales[k] = round(totales[k], 2)
        else:
            totales[k] = int(totales[k])

    rucs = []
    for f in por_ruc.values():
        f["siscom_total"] = round(f["siscom_total"], 2)
        f["nova_total"] = round(f["nova_total"], 2)
        f["total_count"] = f["siscom_count"] + f["nova_count"]
        f["total_total"] = round(f["siscom_total"] + f["nova_total"], 2)
        rucs.append(f)
    rucs.sort(key=lambda x: (-x["total_total"], x["ruc"]))
    return {"anio": anio, "meses": lista, "por_ruc": rucs, "totales": totales}


@historial_bp.route("/mensual")
@login_required
@role_required("administrador")
def historial_mensual():
    anio = _anio_desde_request()
    data = _resumen_mensual_anual(anio)
    anios = _anios_historial_ventas()
    if anio not in anios:
        anios = sorted(set(anios + [anio]), reverse=True)
    return render_template("historial_mensual.html", data=data, anio=anio, anios=anios)


def _celda_header(ws, texto):
    c = WriteOnlyCell(ws, value=texto)
    c.font = Font(bold=True, color="FFFFFF")
    c.fill = PatternFill("solid", fgColor="145369")
    return c


def _crear_hoja(wb, titulo, headers, anchos=None):
    ws = wb.create_sheet(title=titulo[:31])
    ws.append([_celda_header(ws, h) for h in headers])
    if anchos:
        for i, ancho in enumerate(anchos, start=1):
            ws.column_dimensions[get_column_letter(i)].width = ancho
    return ws


def _fmt_fecha(valor):
    if not valor:
        return ""
    if isinstance(valor, datetime):
        return valor.strftime("%d/%m/%Y %H:%M")
    try:
        return valor.strftime("%d/%m/%Y")
    except Exception:  # noqa: BLE001
        return str(valor)


def _agregar_hojas_historial_ventas(wb, query, sufijo=""):
    HV = HistorialVenta
    cols = [
        HV.id, HV.fecha, HV.anio, HV.numero, HV.documento, HV.documento_label, HV.estado,
        HV.ruc_emisor, HV.emisor_nombre, HV.establecimiento, HV.punto_emision, HV.secuencial,
        HV.clave_acceso, HV.sri_autorizado, HV.sri_fecha, HV.cliente_nombre,
        HV.cliente_identificacion, HV.vendedor_nombre, HV.payment_type, HV.forma_pago_label,
        HV.base_imponible, HV.base_0, HV.iva, HV.total, HV.saldo, HV.observacion,
    ]
    headers = ["ID Venta", "Fecha", "Año", "Número", "Documento", "Tipo Documento", "Estado",
               "RUC Emisor", "Emisor", "Establecimiento", "Punto Emisión", "Secuencial",
               "Clave Acceso", "SRI Autorizado", "Fecha Autorización SRI", "Cliente",
               "Identificación Cliente", "Vendedor", "Tipo Pago", "Forma de Pago",
               "Base Imponible", "Base 0", "IVA", "Total", "Saldo", "Observación"]
    ws = _crear_hoja(wb, f"Ventas{sufijo}", headers,
                     [10, 17, 7, 9, 12, 20, 10, 15, 32, 8, 8, 10, 30, 12, 17, 34, 18, 24, 11, 22,
                      12, 10, 10, 12, 10, 40])
    info = {}
    for r in query.with_entities(*cols).order_by(HV.fecha, HV.id).yield_per(1000):
        fecha = _fmt_fecha(r[1])
        row = [r[0], fecha, r[2], r[3], r[4], r[5], r[6], r[7], r[8], r[9], r[10], r[11],
               r[12], "Sí" if r[13] else "No", _fmt_fecha(r[14]), r[15], r[16], r[17],
               r[18], r[19], float(r[20] or 0), float(r[21] or 0), float(r[22] or 0),
               float(r[23] or 0), float(r[24] or 0), r[25] or ""]
        ws.append(row)
        info[r[0]] = (fecha, r[4] or "", r[7] or "", r[15] or "")

    # Detalle y pagos por bloques para no cargar todo en memoria
    ws_det = _crear_hoja(wb, f"Detalle{sufijo}",
                         ["ID Venta", "Fecha", "Documento", "RUC Emisor", "Cliente", "Línea",
                          "Código", "Producto", "Cantidad", "Precio Unitario", "Descuento %",
                          "IVA %", "Total Línea", "Estado Registro"],
                         [10, 17, 12, 15, 30, 7, 16, 40, 10, 13, 10, 8, 13, 12])
    ws_pag = _crear_hoja(wb, f"Pagos{sufijo}",
                         ["ID Venta", "Fecha Venta", "Documento", "RUC Emisor", "Cliente", "Línea",
                          "Forma de Pago", "Monto", "Referencia", "Fecha Pago", "Plazo"],
                         [10, 17, 12, 15, 30, 7, 24, 12, 24, 17, 20])
    ids = list(info.keys())
    HD = HistorialVentaDetalle
    HP = HistorialVentaPago
    for i in range(0, len(ids), 700):
        chunk = ids[i:i + 700]
        for d in (db.session.query(
            HD.venta_id, HD.linea, HD.codigo, HD.nombre, HD.cantidad, HD.precio_unitario,
            HD.descuento_pct, HD.iva_pct, HD.total_linea, HD.estado_registro
        ).filter(HD.venta_id.in_(chunk)).order_by(HD.venta_id, HD.linea).all()):
            meta = info.get(d[0], ("", "", "", ""))
            ws_det.append([d[0], meta[0], meta[1], meta[2], meta[3], d[1], d[2] or "", d[3] or "",
                           float(d[4] or 0), float(d[5] or 0), float(d[6] or 0), float(d[7] or 0),
                           float(d[8] or 0), d[9] or ""])
        for p in (db.session.query(
            HP.venta_id, HP.linea, HP.forma_pago_label, HP.monto, HP.referencia,
            HP.fecha_pago, HP.plazo_texto
        ).filter(HP.venta_id.in_(chunk)).order_by(HP.venta_id, HP.linea).all()):
            meta = info.get(p[0], ("", "", "", ""))
            ws_pag.append([p[0], meta[0], meta[1], meta[2], meta[3], p[1], p[2] or "",
                           float(p[3] or 0), p[4] or "", _fmt_fecha(p[5]), p[6] or ""])


def _agregar_hojas_nuevas_ventas(wb, anio, mes=None):
    S = Sale
    inicio = datetime(anio, mes, 1) if mes else datetime(anio, 1, 1)
    if mes:
        fin = datetime(anio + 1, 1, 1) if mes == 12 else datetime(anio, mes + 1, 1)
    else:
        fin = datetime(anio + 1, 1, 1)
    base = (db.session.query(
        S.sale_id, S.sale_date, S.document_type, S.status, S.payment_type,
        SriConfig.ruc, SriConfig.razon_social, SriConfig.alias,
        Customer.full_name, Customer.cedula, Seller.name, User.full_name,
        S.total_amount, S.total_cost, S.iva_porcentaje, S.sri_clave_acceso,
        S.sri_secuencial, S.sri_status
    ).outerjoin(SriConfig, S.sri_emisor_id == SriConfig.id)
     .outerjoin(Customer, S.customer_id == Customer.customer_id)
     .outerjoin(Seller, S.vendedor_id == Seller.seller_id)
     .outerjoin(User, S.user_id == User.user_id)
     .filter(S.sale_date >= inicio, S.sale_date < fin,
             S.liquidada == True, S.document_type != "proforma"))  # noqa: E712

    ws = _crear_hoja(wb, "Ventas NovaSysT",
                     ["ID Venta", "Fecha", "Tipo Documento", "Estado Pago", "Tipo Pago",
                      "RUC Emisor", "Emisor", "Cliente", "Identificación", "Vendedor",
                      "Registrado por", "Total", "Costo", "IVA %", "Clave Acceso SRI",
                      "Secuencial SRI", "Estado SRI"],
                     [10, 17, 20, 12, 11, 15, 34, 34, 18, 24, 24, 12, 12, 8, 30, 12, 12])
    info = {}
    for r in base.order_by(S.sale_date, S.sale_id).yield_per(1000):
        fecha = _fmt_fecha(r[1])
        ws.append([r[0], fecha, r[2], r[3], r[4], r[5] or "", r[6] or r[7] or "",
                   r[8] or "", r[9] or "", r[10] or "", r[11] or "",
                   float(r[12] or 0), float(r[13] or 0), float(r[14] or 0),
                   r[15] or "", r[16] or "", r[17] or ""])
        info[r[0]] = (fecha, r[2] or "", r[5] or "", r[8] or "")

    ws_det = _crear_hoja(wb, "Detalle NovaSysT",
                         ["ID Venta", "Fecha", "Tipo Documento", "RUC Emisor", "Cliente",
                          "Código Producto", "Producto", "Cantidad", "Precio Unitario",
                          "Costo Unitario", "Subtotal"],
                         [10, 17, 20, 15, 30, 18, 40, 10, 13, 13, 13])
    ws_pag = _crear_hoja(wb, "Pagos NovaSysT",
                         ["ID Venta", "Fecha Venta", "Tipo Documento", "RUC Emisor", "Cliente",
                          "Método", "Monto", "Recibo", "Registrado por"],
                         [10, 17, 20, 15, 30, 24, 12, 18, 24])
    ids = list(info.keys())
    for i in range(0, len(ids), 700):
        chunk = ids[i:i + 700]
        for d in (db.session.query(
            SaleDetail.sale_id, SaleDetail.product_id, SaleDetail.quantity,
            SaleDetail.unit_price, SaleDetail.unit_cost
        ).filter(SaleDetail.sale_id.in_(chunk)).order_by(SaleDetail.sale_id, SaleDetail.detail_id).all()):
            prod = db.session.get(Product, d[1])
            meta = info.get(d[0], ("", "", "", ""))
            codigo = (prod.barcode or prod.sku or "") if prod else ""
            nombre = prod.name if prod else f"Producto #{d[1]}"
            ws_det.append([d[0], meta[0], meta[1], meta[2], meta[3], codigo, nombre,
                           d[2], float(d[3] or 0), float(d[4] or 0),
                           round(float(d[3] or 0) * int(d[2] or 0), 2)])
        for p in (db.session.query(
            Payment.sale_id, Payment.payment_date, Payment.payment_method, Payment.card_type,
            Payment.transfer_bank, Payment.amount, Payment.receipt_number, User.full_name
        ).outerjoin(User, Payment.registered_by == User.user_id)
         .filter(Payment.sale_id.in_(chunk)).order_by(Payment.sale_id, Payment.payment_id).all()):
            meta = info.get(p[0], ("", "", "", ""))
            metodo = p[2] or ""
            if p[2] == "tarjeta" and p[3]:
                metodo = f"Tarjeta ({p[3]})"
            elif p[2] == "transferencia" and p[4]:
                metodo = f"Transferencia ({p[4]})"
            ws_pag.append([p[0], meta[0], meta[1], meta[2], meta[3], metodo,
                           float(p[5] or 0), p[6] or "", p[7] or ""])


def _enviar_excel(wb, nombre):
    buffer = io.BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    return send_file(
        buffer, as_attachment=True, download_name=nombre,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@historial_bp.route("/ventas/excel")
@login_required
@role_required("administrador")
def historial_ventas_excel():
    """Exporta a Excel las ventas SISCOM con los filtros activos (auditoria)."""
    anios = _anios_historial_ventas()
    filtros, desde, hasta = _filtros_desde_args(request.args, anios)
    query = _aplicar_filtros(HistorialVenta.query, filtros, desde, hasta)
    wb = Workbook(write_only=True)
    _agregar_hojas_historial_ventas(wb, query)
    etiqueta = f"{filtros['anio'] or 'todos'}_{filtros['estado']}"
    return _enviar_excel(wb, f"historial_ventas_{etiqueta}_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx")


@historial_bp.route("/mensual/excel")
@login_required
@role_required("administrador")
def historial_mensual_excel():
    """Resumen mensual; con ?mes=N exporta detalle del mes; con ?todo=1 exporta todo el anio."""
    anio = _anio_desde_request()
    mes = request.args.get("mes", type=int)
    if mes is not None and mes not in range(1, 13):
        mes = None
    todo = request.args.get("todo") == "1"
    data = _resumen_mensual_anual(anio)

    wb = Workbook(write_only=True)
    ws = _crear_hoja(wb, "Resumen mensual",
                     ["Mes", "Ventas SISCOM #", "Ventas SISCOM $", "Ventas NovaSysT #",
                      "Ventas NovaSysT $", "Total ventas #", "Total ventas $", "Facturas #",
                      "Facturas $", "Notas de venta #", "Notas de venta $", "Anuladas #",
                      "Anuladas $", "Inactivas #", "Inactivas $", "Ticket promedio"],
                     [14, 14, 15, 15, 15, 13, 15, 11, 14, 15, 15, 11, 14, 11, 14, 14])
    for row in data["meses"]:
        ws.append([row["nombre"], row["siscom_count"], row["siscom_total"], row["nova_count"],
                   row["nova_total"], row["total_count"], row["total_total"], row["facturas_count"],
                   row["facturas_total"], row["notas_count"], row["notas_total"],
                   row["anuladas_count"], row["anuladas_total"], row["inactivas_count"],
                   row["inactivas_total"], row["ticket"]])
    t = data["totales"]
    ws.append(["TOTAL", t["siscom_count"], t["siscom_total"], t["nova_count"], t["nova_total"],
               t["total_count"], t["total_total"], t["facturas_count"], t["facturas_total"],
               t["notas_count"], t["notas_total"], t["anuladas_count"], t["anuladas_total"],
               t["inactivas_count"], t["inactivas_total"], t["ticket"]])

    ws_ruc = _crear_hoja(wb, "Por RUC Emisor",
                         ["RUC", "Emisor", "SISCOM Facturas #", "SISCOM Facturas $",
                          "NovaSysT Facturas #", "NovaSysT Facturas $", "Total Facturas #",
                          "Total Facturas $"],
                         [15, 38, 16, 16, 17, 17, 16, 16])
    for r in data["por_ruc"]:
        ws_ruc.append([r["ruc"], r["nombre"], r["siscom_count"], r["siscom_total"],
                       r["nova_count"], r["nova_total"], r["total_count"], r["total_total"]])

    if mes or todo:
        if mes:
            ini = datetime(anio, mes, 1)
            fin = datetime(anio + 1, 1, 1) if mes == 12 else datetime(anio, mes + 1, 1)
        else:
            ini, fin = datetime(anio, 1, 1), datetime(anio + 1, 1, 1)
        q_hist = HistorialVenta.query.filter(HistorialVenta.fecha >= ini, HistorialVenta.fecha < fin)
        _agregar_hojas_historial_ventas(wb, q_hist, sufijo=" SISCOM")
        _agregar_hojas_nuevas_ventas(wb, anio, mes if mes else None)

    if mes:
        nombre = f"ventas_{anio}_{mes:02d}_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
    elif todo:
        nombre = f"auditoria_ventas_{anio}_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
    else:
        nombre = f"ventas_{anio}_resumen_mensual_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
    return _enviar_excel(wb, nombre)


def _agregar_hojas_historial_compras(wb, query):
    HC = HistorialCompra
    cols = [
        HC.id, HC.fecha, HC.anio, HC.numero, HC.numero_factura, HC.serie_secuencia,
        HC.autorizacion, HC.fecha_factura, HC.estado, HC.pagada, HC.proveedor_nombre,
        HC.proveedor_identificacion, HC.payment_type, HC.forma_pago_label, HC.base,
        HC.subtotal_0, HC.iva, HC.iva_pct, HC.retencion_fuente, HC.retencion_iva,
        HC.total, HC.saldo, HC.fecha_vencimiento, HC.observacion,
    ]
    ws = _crear_hoja(wb, "Compras",
                     ["ID Compra", "Fecha", "Año", "Número", "N° Factura", "Serie/Secuencia",
                      "Autorización", "Fecha Factura", "Estado", "Pagada", "Proveedor", "RUC Proveedor",
                      "Tipo Pago", "Forma de Pago", "Base", "Subtotal 0", "IVA", "IVA %",
                      "Retención Fuente", "Retención IVA", "Total", "Saldo", "Vencimiento", "Observación"],
                     [10, 17, 7, 9, 18, 18, 30, 17, 10, 9, 34, 16, 11, 22, 12, 12, 12, 8, 14, 14,
                      12, 10, 17, 40])
    info = {}
    for r in query.with_entities(*cols).order_by(HC.fecha, HC.id).yield_per(1000):
        fecha = _fmt_fecha(r[1])
        ws.append([r[0], fecha, r[2], r[3], r[4] or "", r[5] or "", r[6] or "", _fmt_fecha(r[7]),
                   r[8], "Sí" if r[9] else "No", r[10] or "", r[11] or "", r[12] or "",
                   r[13] or "", float(r[14] or 0), float(r[15] or 0), float(r[16] or 0),
                   float(r[17] or 0), float(r[18] or 0), float(r[19] or 0), float(r[20] or 0),
                   float(r[21] or 0), _fmt_fecha(r[22]), r[23] or ""])
        info[r[0]] = (fecha, r[4] or "", r[10] or "", r[11] or "")

    ws_det = _crear_hoja(wb, "Detalle compras",
                         ["ID Compra", "Fecha", "Factura", "Proveedor", "RUC Proveedor", "Línea",
                          "Código", "Producto", "Cantidad", "Precio Unitario", "Descuento %",
                          "Total Línea", "Estado Registro"],
                         [10, 17, 18, 32, 16, 7, 16, 40, 10, 13, 10, 13, 12])
    ws_pag = _crear_hoja(wb, "Pagos compras",
                         ["ID Compra", "Fecha Compra", "Factura", "Proveedor", "RUC Proveedor",
                          "Línea", "Forma de Pago", "Monto", "Saldo", "Referencia", "Fecha Pago"],
                         [10, 17, 18, 32, 16, 7, 24, 12, 12, 24, 17])
    ids = list(info.keys())
    HD = HistorialCompraDetalle
    HP = HistorialCompraPago
    for i in range(0, len(ids), 700):
        chunk = ids[i:i + 700]
        for d in (db.session.query(
            HD.compra_id, HD.linea, HD.codigo, HD.nombre, HD.cantidad, HD.precio_unitario,
            HD.descuento_pct, HD.total_linea, HD.estado_registro
        ).filter(HD.compra_id.in_(chunk)).order_by(HD.compra_id, HD.linea).all()):
            meta = info.get(d[0], ("", "", "", ""))
            ws_det.append([d[0], meta[0], meta[1], meta[2], meta[3], d[1], d[2] or "", d[3] or "",
                           float(d[4] or 0), float(d[5] or 0), float(d[6] or 0),
                           float(d[7] or 0), d[8] or ""])
        for p in (db.session.query(
            HP.compra_id, HP.linea, HP.forma_pago_label, HP.monto, HP.saldo,
            HP.referencia, HP.fecha_pago
        ).filter(HP.compra_id.in_(chunk)).order_by(HP.compra_id, HP.linea).all()):
            meta = info.get(p[0], ("", "", "", ""))
            ws_pag.append([p[0], meta[0], meta[1], meta[2], meta[3], p[1], p[2] or "",
                           float(p[3] or 0), float(p[4] or 0), p[5] or "", _fmt_fecha(p[6])])


@historial_bp.route("/compras/excel")
@login_required
@role_required("administrador")
def historial_compras_excel():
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
        m_fact = re.match(r"^\s*(\d{3})-(\d{3})-(\d+)\s*$", q)
        if m_fact:
            try:
                n_sec = int(m_fact.group(3))
                variantes = [str(n_sec).zfill(p) for p in range(len(m_fact.group(3)), max(len(m_fact.group(3)), 12) + 1)]
                if str(n_sec) not in variantes:
                    variantes.append(str(n_sec))
                g1, g2, _sec = m_fact.groups()
                vars_full = [f"{g1}-{g2}-{v}" for v in variantes]
                condiciones.append(or_(
                    HC.numero_factura.in_(variantes),
                    HC.numero_factura.in_(vars_full),
                    HC.serie_secuencia.in_(vars_full),
                ))
            except ValueError:
                pass
        query = query.filter(or_(*condiciones))
    wb = Workbook(write_only=True)
    _agregar_hojas_historial_compras(wb, query)
    return _enviar_excel(wb, f"historial_compras_{anio or 'todos'}_{estado}_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx")
