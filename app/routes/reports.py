import io
import re
from datetime import datetime, date, timedelta
from calendar import monthrange
from flask import Blueprint, render_template, request, send_file, flash, redirect, url_for
from flask_login import login_required, current_user
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter

from app.models import Sale, SaleDetail, Customer, User, DeliveryGuide, Payment, Product, Category, Supplier, PurchaseInvoice, SupplierPayment, Seller, Expense, Employee, CommissionPayment, MechanicPayment, SalesGoal, AuditLog, InventoryMovement, HistorialVenta, HistorialVentaDetalle, HistorialArticuloMarca, SriConfig
from app.extensions import db
from app.utils import role_required, perm_required
from app.dinero import parsear_monto, como_float

reports_bp = Blueprint("reports", __name__, url_prefix="/reportes")


def _obtener_grupos_ventas_por_cliente():
    """
    Logica compartida de filtros para el reporte de ventas por cliente.
    La usan tanto la vista HTML como la exportacion a Excel, para que
    ambas muestren siempre exactamente los mismos datos.
    """
    customer_id = request.args.get("customer_id", "").strip()
    payment_type = request.args.get("payment_type", "").strip()
    vendedor_id = request.args.get("vendedor_id", "").strip()
    bodega = request.args.get("bodega", "").strip()
    desde = request.args.get("desde", "").strip()
    hasta = request.args.get("hasta", "").strip()

    query = Sale.query

    # El personal sin permiso de reporte de caja solo ve sus propias ventas; con permiso ve todas
    if not current_user.is_admin() and not current_user.can_view_reporte_caja():
        query = query.filter(Sale.user_id == current_user.user_id)

    if customer_id:
        query = query.filter(Sale.customer_id == int(customer_id))
    if payment_type in ("efectivo", "credito"):
        query = query.filter(Sale.payment_type == payment_type)
    if vendedor_id:
        query = query.filter(Sale.vendedor_id == int(vendedor_id))
    if bodega:
        query = query.filter(Sale.bodega == bodega)
    if desde:
        query = query.filter(Sale.sale_date >= datetime.strptime(desde, "%Y-%m-%d"))
    if hasta:
        query = query.filter(Sale.sale_date < datetime.strptime(hasta, "%Y-%m-%d").replace(hour=23, minute=59, second=59))

    sales = query.order_by(Customer.full_name, Sale.sale_date).join(Customer).all()

    grouped = {}
    for s in sales:
        key = s.customer_id
        if key not in grouped:
            grouped[key] = {"cliente": s.customer, "ventas": [], "total": 0.0, "utilidad": 0.0}
        grouped[key]["ventas"].append(s)
        grouped[key]["total"] += float(s.total_amount)
        grouped[key]["utilidad"] += s.utilidad()

    grupos = sorted(grouped.values(), key=lambda g: g["cliente"].full_name)
    grand_total = sum(g["total"] for g in grupos)
    grand_utilidad = sum(g["utilidad"] for g in grupos)

    return grupos, grand_total, grand_utilidad, customer_id, payment_type, desde, hasta, vendedor_id, bodega


@reports_bp.route("/ventas-por-cliente")
@login_required
@perm_required("can_view_reporte_caja")
def ventas_por_cliente():
    grupos, grand_total, grand_utilidad, customer_id, payment_type, desde, hasta, vendedor_id, bodega = _obtener_grupos_ventas_por_cliente()

    if current_user.is_admin():
        customers = Customer.query.order_by(Customer.full_name).all()
    else:
        customers = sorted({g["cliente"] for g in grupos}, key=lambda c: c.full_name)

    vendedores = Seller.query.order_by(Seller.name).all() if current_user.is_admin() else []

    return render_template(
        "reports_ventas_por_cliente.html",
        grupos=grupos,
        customers=customers,
        selected_customer=customer_id,
        selected_payment=payment_type,
        desde=desde,
        hasta=hasta,
        vendedores=vendedores,
        selected_vendedor=vendedor_id,
        selected_bodega=bodega,
        grand_total=grand_total,
        grand_utilidad=grand_utilidad,
        generated_at=datetime.now().strftime("%d/%m/%Y %H:%M"),
    )


@reports_bp.route("/ventas-por-cliente/excel")
@login_required
@perm_required("can_view_reporte_caja")
def ventas_por_cliente_excel():
    grupos, grand_total, grand_utilidad, *_ = _obtener_grupos_ventas_por_cliente()

    wb = Workbook()
    ws = wb.active
    ws.title = "Ventas por Cliente"

    es_admin = current_user.is_admin()

    # --- Encabezado del reporte ---
    ws.merge_cells("A1:G1")
    ws["A1"] = "Reporte de Ventas por Cliente"
    ws["A1"].font = Font(size=14, bold=True, color="145369")

    ws.merge_cells("A2:G2")
    ws["A2"] = f"Generado el {datetime.now().strftime('%d/%m/%Y %H:%M')} por {current_user.full_name}"
    ws["A2"].font = Font(size=9, italic=True, color="6b7c85")

    fila = 4
    encabezado_fill = PatternFill(start_color="145369", end_color="145369", fill_type="solid")
    encabezado_font = Font(bold=True, color="FFFFFF")

    for g in grupos:
        # Nombre del cliente como sub-titulo
        ws.merge_cells(f"A{fila}:G{fila}")
        celda_cliente = ws[f"A{fila}"]
        celda_cliente.value = f"{g['cliente'].full_name}" + (f" — {g['cliente'].cedula}" if g["cliente"].cedula else "")
        celda_cliente.font = Font(bold=True, size=11)
        celda_cliente.fill = PatternFill(start_color="e3e8ec", end_color="e3e8ec", fill_type="solid")
        fila += 1

        # Encabezados de columna
        columnas = ["Venta #", "Fecha", "Tipo", "Estado", "Vendedor", "Total"]
        if es_admin:
            columnas.append("Utilidad")
        for col_idx, titulo in enumerate(columnas, start=1):
            celda = ws.cell(row=fila, column=col_idx, value=titulo)
            celda.font = encabezado_font
            celda.fill = encabezado_fill
            celda.alignment = Alignment(horizontal="center")
        fila += 1

        # Filas de ventas
        for s in g["ventas"]:
            ws.cell(row=fila, column=1, value=s.sale_id)
            ws.cell(row=fila, column=2, value=s.sale_date.strftime("%d/%m/%Y"))
            ws.cell(row=fila, column=3, value="Contado" if s.payment_type == "efectivo" else "Crédito")
            ws.cell(row=fila, column=4, value=s.status.capitalize())
            ws.cell(row=fila, column=5, value=s.vendedor.name if s.vendedor else "—")
            ws.cell(row=fila, column=6, value=round(float(s.total_amount), 2))
            if es_admin:
                ws.cell(row=fila, column=7, value=round(s.utilidad(), 2))
            fila += 1

        # Subtotal del cliente
        ws.cell(row=fila, column=5, value="Subtotal:").font = Font(bold=True)
        ws.cell(row=fila, column=6, value=round(g["total"], 2)).font = Font(bold=True)
        if es_admin:
            ws.cell(row=fila, column=7, value=round(g["utilidad"], 2)).font = Font(bold=True)
        fila += 2  # deja una fila en blanco entre clientes

    # Total general
    ws.cell(row=fila, column=5, value="TOTAL GENERAL:").font = Font(bold=True, size=11)
    ws.cell(row=fila, column=6, value=round(grand_total, 2)).font = Font(bold=True, size=11)
    if es_admin:
        ws.cell(row=fila, column=7, value=round(grand_utilidad, 2)).font = Font(bold=True, size=11)

    # Ajustar ancho de columnas
    anchos = [10, 12, 10, 12, 26, 12, 12]
    for i, ancho in enumerate(anchos, start=1):
        ws.column_dimensions[get_column_letter(i)].width = ancho

    buffer = io.BytesIO()
    wb.save(buffer)
    buffer.seek(0)

    nombre_archivo = f"ventas_por_cliente_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
    return send_file(
        buffer,
        as_attachment=True,
        download_name=nombre_archivo,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


# =====================================================================
# LIQUIDACIÓN POR VENDEDOR (diario / semanal / mensual / trimestral / anual)
# =====================================================================

def _rango_por_periodo(periodo, fecha_ref):
    """Devuelve (fecha_inicio, fecha_fin) segun el periodo elegido, ambas incluidas."""
    if periodo == "diario":
        return fecha_ref, fecha_ref

    if periodo == "semanal":
        inicio = fecha_ref - timedelta(days=fecha_ref.weekday())  # lunes de esa semana
        fin = inicio + timedelta(days=6)
        return inicio, fin

    if periodo == "mensual":
        inicio = fecha_ref.replace(day=1)
        ultimo_dia = monthrange(fecha_ref.year, fecha_ref.month)[1]
        fin = fecha_ref.replace(day=ultimo_dia)
        return inicio, fin

    if periodo == "trimestral":
        trimestre = (fecha_ref.month - 1) // 3
        mes_inicio = trimestre * 3 + 1
        mes_fin = mes_inicio + 2
        inicio = date(fecha_ref.year, mes_inicio, 1)
        ultimo_dia = monthrange(fecha_ref.year, mes_fin)[1]
        fin = date(fecha_ref.year, mes_fin, ultimo_dia)
        return inicio, fin

    if periodo == "anual":
        return date(fecha_ref.year, 1, 1), date(fecha_ref.year, 12, 31)

    # Por defecto: hoy
    return fecha_ref, fecha_ref


def _rango_solicitado(periodo, fecha_ref):
    """Si el usuario envió 'desde'/'hasta', usa ese rango; si no, usa el periodo elegido."""
    desde = request.args.get("desde", "").strip()
    hasta = request.args.get("hasta", "").strip()
    if desde or hasta:
        try:
            fi = datetime.strptime(desde, "%Y-%m-%d").date() if desde else fecha_ref
        except ValueError:
            fi = fecha_ref
        try:
            ff = datetime.strptime(hasta, "%Y-%m-%d").date() if hasta else fecha_ref
        except ValueError:
            ff = fecha_ref
        if ff < fi:
            fi, ff = ff, fi
        return fi, ff
    return _rango_por_periodo(periodo, fecha_ref)


@reports_bp.route("/liquidacion")
@login_required
@role_required("administrador")
def liquidacion_vendedores():
    periodo = request.args.get("periodo", "diario")
    if periodo not in ("diario", "semanal", "mensual", "trimestral", "anual"):
        periodo = "diario"

    fecha_str = request.args.get("fecha", "").strip()
    try:
        fecha_ref = datetime.strptime(fecha_str, "%Y-%m-%d").date() if fecha_str else date.today()
    except ValueError:
        fecha_ref = date.today()

    vendedor_id = request.args.get("vendedor_id", "").strip()

    fecha_inicio, fecha_fin = _rango_solicitado(periodo, fecha_ref)

    # Solo cuentan las ventas ya liquidadas (Factura/Nota de Venta reales, no proformas pendientes)
    query = Sale.query.filter(
        Sale.liquidada == True,  # noqa: E712
        Sale.liquidated_at >= datetime.combine(fecha_inicio, datetime.min.time()),
        Sale.liquidated_at <= datetime.combine(fecha_fin, datetime.max.time()),
    )

    # El personal solo ve su propia liquidacion; el administrador ve a todos o filtra por uno
    if not current_user.is_admin():
        query = query.filter(Sale.user_id == current_user.user_id)
    elif vendedor_id:
        query = query.filter(Sale.user_id == int(vendedor_id))

    sales = query.all()

    # Agrupar por vendedor
    grouped = {}
    for s in sales:
        key = s.user_id
        if key not in grouped:
            grouped[key] = {
                "vendedor": s.seller,
                "num_ventas": 0,
                "total_ventas": 0.0,
                "total_utilidad": 0.0,
                "canceladas": 0,
                "pendientes": 0,
                "facturas": 0,
                "notas_venta": 0,
            }
        g = grouped[key]
        g["num_ventas"] += 1
        g["total_ventas"] += float(s.total_amount)
        g["total_utilidad"] += s.utilidad()
        if s.status == "pagado":
            g["canceladas"] += 1
        else:
            g["pendientes"] += 1
        if s.document_type == "factura":
            g["facturas"] += 1
        else:
            g["notas_venta"] += 1

    grupos = sorted(grouped.values(), key=lambda g: g["vendedor"].full_name)
    grand_total_ventas = sum(g["total_ventas"] for g in grupos)
    grand_total_utilidad = sum(g["total_utilidad"] for g in grupos)

    # Detalle de cada venta (cliente, forma de pago, estado) dentro del periodo/vendedor filtrado
    detalle_ventas = sorted(sales, key=lambda s: s.sale_date)

    # Guias de remision pendientes de entrega (emitidas dentro del mismo rango de fechas)
    guias_query = DeliveryGuide.query.filter(
        DeliveryGuide.entregada == False,  # noqa: E712
        DeliveryGuide.fecha_emision >= fecha_inicio,
        DeliveryGuide.fecha_emision <= fecha_fin,
    )
    if not current_user.is_admin():
        guias_query = guias_query.filter(DeliveryGuide.created_by == current_user.user_id)
    elif vendedor_id:
        guias_query = guias_query.filter(DeliveryGuide.created_by == int(vendedor_id))

    guias_pendientes = guias_query.order_by(DeliveryGuide.fecha_emision).all()

    vendedores = User.query.order_by(User.full_name).all() if current_user.is_admin() else []

    return render_template(
        "reports_liquidacion.html",
        grupos=grupos,
        detalle_ventas=detalle_ventas,
        guias_pendientes=guias_pendientes,
        periodo=periodo,
        fecha=fecha_ref.strftime("%Y-%m-%d"),
        fecha_inicio=fecha_inicio,
        fecha_fin=fecha_fin,
        vendedores=vendedores,
        selected_vendedor=vendedor_id,
        grand_total_ventas=grand_total_ventas,
        grand_total_utilidad=grand_total_utilidad,
        desde=request.args.get("desde", ""),
        hasta=request.args.get("hasta", ""),
        generated_at=datetime.now().strftime("%d/%m/%Y %H:%M"),
    )


# =====================================================================
# CIERRE DE CAJA (resumen general del negocio, desglosado por metodo de pago)
# =====================================================================

@reports_bp.route("/cierre-caja")
@login_required
@perm_required("can_view_reporte_caja")
def cierre_caja():
    periodo = request.args.get("periodo", "diario")
    if periodo not in ("diario", "semanal", "mensual", "trimestral", "anual"):
        periodo = "diario"

    fecha_str = request.args.get("fecha", "").strip()
    try:
        fecha_ref = datetime.strptime(fecha_str, "%Y-%m-%d").date() if fecha_str else date.today()
    except ValueError:
        fecha_ref = date.today()

    fecha_inicio, fecha_fin = _rango_solicitado(periodo, fecha_ref)
    inicio_dt = datetime.combine(fecha_inicio, datetime.min.time())
    fin_dt = datetime.combine(fecha_fin, datetime.max.time())

    vendedor_id = request.args.get("vendedor_id", "").strip()

    # Ventas liquidadas (reales, no proformas pendientes) dentro del periodo
    ventas_query = Sale.query.filter(
        Sale.liquidada == True,  # noqa: E712
        Sale.liquidated_at >= inicio_dt,
        Sale.liquidated_at <= fin_dt,
    )
    if not current_user.is_admin() and not current_user.can_view_reporte_caja():
        ventas_query = ventas_query.filter(Sale.user_id == current_user.user_id)
    elif vendedor_id:
        ventas_query = ventas_query.filter(Sale.user_id == int(vendedor_id))
    ventas = ventas_query.all()

    total_vendido = sum(float(s.total_amount) for s in ventas)
    total_utilidad = sum(s.utilidad() for s in ventas)
    total_efectivo_vendido = sum(float(s.total_amount) for s in ventas if s.payment_type == "efectivo")
    total_credito_vendido = sum(float(s.total_amount) for s in ventas if s.payment_type == "credito")
    num_ventas = len(ventas)

    # Pagos cobrados dentro del periodo (independiente de cuando se hizo la venta original),
    # desglosados por metodo de pago -- esto es lo que realmente "entro a caja"
    pagos_query = Payment.query.filter(
        Payment.payment_date >= inicio_dt,
        Payment.payment_date <= fin_dt,
    )
    if not current_user.is_admin() and not current_user.can_view_reporte_caja():
        pagos_query = pagos_query.join(Sale).filter(
            db.func.coalesce(Payment.caja_user_id, Payment.registered_by, Sale.user_id) == current_user.user_id)
    elif vendedor_id:
        pagos_query = pagos_query.join(Sale).filter(
            db.func.coalesce(Payment.caja_user_id, Payment.registered_by, Sale.user_id) == int(vendedor_id))
    pagos = pagos_query.all()

    from app.models.sales import ETIQUETAS_METODO_PAGO
    totales_metodo = {}
    for p in pagos:
        metodo = p.clave_metodo_detallado()
        totales_metodo[metodo] = totales_metodo.get(metodo, 0.0) + float(p.amount)
    por_metodo = {}
    for k in list(ETIQUETAS_METODO_PAGO.keys()) + sorted(k for k in totales_metodo if k not in ETIQUETAS_METODO_PAGO):
        if k in totales_metodo:
            por_metodo[k] = round(totales_metodo[k], 2)

    total_cobrado = sum(por_metodo.values())

    # Cuentas por cobrar pendientes generadas en este periodo (ventas a credito no pagadas aun)
    pendientes = [s for s in ventas if s.payment_type == "credito" and s.status != "pagado"]
    total_pendiente = sum(s.saldo_pendiente() for s in pendientes)

    return render_template(
        "reports_cierre_caja.html",
        periodo=periodo,
        fecha=fecha_ref.strftime("%Y-%m-%d"),
        fecha_inicio=fecha_inicio,
        fecha_fin=fecha_fin,
        num_ventas=num_ventas,
        total_vendido=total_vendido,
        total_utilidad=total_utilidad,
        total_efectivo_vendido=total_efectivo_vendido,
        total_credito_vendido=total_credito_vendido,
        por_metodo=por_metodo,
        etiquetas_metodo=ETIQUETAS_METODO_PAGO,
        total_cobrado=total_cobrado,
        total_pendiente=total_pendiente,
        pendientes=pendientes,
        vendedores=User.query.order_by(User.full_name).all(),
        selected_vendedor=vendedor_id,
        desde=request.args.get("desde", ""),
        hasta=request.args.get("hasta", ""),
        generated_at=datetime.now().strftime("%d/%m/%Y %H:%M"),
    )


# =====================================================================
# ESTADO DE CUENTA — CLIENTES DE CRÉDITO (con abonos y deuda actual)
# =====================================================================

@reports_bp.route("/clientes-credito")
@login_required
@role_required("administrador")
def estado_cuenta_clientes():
    customer_id = request.args.get("customer_id", "").strip()
    desde = request.args.get("desde", "").strip()
    hasta = request.args.get("hasta", "").strip()
    vendedor_id = request.args.get("vendedor_id", "").strip()

    d_ini = d_fin = None
    try:
        d_ini = datetime.strptime(desde, "%Y-%m-%d").date() if desde else None
    except ValueError:
        d_ini = None
    try:
        d_fin = datetime.strptime(hasta, "%Y-%m-%d").date() if hasta else None
    except ValueError:
        d_fin = None

    # El toggle de utilidad solo tiene efecto real si el usuario es administrador;
    # el personal nunca ve utilidad, aunque intente forzar el parametro por URL.
    ver_utilidad = request.args.get("ver_utilidad", "0") == "1" and current_user.is_admin()

    query = Customer.query.filter_by(customer_type="credito", active=True)
    if customer_id:
        query = query.filter(Customer.customer_id == int(customer_id))
    clientes = query.order_by(Customer.full_name).all()

    estado_cuentas = []
    for c in clientes:
        ventas_credito = [s for s in c.sales if s.payment_type == "credito" and s.liquidada]
        if d_ini:
            ventas_credito = [s for s in ventas_credito if s.sale_date.date() >= d_ini]
        if d_fin:
            ventas_credito = [s for s in ventas_credito if s.sale_date.date() <= d_fin]
        if vendedor_id and vendedor_id.isdigit():
            ventas_credito = [s for s in ventas_credito if s.user_id == int(vendedor_id)]
        if not ventas_credito:
            continue

        ventas_info = []
        total_credito = 0.0
        total_abonado = 0.0
        total_utilidad_cliente = 0.0

        for s in sorted(ventas_credito, key=lambda x: x.sale_date):
            abonos = sorted(s.payments, key=lambda p: p.payment_date)
            saldo = s.saldo_pendiente()
            total_credito += float(s.total_amount)
            total_abonado += s.pagado_total()
            total_utilidad_cliente += s.utilidad()
            ventas_info.append({
                "venta": s,
                "abonos": abonos,
                "saldo": saldo,
            })

        estado_cuentas.append({
            "cliente": c,
            "ventas": ventas_info,
            "total_credito": total_credito,
            "total_abonado": total_abonado,
            "saldo_actual": total_credito - total_abonado,
            "total_utilidad": total_utilidad_cliente,
        })

    todos_los_clientes_credito = Customer.query.filter_by(customer_type="credito", active=True).order_by(Customer.full_name).all()

    return render_template(
        "reports_estado_cuenta.html",
        estado_cuentas=estado_cuentas,
        clientes=todos_los_clientes_credito,
        selected_customer=customer_id,
        ver_utilidad=ver_utilidad,
        vendedores=User.query.order_by(User.full_name).all(),
        selected_vendedor=vendedor_id,
        desde=desde,
        hasta=hasta,
        generated_at=datetime.now().strftime("%d/%m/%Y %H:%M"),
    )


# =====================================================================
# INVENTARIO TOTAL POR CATEGORÍAS (con filtro de categorías al imprimir)
# =====================================================================

def _stock_segun_bodega(product, bodega):
    """Devuelve el stock segun la ubicacion elegida: local, matriz, sucursal o total."""
    from app.stock import stock_en
    if bodega in ("local", "matriz") or (bodega and str(bodega).startswith("sucursal:")):
        return stock_en(product, bodega)
    return product.total_stock()


def _obtener_inventario_por_categorias():
    """
    Comparte la logica de filtros entre la vista HTML y el Excel:
    devuelve (categorias_seleccionadas, solo_con_stock, ver_costo, ver_precio,
    ver_valor_costo, ver_valor_venta, bodega, productos_agrupados, categorias).
    """
    cats = request.args.getlist("categorias")
    bodega = request.args.get("bodega", "ambas")
    if bodega not in ("ambas", "local", "matriz"):
        bodega = "ambas"
    solo_con_stock = request.args.get("solo_con_stock", "0") == "1"
    ver_costo = request.args.get("ver_costo", "0") == "1"
    ver_precio = request.args.get("ver_precio", "0") == "1"
    ver_valor_costo = request.args.get("ver_valor_costo", "0") == "1"
    ver_valor_venta = request.args.get("ver_valor_venta", "0") == "1"

    # NO se filtra por Product.active: los productos archivados que aun tengan
    # stock siguen formando parte del inventario y no deben descuadrar los totales.
    query = Product.query

    if cats:
        try:
            ids = [int(c) for c in cats]
            query = query.filter(Product.category_id.in_(ids))
        except ValueError:
            ids = []
    else:
        ids = []

    productos = query.order_by(Product.name).all()

    if solo_con_stock:
        # Cualquier producto (activo o archivado) con stock mayor a 0 segun la bodega.
        productos = [p for p in productos if _stock_segun_bodega(p, bodega) > 0]
    else:
        # Activos (aunque esten en 0) + archivados solo si conservan stock.
        productos = [
            p for p in productos
            if p.active or _stock_segun_bodega(p, bodega) > 0
        ]

    # Agrupar por categoria
    grupos = {}
    for p in productos:
        key = p.category_id if p.category_id else 0
        if key not in grupos:
            grupos[key] = {"categoria": p.category, "productos": [], "total_costo": 0.0, "total_venta": 0.0}
        grupos[key]["productos"].append(p)
        stock = _stock_segun_bodega(p, bodega)
        grupos[key]["total_costo"] += float(p.cost_price or 0) * stock
        grupos[key]["total_venta"] += float(p.sale_price or 0) * stock

    ordenados = sorted(grupos.values(), key=lambda g: g["categoria"].name if g["categoria"] else "Sin categoría")
    grand_total_costo = sum(g["total_costo"] for g in ordenados)
    grand_total_venta = sum(g["total_venta"] for g in ordenados)
    grand_unidades = sum(_stock_segun_bodega(p, bodega) for g in ordenados for p in g["productos"])

    categorias = Category.query.order_by(Category.name).all()

    return (ordenados, grand_total_costo, grand_total_venta, grand_unidades, ids,
            solo_con_stock, ver_costo, ver_precio, ver_valor_costo, ver_valor_venta, bodega, categorias)


@reports_bp.route("/inventario")
@login_required
@role_required("administrador")
def inventario_por_categorias():
    (grupos, grand_costo, grand_venta, grand_unidades, ids, solo_con_stock,
     ver_costo, ver_precio, ver_valor_costo, ver_valor_venta, bodega, categorias) = _obtener_inventario_por_categorias()

    return render_template(
        "reports_inventario.html",
        grupos=grupos,
        grand_total_costo=grand_costo,
        grand_total_venta=grand_venta,
        grand_unidades=grand_unidades,
        categorias=categorias,
        selected_categorias=[str(i) for i in ids],
        solo_con_stock=solo_con_stock,
        ver_costo=ver_costo,
        ver_precio=ver_precio,
        ver_valor_costo=ver_valor_costo,
        ver_valor_venta=ver_valor_venta,
        bodega=bodega,
        generated_at=datetime.now().strftime("%d/%m/%Y %H:%M"),
    )


@reports_bp.route("/inventario/excel")
@login_required
@role_required("administrador")
def inventario_por_categorias_excel():
    (grupos, grand_costo, grand_venta, grand_unidades, *_, ver_costo, ver_precio,
     ver_valor_costo, ver_valor_venta, bodega, _cat) = _obtener_inventario_por_categorias()

    wb = Workbook()
    ws = wb.active
    ws.title = "Inventario por Categorías"

    ws.merge_cells("A1:G1")
    ws["A1"] = "Inventario Total por Categorías"
    ws["A1"].font = Font(size=14, bold=True, color="145369")

    ws.merge_cells("A2:G2")
    ws["A2"] = f"Generado el {datetime.now().strftime('%d/%m/%Y %H:%M')} por {current_user.full_name}"
    ws["A2"].font = Font(size=9, italic=True, color="6b7c85")

    etiqueta_bodega = {"ambas": "Ambas bodegas", "local": "Bodega Local", "matriz": "Bodega Matriz"}.get(bodega, "Ambas bodegas")
    ws.merge_cells("A3:G3")
    ws["A3"] = f"Bodega: {etiqueta_bodega}"
    ws["A3"].font = Font(size=9, italic=True, color="6b7c85")

    fila = 5
    encabezado_fill = PatternFill(start_color="145369", end_color="145369", fill_type="solid")
    encabezado_font = Font(bold=True, color="FFFFFF")
    columnas = ["Código", "Producto", "Unidad", "Stock"]
    if ver_costo:
        columnas.append("Costo")
    if ver_precio:
        columnas.append("Precio Venta")
    if ver_valor_costo:
        columnas.append("Valor Costo")
    if ver_valor_venta:
        columnas.append("Valor Venta")
    num_cols = len(columnas)
    ultima_letra = get_column_letter(num_cols)

    for g in grupos:
        nombre_cat = g["categoria"].name if g["categoria"] else "Sin categoría"
        ws.merge_cells(f"A{fila}:{ultima_letra}{fila}")
        celda = ws[f"A{fila}"]
        celda.value = f"{nombre_cat} — {len(g['productos'])} producto(s)"
        celda.font = Font(bold=True, size=11)
        celda.fill = PatternFill(start_color="e3e8ec", end_color="e3e8ec", fill_type="solid")
        fila += 1

        for col_idx, titulo in enumerate(columnas, start=1):
            celda = ws.cell(row=fila, column=col_idx, value=titulo)
            celda.font = encabezado_font
            celda.fill = encabezado_fill
            celda.alignment = Alignment(horizontal="center")
        fila += 1

        for p in g["productos"]:
            ws.cell(row=fila, column=1, value=p.sku or f"PROD-{p.product_id}")
            ws.cell(row=fila, column=2, value=p.name)
            ws.cell(row=fila, column=3, value=p.unit_measure or "unidad")
            ws.cell(row=fila, column=4, value=_stock_segun_bodega(p, bodega))
            col = 5
            if ver_costo:
                ws.cell(row=fila, column=col, value=round(float(p.cost_price or 0), 2)); col += 1
            if ver_precio:
                ws.cell(row=fila, column=col, value=round(float(p.sale_price or 0), 2)); col += 1
            if ver_valor_costo:
                ws.cell(row=fila, column=col, value=round(float(p.cost_price or 0) * _stock_segun_bodega(p, bodega), 2)); col += 1
            if ver_valor_venta:
                ws.cell(row=fila, column=col, value=round(float(p.sale_price or 0) * _stock_segun_bodega(p, bodega), 2)); col += 1
            fila += 1

        ws.cell(row=fila, column=2, value="Subtotal categoría:").font = Font(bold=True)
        col = 5
        if ver_costo:
            col += 1
        if ver_precio:
            col += 1
        if ver_valor_costo:
            ws.cell(row=fila, column=col, value=round(g["total_costo"], 2)).font = Font(bold=True); col += 1
        if ver_valor_venta:
            ws.cell(row=fila, column=col, value=round(g["total_venta"], 2)).font = Font(bold=True); col += 1
        fila += 2

    ws.cell(row=fila, column=2, value="TOTAL GENERAL:").font = Font(bold=True, size=11)
    ws.cell(row=fila, column=4, value=grand_unidades).font = Font(bold=True, size=11)
    col = 5
    if ver_costo:
        col += 1
    if ver_precio:
        col += 1
    if ver_valor_costo:
        ws.cell(row=fila, column=col, value=round(grand_costo, 2)).font = Font(bold=True, size=11); col += 1
    if ver_valor_venta:
        ws.cell(row=fila, column=col, value=round(grand_venta, 2)).font = Font(bold=True, size=11); col += 1

    anchos = [14, 40, 10, 12, 10, 12, 12, 12]
    for i, ancho in enumerate(anchos, start=1):
        ws.column_dimensions[get_column_letter(i)].width = ancho

    buffer = io.BytesIO()
    wb.save(buffer)
    buffer.seek(0)

    nombre_archivo = f"inventario_por_categorias_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
    return send_file(
        buffer,
        as_attachment=True,
        download_name=nombre_archivo,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


# =====================================================================
# MOVIMIENTOS DE INVENTARIO / MERMAS
# =====================================================================

REFERENCIAS_MOV = ["compra", "venta", "ajuste_manual", "pedido_proveedor", "nota_credito", "transferencia"]
ETIQUETA_REFERENCIA = {
    "compra": "Compra",
    "venta": "Venta",
    "ajuste_manual": "Ajuste manual",
    "pedido_proveedor": "Pedido a proveedor",
    "nota_credito": "Nota de crédito",
    "transferencia": "Transferencia bodega",
}


def _efecto_ajuste(m):
    """Cambio con signo de un ajuste, tomado de sus notas 'Ajuste <bodega>: <a> -> <b>'."""
    mm = re.search(r":\s*(\d+)\s*->\s*(\d+)", m.notes or "")
    if mm:
        return int(mm.group(2)) - int(mm.group(1))
    return 0


def _obtener_movimientos_inventario():
    desde = request.args.get("desde", "").strip()
    hasta = request.args.get("hasta", "").strip()
    tipo = request.args.get("tipo", "").strip()
    ref = request.args.get("referencia", "").strip()
    categoria = request.args.get("categoria", "").strip()
    q = request.args.get("q", "").strip()

    query = InventoryMovement.query.join(Product, InventoryMovement.product_id == Product.product_id)
    if desde:
        query = query.filter(InventoryMovement.movement_date >= datetime.strptime(desde, "%Y-%m-%d"))
    if hasta:
        query = query.filter(InventoryMovement.movement_date <= datetime.strptime(hasta, "%Y-%m-%d").replace(hour=23, minute=59, second=59))
    if tipo in ("entrada", "salida", "ajuste"):
        query = query.filter(InventoryMovement.movement_type == tipo)
    if ref in REFERENCIAS_MOV:
        query = query.filter(InventoryMovement.reference_type == ref)
    if categoria.isdigit():
        query = query.filter(Product.category_id == int(categoria))
    if q:
        like = f"%{q}%"
        query = query.filter(
            (Product.name.ilike(like)) | (Product.sku.ilike(like)) | (Product.barcode.ilike(like))
        )

    movimientos = (query.order_by(InventoryMovement.movement_date.desc(), InventoryMovement.movement_id.desc())
                   .all())

    total_entradas = sum(m.quantity for m in movimientos if m.movement_type == "entrada")
    total_salidas = sum(m.quantity for m in movimientos if m.movement_type == "salida")
    ajustes = [m for m in movimientos if m.movement_type == "ajuste"]
    ajustes_pos = sum(_efecto_ajuste(m) for m in ajustes if _efecto_ajuste(m) > 0)
    ajustes_neg = sum(_efecto_ajuste(m) for m in ajustes if _efecto_ajuste(m) < 0)

    categorias = Category.query.order_by(Category.name).all()
    return (movimientos, total_entradas, total_salidas, ajustes_pos, ajustes_neg,
            desde, hasta, tipo, ref, categoria, q, categorias)


@reports_bp.route("/movimientos-inventario")
@login_required
@role_required("administrador")
def movimientos_inventario():
    (movimientos, total_entradas, total_salidas, ajustes_pos, ajustes_neg,
     desde, hasta, tipo, ref, categoria, q, categorias) = _obtener_movimientos_inventario()

    return render_template(
        "reports_movimientos_inventario.html",
        movimientos=movimientos,
        total_entradas=total_entradas,
        total_salidas=total_salidas,
        ajustes_pos=ajustes_pos,
        ajustes_neg=ajustes_neg,
        desde=desde,
        hasta=hasta,
        tipo=tipo,
        referencia=ref,
        categoria=categoria,
        q=q,
        categorias=categorias,
        etiqueta_referencia=ETIQUETA_REFERENCIA,
        generated_at=datetime.now().strftime("%d/%m/%Y %H:%M"),
    )


@reports_bp.route("/movimientos-inventario/excel")
@login_required
@role_required("administrador")
def movimientos_inventario_excel():
    (movimientos, total_entradas, total_salidas, ajustes_pos, ajustes_neg,
     desde, hasta, tipo, ref, categoria, q, _cat) = _obtener_movimientos_inventario()

    wb = Workbook()
    ws = wb.active
    ws.title = "Movimientos de Inventario"

    ws.merge_cells("A1:G1")
    ws["A1"] = "Movimientos de Inventario / Mermas"
    ws["A1"].font = Font(size=14, bold=True, color="145369")

    ws.merge_cells("A2:G2")
    ws["A2"] = f"Generado el {datetime.now().strftime('%d/%m/%Y %H:%M')} por {current_user.full_name}"
    ws["A2"].font = Font(size=9, italic=True, color="6b7c85")

    ws.merge_cells("A3:G3")
    ws["A3"] = f"Entradas: {total_entradas} | Salidas: {total_salidas} | Ajustes (+): {ajustes_pos} | Ajustes/mermas (-): {ajustes_neg}"
    ws["A3"].font = Font(size=9, italic=True, color="6b7c85")

    fila = 5
    encabezado_fill = PatternFill(start_color="145369", end_color="145369", fill_type="solid")
    encabezado_font = Font(bold=True, color="FFFFFF")
    for col_idx, titulo in enumerate(["Fecha", "Producto", "Tipo", "Referencia", "Cantidad", "Detalle", "Usuario"], start=1):
        celda = ws.cell(row=fila, column=col_idx, value=titulo)
        celda.font = encabezado_font
        celda.fill = encabezado_fill
        celda.alignment = Alignment(horizontal="center")
    fila += 1

    for m in movimientos:
        prod = m.product
        ws.cell(row=fila, column=1, value=m.movement_date.strftime("%d/%m/%Y %H:%M"))
        ws.cell(row=fila, column=2, value=(f"{prod.sku or ('PROD-' + str(prod.product_id))} - {prod.name}") if prod else "—")
        ws.cell(row=fila, column=3, value=m.movement_type.capitalize())
        ws.cell(row=fila, column=4, value=ETIQUETA_REFERENCIA.get(m.reference_type, m.reference_type))
        cant = m.quantity if m.movement_type == "entrada" else (-m.quantity if m.movement_type == "salida" else _efecto_ajuste(m))
        ws.cell(row=fila, column=5, value=cant)
        ws.cell(row=fila, column=6, value=m.notes or "")
        ws.cell(row=fila, column=7, value=m.user.full_name if m.user else "—")
        fila += 1

    anchos = [18, 42, 10, 20, 10, 40, 22]
    for i, ancho in enumerate(anchos, start=1):
        ws.column_dimensions[get_column_letter(i)].width = ancho

    buffer = io.BytesIO()
    wb.save(buffer)
    buffer.seek(0)

    nombre_archivo = f"movimientos_inventario_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
    return send_file(
        buffer,
        as_attachment=True,
        download_name=nombre_archivo,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


# =====================================================================
# REPORTE DE PRECIOS POR PRODUCTO (contado / credito / mayorista)
# =====================================================================

def _obtener_productos_precios():
    """Filtros compartidos del reporte de precios (HTML y Excel)."""
    cats = request.args.getlist("categoria")
    q = request.args.get("q", "").strip()
    solo_activos = request.args.get("activos", "1") == "1"

    query = Product.query
    if solo_activos:
        query = query.filter(Product.active == True)  # noqa: E712

    ids = []
    if cats:
        try:
            ids = [int(c) for c in cats]
            query = query.filter(Product.category_id.in_(ids))
        except ValueError:
            ids = []

    if q:
        like = f"%{q}%"
        query = query.filter(
            (Product.name.ilike(like)) | (Product.sku.ilike(like)) | (Product.barcode.ilike(like))
        )

    productos = query.order_by(Product.name).all()
    categorias = Category.query.order_by(Category.name).all()
    return productos, categorias, ids, q, solo_activos


@reports_bp.route("/precios")
@login_required
@role_required("administrador")
def precios_productos():
    productos, categorias, ids, q, solo_activos = _obtener_productos_precios()
    return render_template(
        "reports_precios.html",
        productos=productos,
        categorias=categorias,
        selected_categorias=[str(i) for i in ids],
        q=q,
        solo_activos=solo_activos,
        generated_at=datetime.now().strftime("%d/%m/%Y %H:%M"),
    )


@reports_bp.route("/precios/excel")
@login_required
@role_required("administrador")
def precios_productos_excel():
    productos, categorias, ids, q, solo_activos = _obtener_productos_precios()

    wb = Workbook()
    ws = wb.active
    ws.title = "Precios"

    ws.merge_cells("A1:G1")
    ws["A1"] = "Lista de Precios por Producto"
    ws["A1"].font = Font(size=14, bold=True, color="145369")

    ws.merge_cells("A2:G2")
    ws["A2"] = f"Generado el {datetime.now().strftime('%d/%m/%Y %H:%M')} por {current_user.full_name}"
    ws["A2"].font = Font(size=9, italic=True, color="6b7c85")

    columnas = ["Código", "Producto", "Categoría", "Costo", "Contado", "Crédito", "Mayorista"]
    fila = 4
    encabezado_fill = PatternFill(start_color="145369", end_color="145369", fill_type="solid")
    encabezado_font = Font(bold=True, color="FFFFFF")
    for col_idx, titulo in enumerate(columnas, start=1):
        celda = ws.cell(row=fila, column=col_idx, value=titulo)
        celda.font = encabezado_font
        celda.fill = encabezado_fill
        celda.alignment = Alignment(horizontal="center")
    fila += 1

    for p in productos:
        ws.cell(row=fila, column=1, value=p.sku or f"PROD-{p.product_id}")
        ws.cell(row=fila, column=2, value=p.name)
        ws.cell(row=fila, column=3, value=p.category.name if p.category else "Sin categoría")
        ws.cell(row=fila, column=4, value=round(float(p.cost_price or 0), 2))
        ws.cell(row=fila, column=5, value=round(float(p.sale_price or 0), 2))
        ws.cell(row=fila, column=6, value=round(float(p.price_credito or 0), 2))
        ws.cell(row=fila, column=7, value=round(float(p.price_mayorista or 0), 2))
        fila += 1

    anchos = [16, 42, 18, 10, 10, 10, 10]
    for i, ancho in enumerate(anchos, start=1):
        ws.column_dimensions[get_column_letter(i)].width = ancho

    buffer = io.BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    nombre = f"lista_precios_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
    return send_file(
        buffer,
        as_attachment=True,
        download_name=nombre,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


# =====================================================================
# REPORTE DE PAGOS A PROVEEDORES (con menú de selección)
# =====================================================================
def _obtener_pagos_proveedores():
    """
    Lógica compartida para el reporte de pagos a proveedores.
    Devuelve los filtros aplicados, los pagos agrupados por proveedor y los totales.
    """
    supplier_id = request.args.get("supplier_id", "").strip()
    metodo = request.args.get("metodo", "").strip()
    estado = request.args.get("estado", "").strip()
    desde = request.args.get("desde", "").strip()
    hasta = request.args.get("hasta", "").strip()

    # Filtros de columnas para imprimir/verificar solo lo que se desee
    ver_factura = request.args.get("ver_factura", "1") == "1"
    ver_referencia = request.args.get("ver_referencia", "1") == "1"
    ver_metodo = request.args.get("ver_metodo", "1") == "1"
    ver_vendedor = request.args.get("ver_vendedor", "1") == "1"
    ver_nota = request.args.get("ver_nota", "0") == "1"

    query = SupplierPayment.query.join(PurchaseInvoice)

    if supplier_id:
        query = query.filter(PurchaseInvoice.supplier_id == int(supplier_id))
    if metodo in ("efectivo", "cheque", "transferencia", "tarjeta", "otro"):
        query = query.filter(SupplierPayment.payment_method == metodo)
    if desde:
        query = query.filter(SupplierPayment.payment_date >= datetime.strptime(desde, "%Y-%m-%d"))
    if hasta:
        query = query.filter(SupplierPayment.payment_date < datetime.strptime(hasta, "%Y-%m-%d").replace(hour=23, minute=59, second=59))

    pagos = query.order_by(PurchaseInvoice.supplier_id, SupplierPayment.payment_date).all()

    if estado == "credito":
        pagos = [p for p in pagos if p.invoice.payment_type == "credito"]
    elif estado == "contado":
        pagos = [p for p in pagos if p.invoice.payment_type == "efectivo"]

    grouped = {}
    for p in pagos:
        key = p.invoice.supplier_id
        if key not in grouped:
            grouped[key] = {"proveedor": p.invoice.supplier, "pagos": [], "total": 0.0}
        grouped[key]["pagos"].append(p)
        grouped[key]["total"] += float(p.amount)

    grupos = sorted(grouped.values(), key=lambda g: g["proveedor"].name)
    grand_total = sum(g["total"] for g in grupos)

    suppliers = Supplier.query.order_by(Supplier.name).all()

    return (grupos, grand_total, supplier_id, metodo, estado, desde, hasta,
            ver_factura, ver_referencia, ver_metodo, ver_vendedor, ver_nota, suppliers)


@reports_bp.route("/pagos-proveedores")
@login_required
@role_required("administrador")
def pagos_proveedores():
    (grupos, grand_total, supplier_id, metodo, estado, desde, hasta,
     ver_factura, ver_referencia, ver_metodo, ver_vendedor, ver_nota, suppliers) = _obtener_pagos_proveedores()

    return render_template(
        "reports_pagos_proveedores.html",
        grupos=grupos,
        grand_total=grand_total,
        suppliers=suppliers,
        selected_supplier=supplier_id,
        selected_metodo=metodo,
        selected_estado=estado,
        desde=desde,
        hasta=hasta,
        ver_factura=ver_factura,
        ver_referencia=ver_referencia,
        ver_metodo=ver_metodo,
        ver_vendedor=ver_vendedor,
        ver_nota=ver_nota,
        generated_at=datetime.now().strftime("%d/%m/%Y %H:%M"),
    )


@reports_bp.route("/pagos-proveedores/excel")
@login_required
@role_required("administrador")
def pagos_proveedores_excel():
    (grupos, grand_total, *_, ver_factura, ver_referencia, ver_metodo, ver_vendedor, ver_nota, _sup) = _obtener_pagos_proveedores()

    wb = Workbook()
    ws = wb.active
    ws.title = "Pagos a Proveedores"

    ws.merge_cells("A1:F1")
    ws["A1"] = "Reporte de Pagos a Proveedores"
    ws["A1"].font = Font(size=14, bold=True, color="145369")

    ws.merge_cells("A2:F2")
    ws["A2"] = f"Generado el {datetime.now().strftime('%d/%m/%Y %H:%M')} por {current_user.full_name}"
    ws["A2"].font = Font(size=9, italic=True, color="6b7c85")

    fila = 4
    encabezado_fill = PatternFill(start_color="145369", end_color="145369", fill_type="solid")
    encabezado_font = Font(bold=True, color="FFFFFF")

    for g in grupos:
        ws.merge_cells(f"A{fila}:F{fila}")
        celda = ws[f"A{fila}"]
        celda.value = f"{g['proveedor'].name}" + (f" — RUC {g['proveedor'].ruc}" if g["proveedor"].ruc else "")
        celda.font = Font(bold=True, size=11)
        celda.fill = PatternFill(start_color="e3e8ec", end_color="e3e8ec", fill_type="solid")
        fila += 1

        columnas = ["Fecha", "Monto"]
        if ver_factura:
            columnas.append("Factura")
        if ver_referencia:
            columnas.append("Comprobante")
        if ver_metodo:
            columnas.append("Método")
        if ver_vendedor:
            columnas.append("Registrado por")
        if ver_nota:
            columnas.append("Nota")
        num_cols = len(columnas)

        for col_idx, titulo in enumerate(columnas, start=1):
            celda = ws.cell(row=fila, column=col_idx, value=titulo)
            celda.font = encabezado_font
            celda.fill = encabezado_fill
            celda.alignment = Alignment(horizontal="center")
        fila += 1

        for p in g["pagos"]:
            col = 1
            ws.cell(row=fila, column=col, value=p.payment_date.strftime("%d/%m/%Y")); col += 1
            ws.cell(row=fila, column=col, value=round(float(p.amount), 2)); col += 1
            if ver_factura:
                ws.cell(row=fila, column=col, value=f"#{p.invoice.invoice_id}" + (f" {p.invoice.invoice_number}" if p.invoice.invoice_number else "")); col += 1
            if ver_referencia:
                ws.cell(row=fila, column=col, value=p.receipt_number or ""); col += 1
            if ver_metodo:
                ws.cell(row=fila, column=col, value=p.metodo_label()); col += 1
            if ver_vendedor:
                ws.cell(row=fila, column=col, value=p.registered_by_user.full_name if p.registered_by_user else ""); col += 1
            if ver_nota:
                ws.cell(row=fila, column=col, value=p.notes or ""); col += 1
            fila += 1

        ws.cell(row=fila, column=1, value="Subtotal proveedor:").font = Font(bold=True)
        ws.cell(row=fila, column=2, value=round(g["total"], 2)).font = Font(bold=True)
        fila += 2

    ws.cell(row=fila, column=1, value="TOTAL GENERAL:").font = Font(bold=True, size=11)
    ws.cell(row=fila, column=2, value=round(grand_total, 2)).font = Font(bold=True, size=11)

    anchos = [12, 12, 14, 16, 16, 20]
    for i, ancho in enumerate(anchos, start=1):
        ws.column_dimensions[get_column_letter(i)].width = ancho

    buffer = io.BytesIO()
    wb.save(buffer)
    buffer.seek(0)

    nombre_archivo = f"pagos_proveedores_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
    return send_file(
        buffer,
        as_attachment=True,
        download_name=nombre_archivo,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


# =====================================================================
# RECOMENDACIONES AL DUENO (que producto ofertar / vender mas)
# =====================================================================

@reports_bp.route("/recomendaciones")
@login_required
@role_required("administrador")
def recomendaciones():
    dias = request.args.get("dias", "30")
    try:
        dias = int(dias)
    except (TypeError, ValueError):
        dias = 30
    if dias not in (7, 15, 30, 60, 90):
        dias = 30
    desde = datetime.now() - timedelta(days=dias)

    ventas = Sale.query.filter(Sale.liquidada == True, Sale.sale_date >= desde).all()  # noqa: E712

    # Agregado por producto en el periodo
    agg = {}
    for s in ventas:
        for d in s.details:
            e = agg.setdefault(d.product_id, {"units": 0, "revenue": 0.0, "profit": 0.0})
            e["units"] += d.quantity
            e["revenue"] += float(d.unit_price) * d.quantity
            e["profit"] += (float(d.unit_price) - float(d.unit_cost)) * d.quantity

    productos = Product.query.filter_by(active=True).all()
    info = []
    for p in productos:
        a = agg.get(p.product_id, {"units": 0, "revenue": 0.0, "profit": 0.0})
        costo = float(p.cost_price or 0)
        precio = float(p.sale_price or 0)
        margen = ((precio - costo) / costo * 100) if costo > 0 else 0
        info.append({
            "product": p, "units": a["units"], "revenue": a["revenue"], "profit": a["profit"],
            "margen": margen, "stock": p.total_stock(), "min_stock": p.min_stock or 0,
            "costo": costo, "precio": precio,
        })

    n = len(info) or 1
    unidades_prom = sum(x["units"] for x in info) / n
    margen_prom = sum(x["margen"] for x in info) / n

    top_rentables = sorted(info, key=lambda x: -x["profit"])[:8]
    top_vendidos = sorted(info, key=lambda x: -x["units"])[:8]

    # Ofertar mas: buen margen y poca venta, con stock disponible
    umbral_margen = max(margen_prom, 15)
    ofertar = [x for x in info if x["stock"] > 0 and x["margen"] >= umbral_margen and x["units"] < unidades_prom]
    ofertar = sorted(ofertar, key=lambda x: (-x["margen"], x["units"]))[:8]

    # Reponer: se vende bien y el stock esta bajo
    reponer = [x for x in info if x["units"] >= unidades_prom and (x["stock"] <= x["min_stock"] or x["stock"] < x["units"])]
    reponer = sorted(reponer, key=lambda x: -x["units"])[:8]

    # Estancados: tienen stock pero no se vendieron en el periodo
    estancados = [x for x in info if x["stock"] > 0 and x["units"] == 0]
    estancados = sorted(estancados, key=lambda x: -x["stock"])[:8]

    total_ventas = sum(x["revenue"] for x in info)
    total_ganancia = sum(x["profit"] for x in info)

    # Ganancia potencial estimada si se venden los estancados (usando su margen actual)
    ganancia_potencial = sum(max(0, (x["precio"] - x["costo"])) * x["stock"] for x in estancados)
    capital_estancado = sum(x["costo"] * x["stock"] for x in estancados)

    return render_template(
        "reports_recomendaciones.html",
        dias=dias,
        num_ventas=len(ventas),
        total_ventas=total_ventas,
        total_ganancia=total_ganancia,
        top_rentables=top_rentables,
        top_vendidos=top_vendidos,
        ofertar=ofertar,
        reponer=reponer,
        estancados=estancados,
        unidades_prom=unidades_prom,
        margen_prom=margen_prom,
        capital_estancado=capital_estancado,
        ganancia_potencial=ganancia_potencial,
        generated_at=datetime.now().strftime("%d/%m/%Y %H:%M"),
    )


# =====================================================================
# COMISIONES DE VENDEDORES
# =====================================================================

@reports_bp.route("/comisiones")
@login_required
@role_required("administrador")
def comisiones():
    desde = request.args.get("desde", "").strip()
    hasta = request.args.get("hasta", "").strip()
    try:
        d = datetime.strptime(desde, "%Y-%m-%d").date() if desde else date.today().replace(day=1)
    except ValueError:
        d = date.today().replace(day=1)
    try:
        h = datetime.strptime(hasta, "%Y-%m-%d").date() if hasta else date.today()
    except ValueError:
        h = date.today()
    if h < d:
        h = d
    inicio = datetime.combine(d, datetime.min.time())
    fin = datetime.combine(h, datetime.max.time())

    sellers = Seller.query.order_by(Seller.name).all()
    filas = []
    for s in sellers:
        ventas = Sale.query.filter(Sale.liquidada == True,  # noqa: E712
                                   Sale.vendedor_id == s.seller_id,
                                   Sale.sale_date >= inicio, Sale.sale_date <= fin).all()
        total = sum(float(v.total_amount or 0) for v in ventas)
        pct = float(s.commission_percent or 0)
        comision = round(total * pct / 100.0, 2)
        pagos = CommissionPayment.query.filter(CommissionPayment.seller_id == s.seller_id,
                                               CommissionPayment.fecha >= d,
                                               CommissionPayment.fecha <= h).all()
        pagado = round(sum(float(p.amount) for p in pagos), 2)
        filas.append({
            "seller": s, "num": len(ventas), "ventas": round(total, 2),
            "pct": pct, "comision": comision, "pagado": pagado, "saldo": round(comision - pagado, 2),
        })

    totales = {
        "ventas": sum(f["ventas"] for f in filas),
        "comision": sum(f["comision"] for f in filas),
        "pagado": sum(f["pagado"] for f in filas),
        "saldo": sum(f["saldo"] for f in filas),
    }
    pagos = (CommissionPayment.query.filter(CommissionPayment.fecha >= d, CommissionPayment.fecha <= h)
             .order_by(CommissionPayment.fecha.desc()).limit(100).all())
    return render_template("reports_comisiones.html", filas=filas, pagos=pagos,
                           desde=d.isoformat(), hasta=h.isoformat(), totales=totales,
                           sellers=sellers, generated_at=datetime.now().strftime("%d/%m/%Y %H:%M"))


@reports_bp.route("/comisiones/pagar", methods=["POST"])
@login_required
@role_required("administrador")
def comision_pagar():
    seller = Seller.query.get(request.form.get("seller_id")) if request.form.get("seller_id") else None
    try:
        fecha = datetime.strptime(request.form.get("fecha", ""), "%Y-%m-%d").date()
    except (ValueError, TypeError):
        fecha = date.today()
    try:
        monto = float(request.form.get("amount") or 0)
    except (TypeError, ValueError):
        monto = 0
    if not seller or monto <= 0:
        flash("Selecciona el vendedor y un monto mayor a cero.", "danger")
        return redirect(url_for("reports.comisiones"))
    db.session.add(CommissionPayment(
        seller_id=seller.seller_id, fecha=fecha, amount=monto,
        periodo=request.form.get("periodo", "").strip() or None,
        notas=request.form.get("notas", "").strip() or None,
        created_by=current_user.user_id,
    ))
    db.session.commit()
    flash(f"Comisión pagada a {seller.name}: ${monto:.2f}.", "success")
    return redirect(url_for("reports.comisiones"))


@reports_bp.route("/comisiones/pago/<int:payment_id>/eliminar", methods=["POST"])
@login_required
@role_required("administrador")
def comision_pago_eliminar(payment_id):
    pago = CommissionPayment.query.get_or_404(payment_id)
    db.session.delete(pago)
    db.session.commit()
    flash("Pago de comisión eliminado.", "info")
    return redirect(url_for("reports.comisiones"))


# =====================================================================
# METAS Y OBJETIVOS DE VENTAS
# =====================================================================

MESES_NOMBRE = ["", "Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio", "Julio",
                "Agosto", "Septiembre", "Octubre", "Noviembre", "Diciembre"]


def _ventas_de_meta(anio, mes, seller_id, bodega):
    inicio = datetime(anio, mes, 1)
    fin = datetime(anio + 1, 1, 1) if mes == 12 else datetime(anio, mes + 1, 1)
    q = Sale.query.filter(Sale.liquidada == True,  # noqa: E712
                          Sale.sale_date >= inicio, Sale.sale_date < fin)
    if seller_id:
        q = q.filter(Sale.vendedor_id == seller_id)
    if bodega:
        q = q.filter(Sale.bodega == bodega)
    return sum(float(s.total_amount or 0) for s in q.all())


@reports_bp.route("/metas")
@login_required
@role_required("administrador")
def metas():
    try:
        anio = int(request.args.get("anio", date.today().year))
    except (TypeError, ValueError):
        anio = date.today().year

    hoy = date.today()
    goals = SalesGoal.query.filter_by(anio=anio).order_by(SalesGoal.mes, SalesGoal.goal_id).all()

    filas = []
    for g in goals:
        vendido = _ventas_de_meta(anio, g.mes, g.seller_id, g.bodega)
        meta = float(g.meta or 0)
        pct = round(vendido / meta * 100, 1) if meta else 0

        proyeccion = None
        if anio == hoy.year and g.mes == hoy.month and hoy.day > 0:
            dias_mes = monthrange(anio, g.mes)[1]
            proyeccion = round(vendido / hoy.day * dias_mes, 2)

        filas.append({
            "goal": g, "mes_nombre": MESES_NOMBRE[g.mes], "vendido": round(vendido, 2),
            "meta": meta, "pct": pct, "saldo": round(max(0, meta - vendido), 2),
            "proyeccion": proyeccion,
        })

    totales = {
        "meta": sum(f["meta"] for f in filas),
        "vendido": sum(f["vendido"] for f in filas),
    }
    totales["pct"] = round(totales["vendido"] / totales["meta"] * 100, 1) if totales["meta"] else 0

    return render_template("reports_metas.html", filas=filas, anio=anio, totales=totales,
                           sellers=Seller.query.order_by(Seller.name).all(),
                           meses=MESES_NOMBRE, hoy=hoy,
                           generated_at=datetime.now().strftime("%d/%m/%Y %H:%M"))


@reports_bp.route("/metas/nueva", methods=["POST"])
@login_required
@role_required("administrador")
def meta_nueva():
    try:
        anio = int(request.form.get("anio") or date.today().year)
        mes = int(request.form.get("mes") or date.today().month)
        meta = float(request.form.get("meta") or 0)
    except (TypeError, ValueError):
        flash("Datos de la meta inválidos.", "danger")
        return redirect(url_for("reports.metas"))

    seller_id = request.form.get("seller_id") or None
    from app.stock import es_ubicacion_valida
    bodega = request.form.get("bodega") or None
    if not (bodega and es_ubicacion_valida(bodega)):
        bodega = None
    if meta <= 0:
        flash("La meta debe ser mayor a cero.", "danger")
        return redirect(url_for("reports.metas", anio=anio))

    db.session.add(SalesGoal(
        anio=anio, mes=max(1, min(12, mes)), meta=meta,
        seller_id=int(seller_id) if seller_id else None,
        bodega=bodega, created_by=current_user.user_id,
    ))
    db.session.commit()
    flash(f"Meta de ${meta:.2f} registrada para {MESES_NOMBRE[max(1, min(12, mes))]} {anio}.", "success")
    return redirect(url_for("reports.metas", anio=anio))


@reports_bp.route("/metas/<int:goal_id>/eliminar", methods=["POST"])
@login_required
@role_required("administrador")
def meta_eliminar(goal_id):
    goal = SalesGoal.query.get_or_404(goal_id)
    anio = goal.anio
    db.session.delete(goal)
    db.session.commit()
    flash("Meta eliminada.", "info")
    return redirect(url_for("reports.metas", anio=anio))


# =====================================================================
# CUENTAS POR COBRAR / PAGAR (antiguedad de saldos)
# =====================================================================

BUCKETS = ["al_dia", "d1_30", "d31_60", "d61_90", "mas90"]
BUCKET_LABELS = {
    "al_dia": "Al día",
    "d1_30": "1-30 días",
    "d31_60": "31-60 días",
    "d61_90": "61-90 días",
    "mas90": "+90 días",
}


def _bucket_de(dias):
    if dias <= 0:
        return "al_dia"
    if dias <= 30:
        return "d1_30"
    if dias <= 60:
        return "d31_60"
    if dias <= 90:
        return "d61_90"
    return "mas90"


@reports_bp.route("/cuentas")
@login_required
@role_required("administrador")
def cuentas():
    hoy = date.today()

    # --- Por cobrar (clientes) ---
    cobrar = {}
    for v in Sale.query.filter(Sale.liquidada == True, Sale.status != "pagado").all():  # noqa: E712
        saldo = v.saldo_pendiente()
        if saldo <= 0.009:
            continue
        ref = v.due_date or (v.sale_date.date() if v.sale_date else hoy)
        dias = (hoy - ref).days
        e = cobrar.setdefault(v.customer_id, {
            "nombre": v.customer.full_name if v.customer else "—",
            "total": 0.0, "vencido": 0.0, "buckets": {k: 0.0 for k in BUCKETS},
        })
        e["total"] += saldo
        e["buckets"][_bucket_de(dias)] += saldo
        if dias > 0:
            e["vencido"] += saldo
    cobrar_lista = sorted(cobrar.values(), key=lambda x: -x["total"])

    # --- Por pagar (proveedores) ---
    pagar = {}
    for p in PurchaseInvoice.query.filter(PurchaseInvoice.status != "pagado").all():
        saldo = p.saldo_pendiente()
        if saldo <= 0.009:
            continue
        ref = p.due_date or p.invoice_date or hoy
        dias = (hoy - ref).days
        e = pagar.setdefault(p.supplier_id, {
            "nombre": p.supplier.name if p.supplier else "—",
            "total": 0.0, "vencido": 0.0, "buckets": {k: 0.0 for k in BUCKETS},
        })
        e["total"] += saldo
        e["buckets"][_bucket_de(dias)] += saldo
        if dias > 0:
            e["vencido"] += saldo
    pagar_lista = sorted(pagar.values(), key=lambda x: -x["total"])

    def _totales(lista):
        return {
            "total": sum(x["total"] for x in lista),
            "vencido": sum(x["vencido"] for x in lista),
            "buckets": {k: sum(x["buckets"][k] for x in lista) for k in BUCKETS},
        }

    return render_template("reports_cuentas.html",
                           cobrar=cobrar_lista, pagar=pagar_lista,
                           totales_cobrar=_totales(cobrar_lista),
                           totales_pagar=_totales(pagar_lista),
                           buckets=BUCKETS, bucket_labels=BUCKET_LABELS,
                           generated_at=datetime.now().strftime("%d/%m/%Y %H:%M"))


# =====================================================================
# AUDITORIA (log de acciones)
# =====================================================================

def _filtrar_auditoria():
    """Filtros compartidos del modulo de auditoria (HTML y Excel)."""
    usuario = request.args.get("usuario", "").strip()
    accion = request.args.get("accion", "").strip()
    desde = request.args.get("desde", "").strip()
    hasta = request.args.get("hasta", "").strip()

    q = AuditLog.query
    if usuario:
        q = q.filter(AuditLog.username.ilike(f"%{usuario}%"))
    if accion:
        q = q.filter(AuditLog.accion.ilike(f"%{accion}%"))
    if desde:
        try:
            q = q.filter(AuditLog.created_at >= datetime.strptime(desde, "%Y-%m-%d"))
        except ValueError:
            pass
    if hasta:
        try:
            q = q.filter(AuditLog.created_at <= datetime.strptime(hasta, "%Y-%m-%d").replace(hour=23, minute=59, second=59))
        except ValueError:
            pass
    return q, usuario, accion, desde, hasta


@reports_bp.route("/auditoria")
@login_required
@role_required("administrador")
def auditoria():
    q, usuario, accion, desde, hasta = _filtrar_auditoria()
    logs = q.order_by(AuditLog.id.desc()).limit(500).all()
    return render_template("audit_list.html", logs=logs, usuario=usuario, accion=accion,
                           desde=desde, hasta=hasta,
                           generated_at=datetime.now().strftime("%d/%m/%Y %H:%M"))


@reports_bp.route("/auditoria/excel")
@login_required
@role_required("administrador")
def auditoria_excel():
    q, usuario, accion, desde, hasta = _filtrar_auditoria()
    logs = q.order_by(AuditLog.id.desc()).limit(10000).all()

    wb = Workbook()
    ws = wb.active
    ws.title = "Auditoria"

    ws.merge_cells("A1:G1")
    ws["A1"] = "Registro de Auditoría"
    ws["A1"].font = Font(size=14, bold=True, color="145369")

    ws.merge_cells("A2:G2")
    ws["A2"] = f"Generado el {datetime.now().strftime('%d/%m/%Y %H:%M')} por {current_user.full_name}"
    ws["A2"].font = Font(size=9, italic=True, color="6b7c85")

    filtros = []
    if usuario:
        filtros.append(f"Usuario: {usuario}")
    if accion:
        filtros.append(f"Acción: {accion}")
    if desde:
        filtros.append(f"Desde: {desde}")
    if hasta:
        filtros.append(f"Hasta: {hasta}")
    ws.merge_cells("A3:G3")
    ws["A3"] = " | ".join(filtros) if filtros else "Sin filtros"
    ws["A3"].font = Font(size=9, italic=True, color="6b7c85")

    encabezado_fill = PatternFill(start_color="145369", end_color="145369", fill_type="solid")
    encabezado_font = Font(bold=True, color="FFFFFF")
    fila = 5
    for col_idx, titulo in enumerate(["Fecha", "Usuario", "Acción", "Entidad", "ID", "Detalle", "IP"], start=1):
        celda = ws.cell(row=fila, column=col_idx, value=titulo)
        celda.font = encabezado_font
        celda.fill = encabezado_fill
        celda.alignment = Alignment(horizontal="center")
    fila += 1

    for l in logs:
        ws.cell(row=fila, column=1, value=l.fecha_str())
        ws.cell(row=fila, column=2, value=l.username or "")
        ws.cell(row=fila, column=3, value=l.accion)
        ws.cell(row=fila, column=4, value=l.entidad or "")
        ws.cell(row=fila, column=5, value=l.entidad_id or "")
        ws.cell(row=fila, column=6, value=l.detalle or "")
        ws.cell(row=fila, column=7, value=l.ip or "")
        fila += 1

    for i, ancho in enumerate([19, 18, 24, 14, 10, 55, 16], start=1):
        ws.column_dimensions[get_column_letter(i)].width = ancho

    buffer = io.BytesIO()
    wb.save(buffer)
    buffer.seek(0)

    nombre_archivo = f"auditoria_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
    return send_file(
        buffer,
        as_attachment=True,
        download_name=nombre_archivo,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


ACCIONES_RESUMEN = [
    ("login", "Ingresos"),
    ("venta_creada", "Ventas"),
    ("venta_editada", "Ventas edit."),
    ("venta_eliminada", "Ventas elim."),
    ("pago_venta", "Cobros"),
    ("compra_creada", "Compras"),
    ("pago_proveedor", "Pagos prov."),
    ("producto_editado", "Prod. edit."),
    ("ajuste_stock", "Ajustes"),
    ("transferencia_creada", "Transfer."),
    ("nota_credito_creada", "N. crédito"),
    ("gasto_creado", "Gastos"),
]


@reports_bp.route("/auditoria/resumen")
@login_required
@role_required("administrador")
def auditoria_resumen():
    """Resumen de actividad por usuario y por mes (para la revision periodica)."""
    desde = request.args.get("desde", "").strip()
    hasta = request.args.get("hasta", "").strip()
    usuario = request.args.get("usuario", "").strip()

    # Por defecto, ultimos 3 meses
    if not desde and not hasta:
        hoy = date.today()
        desde = (hoy - timedelta(days=90)).isoformat()
        hasta = hoy.isoformat()

    q = AuditLog.query
    if usuario:
        q = q.filter(AuditLog.username.ilike(f"%{usuario}%"))
    if desde:
        try:
            q = q.filter(AuditLog.created_at >= datetime.strptime(desde, "%Y-%m-%d"))
        except ValueError:
            pass
    if hasta:
        try:
            q = q.filter(AuditLog.created_at <= datetime.strptime(hasta, "%Y-%m-%d").replace(hour=23, minute=59, second=59))
        except ValueError:
            pass
    logs = q.order_by(AuditLog.id.desc()).limit(20000).all()

    por_usuario = {}
    por_mes = {}
    for l in logs:
        u = l.username or "(desconocido)"
        d = por_usuario.setdefault(u, {})
        d[l.accion] = d.get(l.accion, 0) + 1
        d["_total"] = d.get("_total", 0) + 1

        mes = l.created_at.strftime("%Y-%m") if l.created_at else "—"
        dm = por_mes.setdefault(mes, {})
        dm[l.accion] = dm.get(l.accion, 0) + 1
        dm["_total"] = dm.get("_total", 0) + 1

    usuarios = sorted(por_usuario.items(), key=lambda kv: kv[1].get("_total", 0), reverse=True)
    meses = sorted(por_mes.items(), key=lambda kv: kv[0], reverse=True)

    return render_template(
        "audit_resumen.html",
        ACCIONES=ACCIONES_RESUMEN,
        usuarios=usuarios,
        meses=meses,
        desde=desde,
        hasta=hasta,
        usuario=usuario,
        total_registros=len(logs),
        generated_at=datetime.now().strftime("%d/%m/%Y %H:%M"),
    )


# =====================================================================
# PANEL DEL DUENO (indicadores avanzados)
# =====================================================================
def _mes_menos(n_meses, ref):
    y, m = ref.year, ref.month - n_meses
    while m <= 0:
        m += 12
        y -= 1
    return y, m


@reports_bp.route("/panel-dueno")
@login_required
@role_required("administrador")
def panel_dueno():
    hoy = date.today()

    # Ultimos 6 meses (incluyendo el actual)
    meses = []
    for i in range(5, -1, -1):
        y, m = _mes_menos(i, hoy)
        inicio = datetime(y, m, 1)
        fm = m + 1
        fy = y
        if fm > 12:
            fm = 1
            fy += 1
        fin = datetime(fy, fm, 1)

        ventas = Sale.query.filter(
            Sale.liquidada == True,  # noqa: E712
            Sale.sale_date >= inicio, Sale.sale_date < fin).all()
        tv = sum(float(s.total_amount or 0) for s in ventas)
        tc = sum(float(s.total_cost or 0) for s in ventas)
        gastos = Expense.query.filter(Expense.expense_date >= inicio.date(),
                                      Expense.expense_date < fin.date()).all()
        tg = sum(float(g.amount) for g in gastos)
        meses.append({
            "label": inicio.strftime("%b %Y"),
            "ventas": round(tv, 2),
            "costo": round(tc, 2),
            "gastos": round(tg, 2),
            "utilidad": round(tv - tc, 2),
            "neta": round(tv - tc - tg, 2),
            "num": len(ventas),
        })

    actual = meses[-1]
    anterior = meses[-2] if len(meses) >= 2 else None
    crecimiento = None
    if anterior and anterior["ventas"] > 0:
        crecimiento = (actual["ventas"] - anterior["ventas"]) / anterior["ventas"] * 100

    ticket = (actual["ventas"] / actual["num"]) if actual["num"] else 0

    # Top productos por ganancia del mes actual
    inicio_mes = datetime(hoy.year, hoy.month, 1)
    ventas_mes = Sale.query.filter(Sale.liquidada == True, Sale.sale_date >= inicio_mes).all()  # noqa: E712
    agg = {}
    for s in ventas_mes:
        for d in s.details:
            e = agg.setdefault(d.product_id, {"product": d.product, "profit": 0.0, "units": 0})
            e["profit"] += (float(d.unit_price) - float(d.unit_cost)) * d.quantity
            e["units"] += d.quantity
    top_productos = sorted(agg.values(), key=lambda x: -x["profit"])[:10]

    return render_template(
        "reports_panel_dueno.html",
        meses=meses,
        actual=actual,
        crecimiento=crecimiento,
        ticket=ticket,
        top_productos=top_productos,
        generado=datetime.now().strftime("%d/%m/%Y %H:%M"),
    )

from app.models.expenses import categorias_gasto_disponibles, etiqueta_categoria_gasto


def _filtros_gastos():
    desde = request.args.get("desde", "").strip()
    hasta = request.args.get("hasta", "").strip()
    categoria = request.args.get("categoria", "").strip()
    caja_user_id = request.args.get("caja_user_id", "").strip()
    seller_id = request.args.get("seller_id", "").strip()

    query = Expense.query
    if categoria:
        query = query.filter(Expense.category == categoria)
    if caja_user_id.isdigit():
        query = query.filter(Expense.caja_user_id == int(caja_user_id))
    if seller_id.isdigit():
        query = query.filter(Expense.seller_id == int(seller_id))
    if desde:
        try:
            query = query.filter(Expense.expense_date >= datetime.strptime(desde, "%Y-%m-%d").date())
        except ValueError:
            pass
    if hasta:
        try:
            query = query.filter(Expense.expense_date <= datetime.strptime(hasta, "%Y-%m-%d").date())
        except ValueError:
            pass

    gastos = query.order_by(Expense.expense_date, Expense.expense_id).all()
    total = sum(float(g.amount) for g in gastos)

    # Desglose por categoria (incluye categorias escritas manualmente)
    por_categoria = {}
    for g in gastos:
        etiqueta = etiqueta_categoria_gasto(g.category)
        por_categoria[etiqueta] = por_categoria.get(etiqueta, 0.0) + float(g.amount)
    desglose = sorted(por_categoria.items(), key=lambda kv: -kv[1])

    return gastos, total, desglose, desde, hasta, categoria, caja_user_id, seller_id


@reports_bp.route("/gastos")
@login_required
@role_required("administrador")
def gastos_reporte():
    gastos, total, desglose, desde, hasta, categoria, caja_user_id, seller_id = _filtros_gastos()
    categorias = categorias_gasto_disponibles()
    return render_template(
        "reports_gastos.html",
        gastos=gastos, total=total, desglose=desglose,
        categorias=categorias, categoria_label=dict(categorias),
        usuarios=User.query.order_by(User.full_name).all(),
        vendedores=Seller.query.order_by(Seller.name).all(),
        desde=desde, hasta=hasta, selected_categoria=categoria,
        selected_caja=caja_user_id, selected_seller=seller_id,
        generated_at=datetime.now().strftime("%d/%m/%Y %H:%M"),
    )


@reports_bp.route("/gastos/excel")
@login_required
@role_required("administrador")
def gastos_reporte_excel():
    gastos, total, desglose, desde, hasta, categoria, caja_user_id, seller_id = _filtros_gastos()

    wb = Workbook()
    ws = wb.active
    ws.title = "Gastos"

    ws.merge_cells("A1:H1")
    ws["A1"] = "Reporte de Gastos"
    ws["A1"].font = Font(size=14, bold=True, color="145369")
    ws.merge_cells("A2:H2")
    ws["A2"] = f"Generado el {datetime.now().strftime('%d/%m/%Y %H:%M')} por {current_user.full_name}"
    ws["A2"].font = Font(size=9, italic=True, color="6b7c85")

    encabezado_fill = PatternFill(start_color="145369", end_color="145369", fill_type="solid")
    encabezado_font = Font(bold=True, color="FFFFFF")
    columnas = ["Fecha", "Categoría", "Descripción", "Caja", "Vendedor", "Personal", "Forma de pago", "Monto"]
    fila = 4
    for col_idx, titulo in enumerate(columnas, start=1):
        celda = ws.cell(row=fila, column=col_idx, value=titulo)
        celda.font = encabezado_font
        celda.fill = encabezado_fill
        celda.alignment = Alignment(horizontal="center")
    fila += 1

    for g in gastos:
        ws.cell(row=fila, column=1, value=g.expense_date.strftime("%d/%m/%Y"))
        ws.cell(row=fila, column=2, value=g.category_label())
        ws.cell(row=fila, column=3, value=g.description or "")
        ws.cell(row=fila, column=4, value=(g.caja_user.full_name if g.caja_user else ""))
        ws.cell(row=fila, column=5, value=(g.seller.name if g.seller else ""))
        ws.cell(row=fila, column=6, value=g.employee.name if g.employee else "")
        ws.cell(row=fila, column=7, value=g.payment_method_label())
        ws.cell(row=fila, column=8, value=round(float(g.amount), 2))
        fila += 1

    ws.cell(row=fila, column=7, value="TOTAL:").font = Font(bold=True, size=11)
    ws.cell(row=fila, column=8, value=round(total, 2)).font = Font(bold=True, size=11)

    for i, ancho in enumerate([12, 20, 40, 24, 24, 24, 16, 12], start=1):
        ws.column_dimensions[get_column_letter(i)].width = ancho

    buffer = io.BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    return send_file(
        buffer, as_attachment=True,
        download_name=f"gastos_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx",
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


# =====================================================================
# REPORTE DE GANANCIAS (Ventas - Costo - Gastos)
# =====================================================================

def _rango_fechas_reportes():
    desde = request.args.get("desde", "").strip()
    hasta = request.args.get("hasta", "").strip()
    d = h = None
    if desde:
        try:
            d = datetime.strptime(desde, "%Y-%m-%d")
        except ValueError:
            d = None
    if hasta:
        try:
            h = datetime.strptime(hasta, "%Y-%m-%d").replace(hour=23, minute=59, second=59)
        except ValueError:
            h = None
    return d, h, desde, hasta


def _calcular_ganancias():
    d, h, desde, hasta = _rango_fechas_reportes()
    vendedor_id = request.args.get("vendedor_id", "").strip()

    # Ventas reales (liquidadas) del periodo
    vq = Sale.query.filter(Sale.liquidada == True)  # noqa: E712
    if d:
        vq = vq.filter(Sale.sale_date >= d)
    if h:
        vq = vq.filter(Sale.sale_date <= h)
    if vendedor_id.isdigit():
        vq = vq.filter(Sale.user_id == int(vendedor_id))
    ventas = vq.all()

    total_ventas = sum(float(v.total_amount or 0) for v in ventas)
    total_costo = sum(float(v.total_cost or 0) for v in ventas)
    utilidad_bruta = total_ventas - total_costo

    # Gastos del periodo
    gq = Expense.query
    if d:
        gq = gq.filter(Expense.expense_date >= d.date())
    if h:
        gq = gq.filter(Expense.expense_date <= h.date())
    gastos = gq.all()
    total_gastos = sum(float(g.amount) for g in gastos)

    por_categoria = {}
    for g in gastos:
        por_categoria[g.category] = por_categoria.get(g.category, 0.0) + float(g.amount)
    desglose = sorted(por_categoria.items(), key=lambda kv: -kv[1])

    ganancia_neta = utilidad_bruta - total_gastos

    return {
        "num_ventas": len(ventas),
        "total_ventas": total_ventas,
        "total_costo": total_costo,
        "utilidad_bruta": utilidad_bruta,
        "total_gastos": total_gastos,
        "ganancia_neta": ganancia_neta,
        "desglose": desglose,
        "desde": desde,
        "hasta": hasta,
        "vendedor_id": vendedor_id,
    }


@reports_bp.route("/ganancias")
@login_required
@role_required("administrador")
def ganancias_reporte():
    datos = _calcular_ganancias()
    return render_template(
        "reports_ganancias.html",
        datos=datos,
        categoria_label=CATEGORIA_GASTO_LABEL,
        vendedores=User.query.order_by(User.full_name).all(),
        generated_at=datetime.now().strftime("%d/%m/%Y %H:%M"),
    )


@reports_bp.route("/ganancias/excel")
@login_required
@role_required("administrador")
def ganancias_reporte_excel():
    datos = _calcular_ganancias()

    wb = Workbook()
    ws = wb.active
    ws.title = "Ganancias"

    ws.merge_cells("A1:B1")
    ws["A1"] = "Reporte de Ganancias"
    ws["A1"].font = Font(size=14, bold=True, color="145369")
    ws.merge_cells("A2:B2")
    ws["A2"] = f"Generado el {datetime.now().strftime('%d/%m/%Y %H:%M')} por {current_user.full_name}"
    ws["A2"].font = Font(size=9, italic=True, color="6b7c85")

    fila = 4
    def add(label, valor, bold=False):
        nonlocal fila
        c1 = ws.cell(row=fila, column=1, value=label)
        c2 = ws.cell(row=fila, column=2, value=round(valor, 2))
        if bold:
            c1.font = Font(bold=True); c2.font = Font(bold=True)
        fila += 1

    add("N° de ventas", datos["num_ventas"])
    add("Ventas totales", datos["total_ventas"], True)
    add("Costo de ventas", datos["total_costo"])
    add("Utilidad bruta", datos["utilidad_bruta"], True)
    add("Gastos totales", datos["total_gastos"], True)
    add("GANANCIA NETA", datos["ganancia_neta"], True)

    fila += 1
    ws.cell(row=fila, column=1, value="Gastos por categoría").font = Font(bold=True)
    fila += 1
    for key, monto in datos["desglose"]:
        ws.cell(row=fila, column=1, value=CATEGORIA_GASTO_LABEL.get(key, key))
        ws.cell(row=fila, column=2, value=round(monto, 2))
        fila += 1

    ws.column_dimensions["A"].width = 34
    ws.column_dimensions["B"].width = 16

    buffer = io.BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    return send_file(
        buffer, as_attachment=True,
        download_name=f"ganancias_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx",
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


# =====================================================================
# RECORDATORIOS DE PAGO (cobranza por WhatsApp y correo)
# =====================================================================

def _normalizar_telefono(tel):
    if not tel:
        return ""
    d = "".join(ch for ch in str(tel) if ch.isdigit())
    if d.startswith("0"):
        d = "593" + d[1:]
    return d


def _cobros_por_cliente(dias=15):
    """Clientes con cuentas por cobrar (vencidas o por vencer dentro de `dias`)."""
    hoy = date.today()
    limite = hoy + timedelta(days=dias)
    resultado = []
    for c in Customer.query.filter(Customer.active.is_(True)).all():
        ventas = [s for s in c.sales
                  if s.liquidada and s.payment_type == "credito" and s.saldo_pendiente() > 0.009]
        relevantes = [s for s in ventas if (s.due_date is None or s.due_date <= limite)]
        if not relevantes:
            continue
        saldo = sum(s.saldo_pendiente() for s in relevantes)
        vencidas = [s for s in relevantes if s.due_date and s.due_date < hoy]
        resultado.append({
            "cliente": c,
            "ventas": sorted(relevantes, key=lambda x: (x.due_date or hoy)),
            "saldo": saldo,
            "num": len(relevantes),
            "vencidas": len(vencidas),
        })
    resultado.sort(key=lambda x: -x["saldo"])
    return resultado


def _mensaje_recordatorio(nombre, saldo, num, empresa):
    return (f"Hola {nombre}, le saludamos de {empresa}. "
            f"Le recordamos amablemente que mantiene un saldo pendiente de ${saldo:.2f} "
            f"por {num} comprobante(s). Agradecemos su pago. ¡Gracias!")


def _empresa_actual():
    from app.models.sri import SriConfig
    cfg = SriConfig.actual()
    if cfg and cfg.razon_social:
        return cfg.razon_social
    from app.models import CompanySetting
    company = CompanySetting.actual()
    return (company.system_name if company and company.system_name else "nuestro negocio")


@reports_bp.route("/recordatorios-pago")
@login_required
@role_required("administrador")
def recordatorios_pago():
    from urllib.parse import quote
    from app.notifications import _smtp_configurado

    try:
        dias = int(request.args.get("dias", "15"))
    except ValueError:
        dias = 15
    grupos = _cobros_por_cliente(dias)
    empresa = _empresa_actual()
    for g in grupos:
        c = g["cliente"]
        msg = _mensaje_recordatorio(c.full_name, g["saldo"], g["num"], empresa)
        tel = _normalizar_telefono(c.phone)
        g["whatsapp"] = f"https://wa.me/{tel}?text={quote(msg)}" if tel else None
        g["mensaje"] = msg
        g["tiene_email"] = bool(c.email)

    return render_template(
        "reports_recordatorios_pago.html",
        grupos=grupos, dias=dias, smtp_ok=_smtp_configurado(),
        total_cobrar=sum(g["saldo"] for g in grupos),
        generated_at=datetime.now().strftime("%d/%m/%Y %H:%M"),
    )


@reports_bp.route("/recordatorios-pago/enviar", methods=["POST"])
@login_required
@role_required("administrador")
def recordatorios_pago_enviar():
    from app.notifications import _enviar, _smtp_configurado
    if not _smtp_configurado():
        flash("El correo no está configurado (faltan variables SMTP_* en el .env). Usa los botones de WhatsApp.", "warning")
        return redirect(url_for("reports.recordatorios_pago"))
    try:
        dias = int(request.form.get("dias", "15"))
    except ValueError:
        dias = 15
    empresa = _empresa_actual()
    customer_id = request.form.get("customer_id", "").strip()
    grupos = _cobros_por_cliente(dias)
    if customer_id.isdigit():
        grupos = [g for g in grupos if g["cliente"].customer_id == int(customer_id)]
    enviados = 0
    for g in grupos:
        c = g["cliente"]
        if not c.email:
            continue
        msg = _mensaje_recordatorio(c.full_name, g["saldo"], g["num"], empresa)
        ok, _ = _enviar(c.email, f"Recordatorio de pago — {empresa}", msg)
        if ok:
            enviados += 1
    flash(f"Recordatorios enviados por correo: {enviados}.", "success" if enviados else "info")
    return redirect(url_for("reports.recordatorios_pago"))


# =====================================================================
# REPORTE POR MECANICO (facturacion acumulada)
# =====================================================================

@reports_bp.route("/mecanicos")
@login_required
@role_required("administrador")
def mecanicos_reporte():
    desde = request.args.get("desde", "").strip()
    hasta = request.args.get("hasta", "").strip()
    d = h = None
    try:
        d = datetime.strptime(desde, "%Y-%m-%d") if desde else None
    except ValueError:
        d = None
    try:
        h = datetime.strptime(hasta, "%Y-%m-%d").replace(hour=23, minute=59, second=59) if hasta else None
    except ValueError:
        h = None

    if not d and not h:
        hoy = date.today()
        d = datetime(hoy.year, hoy.month, 1)
        h = datetime(hoy.year, hoy.month, monthrange(hoy.year, hoy.month)[1], 23, 59, 59)
        desde = d.strftime("%Y-%m-%d")
        hasta = h.strftime("%Y-%m-%d")

    mecanicos = Employee.query.filter_by(active=True, role="mecanico").order_by(Employee.name).all()
    q_pagos = MechanicPayment.query
    if d:
        q_pagos = q_pagos.filter(MechanicPayment.fecha >= d.date())
    if h:
        q_pagos = q_pagos.filter(MechanicPayment.fecha <= h.date())
    pagos = q_pagos.order_by(MechanicPayment.fecha.desc(), MechanicPayment.payment_id.desc()).limit(100).all()
    pagos_por_mec = {}
    for pago in pagos:
        pagos_por_mec[pago.employee_id] = pagos_por_mec.get(pago.employee_id, 0.0) + float(pago.amount or 0)

    grupos = []
    total_general = 0.0
    total_aporte = 0.0
    total_pagado = 0.0
    for m in mecanicos:
        q = Sale.query.filter(Sale.mecanico_id == m.employee_id, Sale.liquidada.is_(True))
        if d:
            q = q.filter(Sale.sale_date >= d)
        if h:
            q = q.filter(Sale.sale_date <= h)
        ventas = q.all()
        total = round(sum(float(s.total_amount or 0) for s in ventas), 2)
        aporte = round(sum(float(s.mecanico_pago or 0) for s in ventas), 2)
        pagado = round(pagos_por_mec.get(m.employee_id, 0.0), 2)
        total_general += total
        total_aporte += aporte
        total_pagado += pagado
        grupos.append({
            "mecanico": m, "num": len(ventas), "total": total,
            "aporte": aporte, "pagado": pagado, "saldo": round(aporte - pagado, 2),
            "ventas": sorted(ventas, key=lambda s: s.sale_date, reverse=True),
        })
    grupos.sort(key=lambda g: -g["total"])

    return render_template("reports_mecanicos.html", grupos=grupos, desde=desde, hasta=hasta,
                           total_general=round(total_general, 2),
                           total_aporte=round(total_aporte, 2),
                           total_pagado=round(total_pagado, 2),
                           total_saldo=round(total_aporte - total_pagado, 2),
                           pagos=pagos, mecanicos=mecanicos,
                           generado=datetime.now().strftime("%d/%m/%Y %H:%M"),
                           generated_at=datetime.now().strftime("%d/%m/%Y %H:%M"))


@reports_bp.route("/mecanicos/pagar", methods=["POST"])
@login_required
@role_required("administrador")
def mecanico_pagar():
    """Registra un pago (adelanto o liquidacion) al mecanico."""
    mecanico = None
    emp_id = request.form.get("employee_id")
    if emp_id and str(emp_id).isdigit():
        mecanico = Employee.query.filter_by(employee_id=int(emp_id), role="mecanico").first()
    try:
        fecha = datetime.strptime(request.form.get("fecha", ""), "%Y-%m-%d").date()
    except (ValueError, TypeError):
        fecha = date.today()
    monto = parsear_monto(request.form.get("amount"))
    monto = como_float(monto) if monto is not None else 0.0
    if not mecanico or monto <= 0:
        flash("Selecciona un mecánico y un monto mayor a cero.", "danger")
        return redirect(url_for("reports.mecanicos_reporte"))
    db.session.add(MechanicPayment(
        employee_id=mecanico.employee_id,
        fecha=fecha,
        amount=monto,
        periodo=(request.form.get("periodo") or "").strip()[:30] or None,
        notas=(request.form.get("notas") or "").strip()[:255] or None,
        created_by=current_user.user_id,
    ))
    db.session.commit()
    flash(f"Pago registrado al mecánico {mecanico.name}: ${monto:.2f}.", "success")
    if request.form.get("volver") == "caja":
        return redirect(url_for("caja.caja_index"))
    return redirect(url_for("reports.mecanicos_reporte"))


@reports_bp.route("/mecanicos/pago/<int:payment_id>/eliminar", methods=["POST"])
@login_required
@role_required("administrador")
def mecanico_pago_eliminar(payment_id):
    pago = MechanicPayment.query.get_or_404(payment_id)
    db.session.delete(pago)
    db.session.commit()
    flash("Pago a mecánico eliminado.", "info")
    if request.form.get("volver") == "caja":
        return redirect(url_for("caja.caja_index"))
    return redirect(url_for("reports.mecanicos_reporte"))


# =====================================================================
# REPORTE DE VENTAS POR MARCA (día / mes / año, de fecha a fecha)
# =====================================================================

_MESES_CORTOS = ["Ene", "Feb", "Mar", "Abr", "May", "Jun",
                 "Jul", "Ago", "Sep", "Oct", "Nov", "Dic"]


def _fecha_marca(valor, defecto):
    try:
        return datetime.strptime((valor or "").strip(), "%Y-%m-%d").date()
    except (ValueError, TypeError):
        return defecto


def _clave_periodo_marca(fecha, agrupacion):
    if agrupacion == "dia":
        return fecha.strftime("%Y-%m-%d")
    if agrupacion == "anio":
        return fecha.strftime("%Y")
    return fecha.strftime("%Y-%m")


def _etiqueta_periodo_marca(clave, agrupacion):
    try:
        if agrupacion == "dia":
            y, m, d = clave.split("-")
            return f"{d}/{m}/{y}"
        if agrupacion == "anio":
            return clave
        y, m = clave.split("-")
        return f"{_MESES_CORTOS[int(m) - 1]} {y}"
    except (ValueError, IndexError):
        return clave


def _datos_ventas_por_marca(agrupacion="mes", marca_sel="", desde=None, hasta=None):
    hoy = date.today()
    if agrupacion not in ("dia", "mes", "anio"):
        agrupacion = "mes"
    if not isinstance(desde, date):
        desde = date(hoy.year, 1, 1)
    if not isinstance(hasta, date):
        hasta = hoy
    if hasta < desde:
        desde, hasta = hasta, desde
    inicio_dt = datetime.combine(desde, datetime.min.time())
    fin_dt = datetime.combine(hasta + timedelta(days=1), datetime.min.time())

    marcas_data = {}
    periodos = set()
    detalles = {}

    def _acumular(marca, fecha, cantidad, neto, total):
        marca = (marca or "Sin marca").strip() or "Sin marca"
        if marca_sel and marca.lower() != marca_sel.lower():
            return
        clave = _clave_periodo_marca(fecha, agrupacion)
        periodos.add(clave)
        mk = marca.lower()
        d = marcas_data.get(mk)
        if d is None:
            d = {"marca": marca, "unidades": 0.0, "neto": 0.0, "total": 0.0, "periodos": {}}
            marcas_data[mk] = d
        d["unidades"] += cantidad
        d["neto"] += neto
        d["total"] += total
        d["periodos"][clave] = d["periodos"].get(clave, 0.0) + total

    def _reg_detalle(key, fecha, comprobante, tipo_doc, cliente, marca, medio, vendedor,
                     unidades, total, producto="", codigo=""):
        d = detalles.get(key)
        if d is None:
            d = {
                "fecha": fecha, "comprobante": comprobante or "", "tipo_doc": tipo_doc or "",
                "cliente": cliente or "Consumidor Final", "marca": marca or "Sin marca",
                "medio": medio or "No registrado", "vendedor": vendedor or "",
                "unidades": 0.0, "total": 0.0, "productos": [],
            }
            detalles[key] = d
        d["unidades"] += float(unidades or 0)
        d["total"] += float(total or 0)
        label = (producto or "").strip()
        if codigo and label and str(codigo).lower() not in label.lower():
            label = f"{label} ({codigo})"
        if not label:
            label = str(codigo or "").strip()
        if label and label not in d["productos"]:
            d["productos"].append(label)

    # 1) Historial SISCOM (tablas separadas): se distribuye el total de cada
    #    factura/nota entre sus lineas/marcas de forma proporcional.
    HV, HD, HAM = HistorialVenta, HistorialVentaDetalle, HistorialArticuloMarca
    cabeceras = {}
    for (hid, fecha, documento, doc_label, numero, numero_doc, est, pto, sec,
         forma, forma_lbl, vend, cliente, total) in db.session.query(
            HV.id, HV.fecha, HV.documento, HV.documento_label, HV.numero,
            HV.numero_documento, HV.establecimiento, HV.punto_emision, HV.secuencial,
            HV.forma_pago, HV.forma_pago_label, HV.vendedor_nombre, HV.cliente_nombre, HV.total,
    ).filter(HV.estado == "activa", HV.fecha >= inicio_dt, HV.fecha < fin_dt).all():
        cabeceras[hid] = (fecha, documento, total, doc_label, numero, numero_doc,
                          est, pto, sec, forma, forma_lbl, vend, cliente)

    lineas_hist = (
        db.session.query(
            HD.venta_id, HD.cantidad, HD.total_linea, HD.iva_pct,
            Product.brand, HAM.marca, HD.nombre, HD.codigo, Product.name,
        )
        .join(HV, HV.id == HD.venta_id)
        .outerjoin(Product, Product.product_id == HD.product_id)
        .outerjoin(HAM, HAM.legacy_articulo_id == HD.legacy_articulo_id)
        .filter(HV.estado == "activa", HV.fecha >= inicio_dt, HV.fecha < fin_dt)
        .all()
    )
    por_venta = {}
    for vid, cantidad, total_linea, iva_pct, brand_prod, brand_hist, h_nombre, h_codigo, p_nombre in lineas_hist:
        if vid not in cabeceras:
            continue
        por_venta.setdefault(vid, []).append((cantidad, total_linea, iva_pct, brand_prod, brand_hist, h_nombre, h_codigo, p_nombre))
    for vid, filas in por_venta.items():
        fecha, documento, total_cab, doc_label, numero, numero_doc, est, pto, sec, forma, forma_lbl, vend, cliente = cabeceras[vid]
        tipo_doc = (doc_label or "").strip()
        if not tipo_doc:
            tipo_doc = {"factura": "Factura", "nota_venta": "Nota de Venta"}.get(documento, (documento or "Comprobante").capitalize())
        if numero_doc:
            comprobante = str(numero_doc)
        elif est and pto and sec:
            comprobante = f"{est}-{pto}-{sec}"
        elif numero is not None:
            comprobante = f"{tipo_doc} #{numero}"
        else:
            comprobante = f"Hist?rico #{vid}"
        medio = (forma_lbl or forma or "").strip() or "No registrado"
        cliente_txt = (cliente or "").strip() or "Consumidor Final"
        vendedor_txt = (vend or "").strip()
        suma_lineas = sum(float(t or 0) for _c, t, _iv, _bp, _bh, _hn, _hc, _pn in filas)
        factor = (float(total_cab or 0) / suma_lineas) if suma_lineas > 0 and float(total_cab or 0) > 0 else 1.0
        for cantidad, total_linea, iva_pct, brand_prod, brand_hist, h_nombre, h_codigo, p_nombre in filas:
            marca = brand_prod or brand_hist or "Sin marca"
            cant = float(cantidad or 0)
            total = float(total_linea or 0) * factor
            if documento == "factura":
                neto = total / (1 + float(iva_pct or 0) / 100.0) if float(iva_pct or 0) > 0 else total
            else:
                neto = total
            _acumular(marca, fecha, cant, neto, total)
            if not marca_sel or marca.lower() == marca_sel.lower():
                _reg_detalle(
                    ("h", vid, marca.lower()), fecha, comprobante, tipo_doc,
                    cliente_txt, marca, medio, vendedor_txt, cant, total,
                    producto=(p_nombre or h_nombre or ""), codigo=(h_codigo or ""),
                )

    # 2) Ventas nuevas de NovaSysT (operativas)
    filas_nuevas = (
        db.session.query(
            Sale.sale_id, Sale.sale_date, SaleDetail.quantity, SaleDetail.unit_price,
            Sale.document_type, Sale.iva_porcentaje, Product.brand,
            Product.name, Product.sku, Product.barcode,
            Customer.full_name, Sale.payment_type, Sale.sri_secuencial,
            SriConfig.establecimiento, SriConfig.punto_emision,
            Seller.name, User.full_name,
        )
        .select_from(Sale)
        .join(SaleDetail, SaleDetail.sale_id == Sale.sale_id)
        .join(Product, Product.product_id == SaleDetail.product_id)
        .join(Customer, Customer.customer_id == Sale.customer_id)
        .outerjoin(SriConfig, SriConfig.id == Sale.sri_emisor_id)
        .outerjoin(Seller, Seller.seller_id == Sale.vendedor_id)
        .outerjoin(User, User.user_id == Sale.user_id)
        .filter(
            Sale.liquidada.is_(True),
            Sale.document_type != "proforma",
            Sale.sale_date >= inicio_dt,
            Sale.sale_date < fin_dt,
        )
        .all()
    )
    pagos_por_venta = {}
    try:
        pagos = (
            Payment.query
            .join(Sale, Sale.sale_id == Payment.sale_id)
            .filter(
                Sale.liquidada.is_(True),
                Sale.document_type != "proforma",
                Sale.sale_date >= inicio_dt,
                Sale.sale_date < fin_dt,
            )
            .order_by(Payment.payment_id)
            .all()
        )
        for pg in pagos:
            pagos_por_venta.setdefault(pg.sale_id, []).append(pg.metodo_label())
    except Exception:
        pagos_por_venta = {}

    for (sid, sale_date, cantidad, precio, documento, iva_pct, brand_prod,
         pname, psku, pbarcode, cliente, payment_type, sri_sec,
         est, pto, vend_name, user_name) in filas_nuevas:
        marca = brand_prod or "Sin marca"
        cant = float(cantidad or 0)
        bruto = float(precio or 0) * cant
        if documento == "factura" and float(iva_pct or 0) > 0:
            neto = bruto / (1 + float(iva_pct or 0) / 100.0)
            total = bruto
        else:
            neto = bruto
            total = bruto
        _acumular(marca, sale_date, cant, neto, total)
        if marca_sel and marca.lower() != marca_sel.lower():
            continue
        tipo_doc = {
            "factura": "Factura", "nota_venta_autorizada": "Nota de Venta",
            "nota_pedido": "Nota de Pedido", "proforma": "Proforma",
        }.get(documento, (documento or "Comprobante").capitalize())
        if documento == "factura":
            if est and pto and sri_sec:
                comprobante = f"{est}-{pto}-{int(sri_sec):09d}"
            else:
                comprobante = f"Factura #{sid}"
        else:
            comprobante = f"{tipo_doc} #{sid}"
        labels = list(dict.fromkeys(pagos_por_venta.get(sid) or []))
        if labels:
            medio = " + ".join(labels)
        elif payment_type == "credito":
            medio = "Crédito (pendiente)"
        else:
            medio = "Efectivo"
        vendedor = (vend_name or user_name or "").strip()
        _reg_detalle(
            ("n", sid, marca.lower()), sale_date, comprobante, tipo_doc,
            cliente or "Consumidor Final", marca, medio, vendedor, cant, total,
            producto=pname or "", codigo=psku or pbarcode or "",
        )

    totales_marcas = sorted(marcas_data.values(), key=lambda x: (-x["total"], x["marca"]))
    gran_total = sum(m["total"] for m in totales_marcas)
    gran_unidades = sum(m["unidades"] for m in totales_marcas)
    resumen_marcas = []
    for m in totales_marcas:
        resumen_marcas.append({
            "marca": m["marca"],
            "unidades": round(m["unidades"], 2),
            "neto": round(m["neto"], 2),
            "total": round(m["total"], 2),
            "participacion": round((m["total"] / gran_total * 100.0) if gran_total else 0.0, 2),
        })
    top_marcas = totales_marcas[:12]

    claves_periodos = sorted(periodos)
    etiquetas_periodos = [_etiqueta_periodo_marca(k, agrupacion) for k in claves_periodos]
    matriz_filas = []
    for m in top_marcas:
        matriz_filas.append({
            "marca": m["marca"],
            "valores": [round(m["periodos"].get(k, 0.0), 2) for k in claves_periodos],
            "total": round(m["total"], 2),
        })
    totales_periodo = [round(sum(m["periodos"].get(k, 0.0) for m in marcas_data.values()), 2)
                       for k in claves_periodos]

    marcas_opciones = set()
    try:
        for (b,) in db.session.query(Product.brand).filter(Product.brand.isnot(None)).distinct().all():
            if b and b.strip():
                marcas_opciones.add(b.strip())
        for (b,) in db.session.query(HAM.marca).filter(HAM.marca.isnot(None)).distinct().all():
            if b and b.strip():
                marcas_opciones.add(b.strip())
    except Exception:
        pass
    marcas_opciones = sorted(marcas_opciones, key=lambda x: x.lower())

    detalle = []
    for d in detalles.values():
        productos_txt = ", ".join(d["productos"][:4]) + (" ..." if len(d["productos"]) > 4 else "")
        fecha_dt = d["fecha"]
        detalle.append({
            "fecha": fecha_dt.strftime("%d/%m/%Y %H:%M") if fecha_dt else "",
            "fecha_orden": fecha_dt or datetime.min,
            "comprobante": d["comprobante"],
            "tipo_doc": d["tipo_doc"],
            "cliente": d["cliente"],
            "marca": d["marca"],
            "productos": productos_txt,
            "unidades": round(d["unidades"], 2),
            "total": round(d["total"], 2),
            "medio": d["medio"],
            "vendedor": d["vendedor"],
        })
    detalle.sort(key=lambda x: x["fecha_orden"], reverse=True)

    return {
        "agrupacion": agrupacion,
        "agrupacion_label": {"dia": "Día", "mes": "Mes", "anio": "Año"}.get(agrupacion, "Mes"),
        "marca_sel": marca_sel,
        "desde": desde.isoformat(),
        "hasta": hasta.isoformat(),
        "desde_obj": desde,
        "hasta_obj": hasta,
        "resumen_marcas": resumen_marcas,
        "matriz_filas": matriz_filas,
        "etiquetas_periodos": etiquetas_periodos,
        "totales_periodo": totales_periodo,
        "gran_total": round(gran_total, 2),
        "gran_unidades": round(gran_unidades, 2),
        "total_marcas": len(resumen_marcas),
        "marcas_opciones": marcas_opciones,
        "detalle": detalle,
        "total_detalle": len(detalle),
    }


def _args_ventas_por_marca():
    hoy = date.today()
    agrupacion = (request.args.get("agrupacion") or "mes").strip().lower()
    if agrupacion not in ("dia", "mes", "anio"):
        agrupacion = "mes"
    marca_sel = (request.args.get("marca") or "").strip()
    desde = _fecha_marca(request.args.get("desde"), date(hoy.year, 1, 1))
    hasta = _fecha_marca(request.args.get("hasta"), hoy)
    return agrupacion, marca_sel, desde, hasta


@reports_bp.route("/ventas-por-marca")
@login_required
@role_required("administrador")
def ventas_por_marca():
    """Ventas por marca (historial SISCOM + ventas nuevas), por día, mes o año."""
    agrupacion, marca_sel, desde, hasta = _args_ventas_por_marca()
    contexto = _datos_ventas_por_marca(agrupacion, marca_sel, desde, hasta)
    detalle = contexto["detalle"]
    q = (request.args.get("q") or "").strip()
    if q:
        ql = q.lower()
        detalle = [
            d for d in detalle
            if ql in (d["comprobante"] + " " + d["cliente"] + " " + d["productos"] + " " +
                      d["marca"] + " " + d["medio"] + " " + d["vendedor"]).lower()
        ]
    total_detalle = len(detalle)
    try:
        page = max(1, int(request.args.get("page") or 1))
    except (TypeError, ValueError):
        page = 1
    per_page = 50
    pages = max(1, (total_detalle + per_page - 1) // per_page)
    if page > pages:
        page = pages
    detalle_pagina = detalle[(page - 1) * per_page: page * per_page]
    contexto.update({
        "detalle": detalle,
        "detalle_pagina": detalle_pagina,
        "detalle_total": total_detalle,
        "q": q,
        "page": page,
        "pages": pages,
        "per_page": per_page,
        "generado": datetime.now().strftime("%d/%m/%Y %H:%M"),
    })
    return render_template("reports_ventas_por_marca.html", **contexto)


@reports_bp.route("/ventas-por-marca/excel")
@login_required
@role_required("administrador")
def ventas_por_marca_excel():
    agrupacion, marca_sel, desde, hasta = _args_ventas_por_marca()
    d = _datos_ventas_por_marca(agrupacion, marca_sel, desde, hasta)
    wb = Workbook()
    fill = PatternFill(start_color="145369", end_color="145369", fill_type="solid")
    font = Font(bold=True, color="FFFFFF")

    ws = wb.active
    ws.title = "Resumen"
    ws["A1"] = "Reporte de Ventas por Marca"
    ws["A1"].font = Font(size=14, bold=True, color="145369")
    ws["A2"] = (f"Del {d['desde']} al {d['hasta']} | Agrupado por {d['agrupacion_label']}"
                + (f" | Marca: {marca_sel}" if marca_sel else "")
                + f" | Generado: {datetime.now().strftime('%d/%m/%Y %H:%M')}")
    ws["A2"].font = Font(size=9, italic=True, color="6b7c85")
    ws.append([])
    ws.append(["Marca", "Unidades", "Venta neta", "Venta total", "% participación"])
    for c in ws[4]:
        c.font = font
        c.fill = fill
        c.alignment = Alignment(horizontal="center")
    for m in d["resumen_marcas"]:
        ws.append([m["marca"], m["unidades"], m["neto"], m["total"], m["participacion"]])
    ws.append(["TOTAL", d["gran_unidades"], round(sum(m["neto"] for m in d["resumen_marcas"]), 2),
               d["gran_total"], 100.00])
    for c in ws[ws.max_row]:
        c.font = Font(bold=True)
    for col, ancho in zip("ABCDE", [32, 12, 14, 14, 16]):
        ws.column_dimensions[col].width = ancho

    ws2 = wb.create_sheet("Evolucion")
    ws2.append(["Marca"] + list(d["etiquetas_periodos"]) + ["Total"])
    for c in ws2[1]:
        c.font = font
        c.fill = fill
        c.alignment = Alignment(horizontal="center")
    for f in d["matriz_filas"]:
        ws2.append([f["marca"]] + list(f["valores"]) + [f["total"]])
    ws2.append(["Total"] + list(d["totales_periodo"]) + [d["gran_total"]])
    for c in ws2[ws2.max_row]:
        c.font = Font(bold=True)
    ws2.column_dimensions["A"].width = 28

    ws3 = wb.create_sheet("Detalle")
    headers = ["Fecha", "Comprobante", "Tipo documento", "Cliente", "Marca", "Producto(s)",
               "Unidades", "Total", "Medio de venta", "Vendedor"]
    for col, titulo in enumerate(headers, start=1):
        c = ws3.cell(row=1, column=col, value=titulo)
        c.font = font
        c.fill = fill
        c.alignment = Alignment(horizontal="center")
    for i, r in enumerate(d["detalle"], start=2):
        valores = [r["fecha"], r["comprobante"], r["tipo_doc"], r["cliente"], r["marca"],
                   r["productos"], r["unidades"], r["total"], r["medio"], r["vendedor"]]
        for col, valor in enumerate(valores, start=1):
            ws3.cell(row=i, column=col, value=valor)
    for i, ancho in enumerate([18, 20, 16, 30, 20, 38, 10, 12, 30, 22], start=1):
        ws3.column_dimensions[get_column_letter(i)].width = ancho

    buffer = io.BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    return send_file(
        buffer, as_attachment=True,
        download_name=f"ventas_por_marca_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx",
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


@reports_bp.route("/ventas-por-marca/pdf")
@login_required
@role_required("administrador")
def ventas_por_marca_pdf():
    agrupacion, marca_sel, desde, hasta = _args_ventas_por_marca()
    d = _datos_ventas_por_marca(agrupacion, marca_sel, desde, hasta)
    lineas = [
        f"Del {d['desde']} al {d['hasta']} | Agrupado por: {d['agrupacion_label']}"
        + (f" | Marca: {marca_sel}" if marca_sel else "")
        + f" | Generado: {datetime.now().strftime('%d/%m/%Y %H:%M')}",
        f"Venta total: ${d['gran_total']:.2f} | Unidades: {d['gran_unidades']:.0f} | Marcas con ventas: {d['total_marcas']}",
        "Incluye historial SISCOM y ventas nuevas de NovaSysT. La venta total suma IVA en facturas; la venta neta no incluye IVA.",
    ]
    filas_marcas = [
        [m["marca"], f"{m['unidades']:.0f}", f"${m['neto']:.2f}", f"${m['total']:.2f}", f"{m['participacion']:.2f}%"]
        for m in d["resumen_marcas"]
    ]
    filas_matriz = [
        [f["marca"]] + [f"${v:.2f}" if v else "-" for v in f["valores"]] + [f"${f['total']:.2f}"]
        for f in d["matriz_filas"]
    ]
    filas_detalle = [
        [r["fecha"], r["comprobante"], r["tipo_doc"], r["cliente"], r["marca"], r["productos"],
         f"{r['unidades']:.0f}", f"${r['total']:.2f}", r["medio"], r["vendedor"]]
        for r in d["detalle"]
    ]
    n_per = len(d["etiquetas_periodos"])
    tablas = [
        {
            "titulo": "Resumen por marca",
            "headers": ["Marca", "Unidades", "Venta neta", "Venta total", "% participación"],
            "widths": [28, 12, 14, 14, 14],
            "align": ["l", "r", "r", "r", "r"],
            "filas": filas_marcas,
        },
        {
            "titulo": "Evolución por periodo (venta total $)",
            "headers": ["Marca"] + list(d["etiquetas_periodos"]) + ["Total"],
            "widths": [24] + [max(2.5, 10 / max(n_per, 1))] * n_per + [10],
            "align": ["l"] + ["r"] * (n_per + 1),
            "filas": filas_matriz,
            "size": 6.5 if n_per > 12 else 7.2,
        },
        {
            "titulo": "Detalle de ventas por marca (comprobante y medio de venta)",
            "headers": ["Fecha", "Comprobante", "Documento", "Cliente", "Marca", "Producto(s)",
                        "Und.", "Total", "Medio de venta", "Vendedor"],
            "widths": [10, 15, 10, 20, 14, 26, 6, 9, 20, 16],
            "align": ["l", "l", "l", "l", "l", "l", "r", "r", "l", "l"],
            "filas": filas_detalle,
            "size": 6.6,
        },
    ]
    pdf = _pdf_reporte("Ventas por Marca", "Historial SISCOM + ventas nuevas de NovaSysT", lineas, tablas, landscape=True)
    nombre = f"ventas_por_marca_{datetime.now().strftime('%Y%m%d_%H%M')}.pdf"
    return send_file(io.BytesIO(pdf), as_attachment=True, download_name=nombre, mimetype="application/pdf")


# =====================================================================
# PRODUCTOS MAS VENDIDOS (analisis por mes o anio)
# Historial SISCOM + ventas nuevas de NovaSysT
# =====================================================================

def _fmt_unidades(valor):
    valor = round(float(valor or 0), 2)
    if abs(valor - round(valor)) < 0.005:
        return f"{int(round(valor)):,}".replace(",", ".")
    return f"{valor:,.2f}".replace(",", ".")


def _totales_ventas_periodo(desde, hasta):
    ini_dt = datetime.combine(desde, datetime.min.time())
    fin_dt = datetime.combine(hasta + timedelta(days=1), datetime.min.time())
    hist = (
        db.session.query(
            db.func.coalesce(db.func.sum(HistorialVentaDetalle.cantidad), 0),
            db.func.coalesce(db.func.sum(HistorialVentaDetalle.total_linea), 0),
        )
        .join(HistorialVenta, HistorialVenta.id == HistorialVentaDetalle.venta_id)
        .filter(
            HistorialVenta.estado == "activa",
            HistorialVenta.fecha >= ini_dt,
            HistorialVenta.fecha < fin_dt,
        )
        .first()
    )
    nuevas = (
        db.session.query(
            db.func.coalesce(db.func.sum(SaleDetail.quantity), 0),
            db.func.coalesce(db.func.sum(SaleDetail.quantity * SaleDetail.unit_price), 0),
        )
        .join(Sale, Sale.sale_id == SaleDetail.sale_id)
        .filter(
            Sale.liquidada.is_(True),
            Sale.document_type != "proforma",
            Sale.sale_date >= ini_dt,
            Sale.sale_date < fin_dt,
        )
        .first()
    )
    unidades = float(hist[0] or 0) + float(nuevas[0] or 0)
    total = float(hist[1] or 0) + float(nuevas[1] or 0)
    return round(unidades, 2), round(total, 2)


def _datos_productos_mas_vendidos(modo="anio", anio=None, mes=None, todos=False):
    hoy = date.today()
    try:
        anio = int(anio)
    except (TypeError, ValueError):
        anio = hoy.year
    try:
        mes = int(mes)
    except (TypeError, ValueError):
        mes = hoy.month
    if anio < 2000 or anio > 2100:
        anio = hoy.year
    if mes < 1 or mes > 12:
        mes = hoy.month
    modo = (modo or "anio").strip().lower()
    if modo not in ("anio", "mes"):
        modo = "anio"

    if modo == "anio":
        desde = date(anio, 1, 1)
        hasta = date(anio, 12, 31)
        claves = [f"{m:02d}" for m in range(1, 13)]
        etiquetas = list(_MESES_CORTOS)
        periodo_label = f"Año {anio}"
        prev_desde = date(anio - 1, 1, 1)
        prev_hasta = date(anio - 1, 12, 31)
        prev_label = f"Año {anio - 1}"
        nombre_mejor = "mes"

        def clave_de(fecha):
            return f"{fecha.month:02d}"
    else:
        ultimo = monthrange(anio, mes)[1]
        desde = date(anio, mes, 1)
        hasta = date(anio, mes, ultimo)
        claves = [f"{d:02d}" for d in range(1, ultimo + 1)]
        etiquetas = [str(d) for d in range(1, ultimo + 1)]
        periodo_label = f"{_MESES_CORTOS[mes - 1]} {anio}"
        if mes == 1:
            prev_anio, prev_mes = anio - 1, 12
        else:
            prev_anio, prev_mes = anio, mes - 1
        prev_desde = date(prev_anio, prev_mes, 1)
        prev_hasta = date(prev_anio, prev_mes, monthrange(prev_anio, prev_mes)[1])
        prev_label = f"{_MESES_CORTOS[prev_mes - 1]} {prev_anio}"
        nombre_mejor = "día"

        def clave_de(fecha):
            return f"{fecha.day:02d}"

    inicio_dt = datetime.combine(desde, datetime.min.time())
    fin_dt = datetime.combine(hasta + timedelta(days=1), datetime.min.time())

    productos = {}
    periodos_unidades = {k: 0.0 for k in claves}
    periodos_ingresos = {k: 0.0 for k in claves}
    transacciones = set()
    categorias_unidades = {}
    marcas_unidades = {}

    def agregar(clave, product_id, nombre, codigo, categoria, marca, fecha,
                venta_ref, cantidad, total, neto, activo=True):
        if isinstance(fecha, datetime):
            fecha = fecha.date()
        cantidad = float(cantidad or 0)
        if cantidad <= 0:
            return
        total = float(total or 0)
        neto = float(neto or 0)
        prod = productos.get(clave)
        if prod is None:
            prod = {
                "clave": clave,
                "product_id": product_id,
                "nombre": (nombre or "Sin nombre").strip() or "Sin nombre",
                "codigo": (codigo or "").strip(),
                "categoria": (categoria or "Sin categoría").strip() or "Sin categoría",
                "marca": (marca or "Sin marca").strip() or "Sin marca",
                "activo": bool(activo),
                "unidades": 0.0,
                "total": 0.0,
                "neto": 0.0,
                "transacciones": set(),
                "periodos": {},
                "primera": fecha,
                "ultima": fecha,
            }
            productos[clave] = prod
        prod["unidades"] += cantidad
        prod["total"] += total
        prod["neto"] += neto
        prod["transacciones"].add(venta_ref)
        if fecha < prod["primera"]:
            prod["primera"] = fecha
        if fecha > prod["ultima"]:
            prod["ultima"] = fecha
        k = clave_de(fecha)
        prod["periodos"][k] = prod["periodos"].get(k, 0.0) + cantidad
        if k not in periodos_unidades:
            periodos_unidades[k] = 0.0
            periodos_ingresos[k] = 0.0
        periodos_unidades[k] += cantidad
        periodos_ingresos[k] += total
        transacciones.add(venta_ref)
        categorias_unidades[prod["categoria"]] = categorias_unidades.get(prod["categoria"], 0.0) + cantidad
        marcas_unidades[prod["marca"]] = marcas_unidades.get(prod["marca"], 0.0) + cantidad

    # 1) Historial SISCOM (solo ventas activas)
    cabeceras = {
        hid: (fecha, documento)
        for hid, fecha, documento in db.session.query(
            HistorialVenta.id, HistorialVenta.fecha, HistorialVenta.documento
        ).filter(
            HistorialVenta.estado == "activa",
            HistorialVenta.fecha >= inicio_dt,
            HistorialVenta.fecha < fin_dt,
        ).all()
    }
    filas_hist = (
        db.session.query(
            HistorialVentaDetalle.venta_id,
            HistorialVentaDetalle.product_id,
            HistorialVentaDetalle.legacy_articulo_id,
            HistorialVentaDetalle.codigo,
            HistorialVentaDetalle.nombre,
            HistorialVentaDetalle.cantidad,
            HistorialVentaDetalle.total_linea,
            HistorialVentaDetalle.iva_pct,
            Product.name,
            Product.sku,
            Product.barcode,
            Product.brand,
            Category.name,
            HistorialArticuloMarca.marca,
        )
        .join(HistorialVenta, HistorialVenta.id == HistorialVentaDetalle.venta_id)
        .outerjoin(Product, Product.product_id == HistorialVentaDetalle.product_id)
        .outerjoin(Category, Category.category_id == Product.category_id)
        .outerjoin(HistorialArticuloMarca,
                   HistorialArticuloMarca.legacy_articulo_id == HistorialVentaDetalle.legacy_articulo_id)
        .filter(
            HistorialVenta.estado == "activa",
            HistorialVenta.fecha >= inicio_dt,
            HistorialVenta.fecha < fin_dt,
        )
        .all()
    )
    for (vid, pid, legacy_id, codigo_h, nombre_h, cantidad, total_linea, iva_pct,
         pname, psku, pbarcode, pbrand, catname, hmarca) in filas_hist:
        if vid not in cabeceras:
            continue
        fecha, documento = cabeceras[vid]
        total = float(total_linea or 0)
        iva = float(iva_pct or 0)
        if documento == "factura" and iva > 0:
            neto = total / (1 + iva / 100.0)
        else:
            neto = total
        if pid:
            clave = f"p{pid}"
            nombre = pname or nombre_h or "Sin nombre"
            codigo = psku or pbarcode or codigo_h or ""
            categoria = catname or "Sin categoría"
            marca = pbrand or hmarca or "Sin marca"
        else:
            base = legacy_id if legacy_id is not None else (codigo_h or nombre_h or "sin-id")
            clave = f"h{base}"
            nombre = nombre_h or "Sin nombre"
            codigo = codigo_h or ""
            categoria = "Sin categoría"
            marca = hmarca or "Sin marca"
        agregar(clave, pid, nombre, codigo, categoria, marca, fecha,
                f"h{vid}", cantidad, total, neto, activo=True)

    # 2) Ventas nuevas de NovaSysT (operativas, sin proformas)
    filas_nuevas = (
        db.session.query(
            Sale.sale_id,
            Sale.sale_date,
            SaleDetail.quantity,
            SaleDetail.unit_price,
            Sale.document_type,
            Sale.iva_porcentaje,
            Product.product_id,
            Product.name,
            Product.sku,
            Product.barcode,
            Product.brand,
            Product.active,
            Category.name,
        )
        .join(SaleDetail, SaleDetail.sale_id == Sale.sale_id)
        .join(Product, Product.product_id == SaleDetail.product_id)
        .outerjoin(Category, Category.category_id == Product.category_id)
        .filter(
            Sale.liquidada.is_(True),
            Sale.document_type != "proforma",
            Sale.sale_date >= inicio_dt,
            Sale.sale_date < fin_dt,
        )
        .all()
    )
    for (sid, sale_date, cantidad, precio, documento, iva_pct,
         pid, pname, psku, pbarcode, pbrand, activo, catname) in filas_nuevas:
        cantidad = float(cantidad or 0)
        total = round(float(precio or 0) * cantidad, 2)
        iva = float(iva_pct or 0)
        if documento == "factura" and iva > 0:
            neto = total / (1 + iva / 100.0)
        else:
            neto = total
        codigo = psku or pbarcode or ""
        agregar(f"p{pid}", pid, pname, codigo, catname or "Sin categoría",
                pbrand or "Sin marca", sale_date.date(),
                f"n{sid}", cantidad, total, neto, activo=bool(activo))

    total_unidades = round(sum(p["unidades"] for p in productos.values()), 2)
    total_ingresos = round(sum(p["total"] for p in productos.values()), 2)
    total_neto = round(sum(p["neto"] for p in productos.values()), 2)

    ranking = []
    for idx, pdata in enumerate(sorted(
        productos.values(),
        key=lambda x: (-x["unidades"], -x["total"], x["nombre"].lower()),
    ), start=1):
        uds = round(pdata["unidades"], 2)
        ranking.append({
            "pos": idx,
            "product_id": pdata["product_id"],
            "nombre": pdata["nombre"],
            "codigo": pdata["codigo"],
            "categoria": pdata["categoria"],
            "marca": pdata["marca"],
            "activo": pdata["activo"],
            "unidades": uds,
            "unidades_txt": _fmt_unidades(uds),
            "transacciones": len(pdata["transacciones"]),
            "total": round(pdata["total"], 2),
            "neto": round(pdata["neto"], 2),
            "participacion_unidades": round((uds / total_unidades * 100.0) if total_unidades else 0.0, 2),
            "participacion_ingresos": round((pdata["total"] / total_ingresos * 100.0) if total_ingresos else 0.0, 2),
            "ultima_venta": pdata["ultima"].strftime("%d/%m/%Y"),
            "periodos": pdata["periodos"],
        })

    top = ranking[0] if ranking else None
    top3 = ranking[:3]

    mejor_label = None
    mejor_unidades = 0.0
    mejor_ingresos = 0.0
    if total_unidades > 0:
        idx_mejor = max(
            range(len(claves)),
            key=lambda i: (periodos_unidades.get(claves[i], 0.0), periodos_ingresos.get(claves[i], 0.0)),
        )
        mejor_clave = claves[idx_mejor]
        mejor_unidades = round(periodos_unidades.get(mejor_clave, 0.0), 2)
        mejor_ingresos = round(periodos_ingresos.get(mejor_clave, 0.0), 2)
        if modo == "mes":
            mejor_label = f"Día {etiquetas[idx_mejor]}"
        else:
            mejor_label = etiquetas[idx_mejor]

    limite_matriz = len(ranking) if todos else min(20, len(ranking))
    matriz_filas = []
    for r in ranking[:limite_matriz]:
        vals = [round(r["periodos"].get(k, 0.0), 2) for k in claves]
        matriz_filas.append({
            "pos": r["pos"],
            "nombre": r["nombre"],
            "codigo": r["codigo"],
            "valores": vals,
            "valores_txt": [_fmt_unidades(v) if v else "·" for v in vals],
            "total": r["unidades"],
            "total_txt": r["unidades_txt"],
        })
    totales_periodo = [round(periodos_unidades.get(k, 0.0), 2) for k in claves]
    totales_periodo_txt = [_fmt_unidades(v) if v else "·" for v in totales_periodo]

    prev_unidades, prev_ingresos = _totales_ventas_periodo(prev_desde, prev_hasta)

    def _crecimiento(actual, anterior):
        if anterior <= 0:
            return None
        return round((actual - anterior) / anterior * 100.0, 1)

    crec_unidades = _crecimiento(total_unidades, prev_unidades)
    crec_ingresos = _crecimiento(total_ingresos, prev_ingresos)

    ids_activos = {
        pid for (pid,) in db.session.query(Product.product_id).filter(Product.active.is_(True)).all()
    }
    ids_vendidos = {pdata["product_id"] for pdata in productos.values() if pdata["product_id"]}
    sin_ventas = len(ids_activos - ids_vendidos)

    categoria_lider = "-"
    if categorias_unidades:
        categoria_lider = max(categorias_unidades.items(), key=lambda kv: (kv[1], kv[0]))[0]
    marca_lider = "-"
    if marcas_unidades:
        marca_lider = max(marcas_unidades.items(), key=lambda kv: (kv[1], kv[0]))[0]

    analisis = []
    if top:
        cod = f" (código {top['codigo']})" if top["codigo"] else ""
        analisis.append(
            f"Producto estrella de {periodo_label}: {top['nombre']}{cod} con "
            f"{top['unidades_txt']} unidades vendidas, {top['transacciones']} venta(s), "
            f"ingresos por ${top['total']:.2f} y {top['participacion_unidades']:.1f}% del total de unidades."
        )
        if len(ranking) >= 3:
            top3_uds = sum(r["unidades"] for r in ranking[:3])
            top3_pct = (top3_uds / total_unidades * 100.0) if total_unidades else 0.0
            acumulado = 0.0
            pareto = 0
            for r in ranking:
                acumulado += r["unidades"]
                pareto += 1
                if total_unidades and acumulado / total_unidades >= 0.80:
                    break
            analisis.append(
                f"Concentración: los 3 productos más vendidos reúnen el {top3_pct:.1f}% de las unidades; "
                f"{pareto} producto(s) explican el 80% de las unidades vendidas (regla de Pareto)."
            )
        if mejor_label:
            analisis.append(
                f"Mejor {nombre_mejor} del periodo: {mejor_label}, con {_fmt_unidades(mejor_unidades)} "
                f"unidades e ingresos por ${mejor_ingresos:.2f}."
            )
        if prev_unidades > 0 or prev_ingresos > 0:
            partes = []
            if crec_unidades is not None:
                partes.append(f"{crec_unidades:+.1f}% en unidades")
            if crec_ingresos is not None:
                partes.append(f"{crec_ingresos:+.1f}% en ingresos")
            analisis.append(f"Evolución frente a {prev_label}: " + ", ".join(partes) + ".")
        else:
            analisis.append(f"No hay ventas registradas en {prev_label} para comparar la evolución.")
        if transacciones:
            analisis.append(
                f"Ticket promedio: {total_unidades / len(transacciones):.2f} unidades por venta en "
                f"{len(transacciones)} venta(s) del periodo; se vendieron {len(ranking)} producto(s) distinto(s)."
            )
        analisis.append(
            f"Diversidad: {sin_ventas} producto(s) activo(s) no tuvieron ventas en el periodo. "
            f"Categoría líder: {categoria_lider} ({_fmt_unidades(categorias_unidades.get(categoria_lider, 0))} unidades); "
            f"marca líder: {marca_lider} ({_fmt_unidades(marcas_unidades.get(marca_lider, 0))} unidades)."
        )
        nombres_top = ", ".join(r["nombre"] for r in top3)
        analisis.append(
            f"Recomendación: prioriza stock, exhibición y disponibilidad de {nombres_top}; "
            "revisa los productos activos sin ventas para promociones o ajuste de precio y usa este ranking "
            "para armar pedidos sugeridos."
        )
    else:
        analisis.append(f"No hay ventas registradas en {periodo_label}.")
        if prev_unidades > 0 or prev_ingresos > 0:
            analisis.append(
                f"En {prev_label} se vendieron {_fmt_unidades(prev_unidades)} unidades por ${prev_ingresos:.2f}; "
                "revisa la caída de ventas del periodo actual."
            )
        analisis.append(f"Actualmente hay {sin_ventas} producto(s) activo(s) sin ventas en el periodo.")

    h_min, h_max = db.session.query(
        db.func.min(HistorialVenta.anio), db.func.max(HistorialVenta.anio)
    ).first()
    s_min, s_max = db.session.query(
        db.func.min(Sale.sale_date), db.func.max(Sale.sale_date)
    ).first()
    anios_set = {hoy.year, anio}
    if h_min:
        anios_set.add(int(h_min))
    if h_max:
        anios_set.add(int(h_max))
    if s_min:
        anios_set.add(s_min.year)
    if s_max:
        anios_set.add(s_max.year)
    anios = list(range(min(anios_set), max(anios_set) + 1))
    meses = [(m, _MESES_CORTOS[m - 1]) for m in range(1, 13)]

    return {
        "modo": modo,
        "anio": anio,
        "mes": mes,
        "periodo_label": periodo_label,
        "desde": desde.isoformat(),
        "hasta": hasta.isoformat(),
        "prev_label": prev_label,
        "prev_unidades": prev_unidades,
        "prev_ingresos": prev_ingresos,
        "crecimiento_unidades": crec_unidades,
        "crecimiento_ingresos": crec_ingresos,
        "claves_periodo": claves,
        "etiquetas_periodos": etiquetas,
        "matriz_filas": matriz_filas,
        "matriz_limite": limite_matriz,
        "matriz_total": len(ranking),
        "ver_todos": bool(todos),
        "totales_periodo": totales_periodo,
        "totales_periodo_txt": totales_periodo_txt,
        "ranking": ranking,
        "top": top,
        "top3": top3,
        "total_unidades": total_unidades,
        "total_unidades_txt": _fmt_unidades(total_unidades),
        "total_ingresos": total_ingresos,
        "total_neto": total_neto,
        "num_transacciones": len(transacciones),
        "num_productos": len(ranking),
        "sin_ventas": sin_ventas,
        "categoria_lider": categoria_lider,
        "marca_lider": marca_lider,
        "mejor_label": mejor_label,
        "mejor_unidades": mejor_unidades,
        "mejor_ingresos": mejor_ingresos,
        "analisis": analisis,
        "anios": anios,
        "meses": meses,
        "nombre_mejor": nombre_mejor,
    }


@reports_bp.route("/productos-mas-vendidos")
@login_required
@role_required("administrador")
def productos_mas_vendidos():
    modo = (request.args.get("modo") or "anio").strip().lower()
    datos = _datos_productos_mas_vendidos(
        modo=modo,
        anio=request.args.get("anio"),
        mes=request.args.get("mes"),
        todos=(request.args.get("todos") == "1"),
    )
    return render_template(
        "reports_productos_mas_vendidos.html",
        **datos,
        generado=datetime.now().strftime("%d/%m/%Y %H:%M"),
    )


@reports_bp.route("/productos-mas-vendidos/excel")
@login_required
@role_required("administrador")
def productos_mas_vendidos_excel():
    modo = (request.args.get("modo") or "anio").strip().lower()
    datos = _datos_productos_mas_vendidos(
        modo=modo,
        anio=request.args.get("anio"),
        mes=request.args.get("mes"),
        todos=True,
    )
    wb = Workbook()
    ws = wb.active
    ws.title = "Análisis"
    ws["A1"] = "Productos Más Vendidos - Análisis"
    ws["A1"].font = Font(size=14, bold=True, color="145369")
    ws["A2"] = f"Periodo: {datos['periodo_label']} | Generado: {datetime.now().strftime('%d/%m/%Y %H:%M')}"
    ws["A2"].font = Font(size=9, italic=True, color="6b7c85")
    fila = 4
    kpis = [
        ("Unidades vendidas", datos["total_unidades"]),
        ("Ingresos totales", datos["total_ingresos"]),
        ("Venta neta", datos["total_neto"]),
        ("Productos vendidos", datos["num_productos"]),
        ("Transacciones", datos["num_transacciones"]),
        ("Productos activos sin ventas", datos["sin_ventas"]),
        ("Producto más vendido", datos["top"]["nombre"] if datos["top"] else "-"),
        ("Unidades del más vendido", datos["top"]["unidades_txt"] if datos["top"] else "0"),
        ("Categoría líder", datos["categoria_lider"]),
        ("Marca líder", datos["marca_lider"]),
    ]
    for nombre, valor in kpis:
        ws.cell(row=fila, column=1, value=nombre).font = Font(bold=True)
        ws.cell(row=fila, column=2, value=valor)
        fila += 1
    fila += 1
    ws.cell(row=fila, column=1, value="Análisis").font = Font(bold=True, size=11)
    fila += 1
    for linea in datos["analisis"]:
        ws.cell(row=fila, column=1, value=linea)
        fila += 1
    ws.column_dimensions["A"].width = 110

    ws2 = wb.create_sheet("Ranking")
    headers = ["#", "Código", "Producto", "Categoría", "Marca", "Unidades", "Veces vendido",
               "Ingreso total", "Venta neta", "% unidades", "% ingresos", "Última venta"]
    fill = PatternFill(start_color="145369", end_color="145369", fill_type="solid")
    font = Font(bold=True, color="FFFFFF")
    for col, titulo in enumerate(headers, start=1):
        c = ws2.cell(row=1, column=col, value=titulo)
        c.font = font
        c.fill = fill
        c.alignment = Alignment(horizontal="center")
    for i, r in enumerate(datos["ranking"], start=2):
        valores = [r["pos"], r["codigo"], r["nombre"], r["categoria"], r["marca"], r["unidades"],
                   r["transacciones"], r["total"], r["neto"], r["participacion_unidades"],
                   r["participacion_ingresos"], r["ultima_venta"]]
        for col, valor in enumerate(valores, start=1):
            ws2.cell(row=i, column=col, value=valor)
    anchos = [6, 16, 42, 20, 18, 12, 14, 14, 14, 12, 12, 14]
    for i, ancho in enumerate(anchos, start=1):
        ws2.column_dimensions[get_column_letter(i)].width = ancho

    ws3 = wb.create_sheet("Historial")
    enc = ["#", "Código", "Producto"] + list(datos["etiquetas_periodos"]) + ["Total"]
    for col, titulo in enumerate(enc, start=1):
        c = ws3.cell(row=1, column=col, value=titulo)
        c.font = font
        c.fill = fill
        c.alignment = Alignment(horizontal="center")
    for i, r in enumerate(datos["matriz_filas"], start=2):
        ws3.cell(row=i, column=1, value=r["pos"])
        ws3.cell(row=i, column=2, value=r["codigo"])
        ws3.cell(row=i, column=3, value=r["nombre"])
        for j, v in enumerate(r["valores"], start=4):
            ws3.cell(row=i, column=j, value=v)
        ws3.cell(row=i, column=4 + len(r["valores"]), value=r["total"])
    ws3.column_dimensions["A"].width = 6
    ws3.column_dimensions["B"].width = 16
    ws3.column_dimensions["C"].width = 42

    buffer = io.BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    nombre_archivo = f"productos_mas_vendidos_{datos['modo']}_{datos['anio']}_{datos['mes']}.xlsx"
    return send_file(
        buffer,
        as_attachment=True,
        download_name=nombre_archivo,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )

# =====================================================================
# EXPORTACION PDF GENERICA PARA REPORTES (PyMuPDF)
# =====================================================================

def _pdf_reporte(titulo, subtitulo, lineas_resumen, tablas, landscape=True):
    import fitz

    ancho, alto = (842, 595) if landscape else (595, 842)
    margen = 28
    usable = ancho - 2 * margen
    doc = fitz.open()
    estado = {"page": doc.new_page(width=ancho, height=alto), "y": margen}

    def nueva_pagina():
        estado["page"] = doc.new_page(width=ancho, height=alto)
        estado["y"] = margen

    def asegurar(espacio):
        if estado["y"] + espacio > alto - margen - 10:
            nueva_pagina()

    def envolver(texto, size, width, fontname="helv"):
        texto = str(texto if texto is not None else "")
        palabras = texto.split()
        if not palabras:
            return [""]
        lineas = []
        actual = ""
        for palabra in palabras:
            cand = (actual + " " + palabra).strip()
            try:
                w = fitz.get_text_length(cand, fontname=fontname, fontsize=size)
            except Exception:
                w = len(cand) * size * 0.5
            if w <= width or not actual:
                actual = cand
            else:
                lineas.append(actual)
                actual = palabra
        if actual:
            lineas.append(actual)
        return lineas

    # Encabezado
    estado["page"].insert_text((margen, estado["y"] + 12), str(titulo), fontsize=14,
                               fontname="hebo", color=(0.04, 0.23, 0.31))
    estado["y"] += 24
    for lin in envolver(subtitulo, 8.5, usable):
        estado["page"].insert_text((margen, estado["y"] + 7), lin, fontsize=8.5, fontname="helv",
                                   color=(0.35, 0.4, 0.45))
        estado["y"] += 11
    estado["y"] += 6
    for lin in lineas_resumen:
        for sub in envolver(lin, 8, usable):
            asegurar(12)
            estado["page"].insert_text((margen, estado["y"] + 7), sub, fontsize=8, fontname="helv",
                                       color=(0.1, 0.12, 0.15))
            estado["y"] += 10.5
    estado["y"] += 4

    def dibujar_tabla(tabla):
        titulo_t = tabla.get("titulo") or ""
        if titulo_t:
            asegurar(24)
            estado["y"] += 4
            estado["page"].insert_text((margen, estado["y"] + 9), str(titulo_t), fontsize=10,
                                       fontname="hebo", color=(0.04, 0.23, 0.31))
            estado["y"] += 15
        headers = tabla.get("headers") or []
        filas = tabla.get("filas") or []
        pesos = tabla.get("widths") or [1] * len(headers)
        alineaciones = tabla.get("align") or ["l"] * len(headers)
        total_peso = sum(pesos) or 1
        anchos = [usable * p / total_peso for p in pesos]
        size = tabla.get("size", 7.2)
        line_h = size + 2.4
        pad = 3.0

        def dibujar_header():
            estado["page"].draw_rect(fitz.Rect(margen, estado["y"], ancho - margen, estado["y"] + 14),
                                     color=(0.72, 0.76, 0.8), fill=(0.9, 0.93, 0.95), width=0.4)
            x = margen
            for i, h in enumerate(headers):
                txt = envolver(h, size, anchos[i] - 2 * pad, "hebo")[0]
                estado["page"].insert_text((x + pad, estado["y"] + 9.5), txt, fontsize=size,
                                           fontname="hebo", color=(0.1, 0.15, 0.2))
                x += anchos[i]
            estado["y"] += 14

        asegurar(28)
        dibujar_header()
        for fila in filas:
            celdas = [""] * len(headers)
            for i in range(min(len(headers), len(fila))):
                celdas[i] = fila[i]
            envueltas = []
            max_lineas = 0
            for i, valor in enumerate(celdas):
                lineas = envolver(valor, size, anchos[i] - 2 * pad)
                if len(lineas) > 3:
                    extra = " ".join(lineas[2:])
                    while len(extra) > 3 and fitz.get_text_length(extra + "...", fontname="helv", fontsize=size) > (anchos[i] - 2 * pad):
                        extra = extra[:-1]
                    lineas = lineas[:2] + [extra + "..."]
                envueltas.append(lineas)
                max_lineas = max(max_lineas, len(lineas))
            alto_fila = max(11.0, max_lineas * line_h + 2 * pad)
            if estado["y"] + alto_fila > alto - margen - 10:
                nueva_pagina()
                dibujar_header()
            estado["page"].draw_rect(fitz.Rect(margen, estado["y"], ancho - margen, estado["y"] + alto_fila),
                                     color=(0.82, 0.85, 0.88), width=0.3)
            x = margen
            for i, lineas in enumerate(envueltas):
                for j, lin in enumerate(lineas):
                    wlin = fitz.get_text_length(lin, fontname="helv", fontsize=size)
                    al = alineaciones[i] if i < len(alineaciones) else "l"
                    if al == "r":
                        tx = x + anchos[i] - pad - wlin
                    elif al == "c":
                        tx = x + (anchos[i] - wlin) / 2
                    else:
                        tx = x + pad
                    estado["page"].insert_text((tx, estado["y"] + pad + (j + 1) * line_h - 1.5),
                                               lin, fontsize=size, fontname="helv", color=(0.12, 0.14, 0.17))
                x += anchos[i]
            estado["y"] += alto_fila
        estado["y"] += 8

    for tabla in tablas:
        if tabla.get("filas"):
            dibujar_tabla(tabla)

    total_paginas = len(doc)
    for i, pagina in enumerate(doc):
        pagina.insert_text((ancho - margen - 70, alto - 12), f"Pagina {i + 1} de {total_paginas}",
                           fontsize=7, fontname="helv", color=(0.45, 0.5, 0.55))
    data = doc.tobytes()
    doc.close()
    return data


@reports_bp.route("/productos-mas-vendidos/pdf")
@login_required
@role_required("administrador")
def productos_mas_vendidos_pdf():
    modo = (request.args.get("modo") or "anio").strip().lower()
    datos = _datos_productos_mas_vendidos(
        modo=modo,
        anio=request.args.get("anio"),
        mes=request.args.get("mes"),
        todos=True,
    )
    lineas = [
        f"Periodo: {datos['periodo_label']} ({datos['desde']} a {datos['hasta']}) | Generado: {datetime.now().strftime('%d/%m/%Y %H:%M')}",
        f"Unidades vendidas: {datos['total_unidades_txt']} | Ingresos: ${datos['total_ingresos']:.2f} | Venta neta: ${datos['total_neto']:.2f}",
        f"Productos vendidos: {datos['num_productos']} | Ventas: {datos['num_transacciones']} | Productos activos sin ventas: {datos['sin_ventas']}",
    ] + list(datos["analisis"])
    filas_ranking = [
        [r["pos"], r["codigo"], r["nombre"], r["categoria"], r["marca"], r["unidades_txt"],
         r["transacciones"], f"${r['total']:.2f}", f"{r['participacion_unidades']:.1f}%"]
        for r in datos["ranking"]
    ]
    filas_hist = [
        [f["pos"], f["nombre"]] + list(f["valores_txt"]) + [f["total_txt"]]
        for f in datos["matriz_filas"]
    ]
    n_per = len(datos["etiquetas_periodos"])
    tablas = [
        {
            "titulo": "Ranking de productos vendidos",
            "headers": ["#", "Codigo", "Producto", "Categoria", "Marca", "Unidades", "Ventas", "Ingresos", "% und."],
            "widths": [5, 12, 34, 15, 14, 10, 8, 12, 8],
            "align": ["c", "l", "l", "l", "l", "r", "r", "r", "r"],
            "filas": filas_ranking,
        },
        {
            "titulo": "Historial por periodo (unidades)",
            "headers": ["#", "Producto"] + list(datos["etiquetas_periodos"]) + ["Total"],
            "widths": [5, 26] + [max(2.5, 12 / max(n_per, 1))] * n_per + [7],
            "align": ["c", "l"] + ["r"] * n_per + ["r"],
            "filas": filas_hist,
            "size": 6.5 if n_per > 12 else 7.2,
        },
    ]
    pdf = _pdf_reporte("Productos Mas Vendidos", f"{datos['periodo_label']} - Analisis de rotacion y ventas", lineas, tablas, landscape=True)
    nombre = f"productos_mas_vendidos_{datos['modo']}_{datos['anio']}_{datos['mes']}.pdf"
    return send_file(io.BytesIO(pdf), as_attachment=True, download_name=nombre, mimetype="application/pdf")

