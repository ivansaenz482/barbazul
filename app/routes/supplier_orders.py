import os
import io
import uuid
import math
from datetime import datetime, date, timedelta

from flask import Blueprint, render_template, request, redirect, url_for, flash, current_app, send_file
from flask_login import login_required, current_user
from werkzeug.utils import secure_filename
from sqlalchemy import func
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter

from app.extensions import db
from app.models import (Supplier, Product, SupplierOrder, SupplierOrderDetail,
                        InventoryMovement, PurchaseInvoice, PurchaseInvoiceDetail,
                        HistorialVenta, HistorialVentaDetalle,
                        HistorialCompra, HistorialCompraDetalle)
from app.utils import role_required, fecha_local
from app.audit import registrar
from app.dinero import redondear, como_float, parsear_monto

supplier_orders_bp = Blueprint("supplier_orders", __name__, url_prefix="/pedidos-proveedor")


def _line_items_desde_form():
    """Lee los productos del formulario y devuelve (line_items, error)."""
    product_ids = request.form.getlist("product_id[]")
    quantities = request.form.getlist("quantity[]")
    costs = request.form.getlist("unit_cost[]")

    line_items = []
    for pid, qty, cost in zip(product_ids, quantities, costs):
        if not pid or not qty or not cost:
            continue
        product = Product.query.get(int(pid))
        try:
            quantity = int(float(qty))
        except (TypeError, ValueError):
            continue
        monto = parsear_monto(cost)
        if monto is None:
            continue
        unit_cost = como_float(monto)
        if not product or quantity <= 0 or unit_cost < 0:
            continue
        line_items.append((product, quantity, unit_cost))

    if not line_items:
        return None, "Debes agregar al menos un producto con cantidad y costo válidos."
    return line_items, None


def _aplicar_stock(order, line_items, accion="creado"):
    """Suma el stock de cada linea a la ubicacion destino y registra movimientos."""
    from app.stock import sumar_stock
    for product, quantity, unit_cost in line_items:
        sumar_stock(product, order.bodega_destino, quantity)
        product.cost_price = unit_cost
        db.session.add(InventoryMovement(
            product_id=product.product_id,
            movement_type="entrada",
            quantity=quantity,
            reference_type="pedido_proveedor",
            reference_id=order.order_id,
            user_id=current_user.user_id,
            notes=f"Pedido a proveedor {order.codigo()} -> {order.bodega_label()} ({accion})",
        ))


def _revertir_stock(order):
    """Devuelve el stock sumado por este pedido y borra sus movimientos."""
    from app.stock import restar_stock
    for detalle in list(order.details):
        prod = detalle.product
        if prod:
            restar_stock(prod, order.bodega_destino, detalle.quantity)
    for m in InventoryMovement.query.filter_by(
            reference_type="pedido_proveedor", reference_id=order.order_id).all():
        db.session.delete(m)


def _stock_aplicado(order):
    """True si el pedido ya tiene su stock sumado (existen movimientos de pedido)."""
    return InventoryMovement.query.filter_by(
        reference_type="pedido_proveedor", reference_id=order.order_id).count() > 0


@supplier_orders_bp.route("/")
@login_required
@role_required("administrador")
def orders_list():
    q = request.args.get("q", "").strip()
    query = SupplierOrder.query
    if q:
        like = f"%{q}%"
        query = query.join(Supplier).filter(
            db.or_(
                Supplier.name.ilike(like),
                SupplierOrder.order_number.ilike(like),
                db.cast(SupplierOrder.order_id, db.String).ilike(like),
            )
        )
    orders = query.order_by(SupplierOrder.order_id.desc()).all()
    return render_template("supplier_orders_list.html", orders=orders, q=q)


def _datos_pedidos_sugeridos(args):
    """Calcula los pedidos sugeridos por proveedor a partir de filtros (HTML y Excel)."""
    from app.models import Category
    categoria = (args.get("categoria") or "").strip()
    supplier_id = (args.get("supplier_id") or "").strip()
    q = (args.get("q") or "").strip()[:80]
    periodo_raw = (args.get("periodo") or "90").strip()
    cobertura_raw = (args.get("cobertura") or "90").strip()
    try:
        cobertura = int(cobertura_raw)
    except (TypeError, ValueError):
        cobertura = 90
    if cobertura not in (15, 30, 45, 60, 90, 120, 150, 180, 240, 365):
        cobertura = 90
    min_ventas = 2 if args.get("min_ventas") == "2" else 0

    hoy = fecha_local()
    anio_hist = db.session.query(func.max(HistorialVenta.anio)).scalar() or 2026
    if periodo_raw == "2026":
        periodo = "2026"
        inicio = date(anio_hist, 1, 1)
        fin = date(anio_hist, 12, 31)
        fin_real = min(hoy, fin) if hoy >= inicio else fin
        dias_periodo = max(1, (fin_real - inicio).days + 1)
        inicio_dt = datetime.combine(inicio, datetime.min.time())
        fin_dt = datetime.combine(fin_real + timedelta(days=1), datetime.min.time())
        periodo_label = f"A?o {anio_hist}"
    else:
        try:
            periodo = int(periodo_raw)
        except (TypeError, ValueError):
            periodo = 90
        if periodo not in (30, 60, 90, 180, 365):
            periodo = 90
        inicio = hoy - timedelta(days=periodo - 1)
        dias_periodo = periodo
        inicio_dt = datetime.combine(inicio, datetime.min.time())
        fin_dt = datetime.combine(hoy + timedelta(days=1), datetime.min.time())
        periodo_label = f"?ltimos {periodo} d?as"

    ventas_map = {}
    try:
        filas = (
            db.session.query(
                HistorialVentaDetalle.product_id,
                func.sum(HistorialVentaDetalle.cantidad),
                func.max(HistorialVenta.fecha),
            )
            .join(HistorialVenta, HistorialVenta.id == HistorialVentaDetalle.venta_id)
            .filter(
                HistorialVenta.estado == "activa",
                HistorialVenta.anio == anio_hist,
                HistorialVenta.fecha >= inicio_dt,
                HistorialVenta.fecha < fin_dt,
                HistorialVentaDetalle.product_id.isnot(None),
            )
            .group_by(HistorialVentaDetalle.product_id).all()
        )
        for pid, uds, ultima in filas:
            ventas_map[pid] = (float(uds or 0), ultima)
    except Exception:
        db.session.rollback()
        ventas_map = {}

    ultimo_costo = {}
    try:
        filas_costo = (
            db.session.query(HistorialCompraDetalle.product_id, HistorialCompraDetalle.precio_unitario)
            .join(HistorialCompra, HistorialCompra.id == HistorialCompraDetalle.compra_id)
            .filter(HistorialCompra.estado == "activa",
                    HistorialCompraDetalle.product_id.isnot(None))
            .order_by(HistorialCompra.fecha.desc(), HistorialCompra.id.desc()).all()
        )
        for pid, precio in filas_costo:
            if pid not in ultimo_costo and precio:
                ultimo_costo[pid] = float(precio)
    except Exception:
        db.session.rollback()
        ultimo_costo = {}

    query = Product.query.filter(Product.active.is_(True))
    if categoria.isdigit():
        query = query.filter(Product.category_id == int(categoria))
    if supplier_id == "sin":
        query = query.filter(Product.supplier_id.is_(None))
    elif supplier_id.isdigit():
        query = query.filter(Product.supplier_id == int(supplier_id))
    if q:
        like = f"%{q}%"
        query = query.filter(db.or_(
            Product.name.ilike(like), Product.sku.ilike(like), Product.barcode.ilike(like)))
    productos = query.order_by(Product.name).all()
    supplier_sel = db.session.get(Supplier, int(supplier_id)) if supplier_id.isdigit() else None
    # Si se elige un proveedor, mostrar TODO su catalogo activo: con stock, sin stock, sin ventas o con ventas.
    mostrar_todos = supplier_sel is not None

    grupos = {}
    total_general = 0.0
    total_unidades = 0
    total_productos = 0
    for p in productos:
        stock_local = int(p.current_stock or 0)
        stock_matriz = int(p.stock_matriz or 0)
        stock = stock_local + stock_matriz
        minimo = int(p.min_stock or 0)
        maximo = int(p.max_stock or 0)
        uds, ultima_venta = ventas_map.get(p.product_id, (0.0, None))

        objetivo_min = max(maximo, minimo * 2) if (minimo > 0 or maximo > minimo) else 0
        objetivo_demanda = math.ceil((uds / dias_periodo) * cobertura) if uds > 0 else 0
        objetivo = max(objetivo_min, objetivo_demanda)
        sugerido = max(0, objetivo - stock)
        bajo_minimo = minimo > 0 and stock <= minimo

        if not mostrar_todos:
            if sugerido <= 0 or not (uds > 0 or bajo_minimo):
                continue
            if min_ventas >= 2 and uds < min_ventas and not bajo_minimo:
                continue

        if sugerido > 0:
            if uds > 0 and objetivo_demanda >= objetivo_min:
                estado = "Por ventas"
                estado_clase = "success"
            else:
                estado = "Bajo stock mínimo"
                estado_clase = "warning"
        elif stock > 0:
            estado = "Con stock (no reponer)"
            estado_clase = "secondary"
        else:
            estado = "Sin stock (sin mínimo/ventas)"
            estado_clase = "danger"

        costo = float(p.cost_price or 0)
        if costo <= 0:
            costo = ultimo_costo.get(p.product_id, 0.0)
        subtotal = sugerido * costo
        cobertura_actual = round(stock / (uds / dias_periodo), 1) if uds > 0 else None
        clave = p.supplier_id
        if clave not in grupos:
            grupos[clave] = {"supplier": p.supplier, "items": [], "total": 0.0, "unidades": 0}
        grupos[clave]["items"].append({
            "product": p,
            "stock": stock,
            "stock_local": stock_local,
            "stock_matriz": stock_matriz,
            "min_stock": minimo,
            "max_stock": maximo,
            "uds": round(uds, 2),
            "promedio_mes": round(uds / dias_periodo * 30, 1),
            "ultima_venta": ultima_venta,
            "cobertura_actual": cobertura_actual,
            "objetivo": objetivo,
            "sugerido": sugerido,
            "costo": costo,
            "subtotal": subtotal,
            "por_demanda": uds > 0,
            "estado": estado,
            "estado_clase": estado_clase,
            "categoria": p.category.name if p.category else "",
            "marca": p.brand or "",
        })
        grupos[clave]["total"] += subtotal
        grupos[clave]["unidades"] += sugerido
        total_general += subtotal
        total_unidades += sugerido
        total_productos += 1

    for g in grupos.values():
        g["items"].sort(key=lambda it: (-it["subtotal"], -it["uds"], it["product"].name))
    grupos_lista = sorted(
        grupos.values(),
        key=lambda g: (g["supplier"] is None, -g["total"],
                       g["supplier"].name if g["supplier"] else ""),
    )
    return {
        "grupos": grupos_lista,
        "selected_categoria": categoria, "selected_supplier": supplier_id, "q": q,
        "selected_supplier_nombre": supplier_sel.name if supplier_sel else "",
        "mostrar_todos": mostrar_todos,
        "periodo": periodo, "cobertura": cobertura, "min_ventas": min_ventas,
        "periodo_label": periodo_label, "dias_periodo": dias_periodo, "anio_hist": anio_hist,
        "total_general": total_general, "total_unidades": total_unidades,
        "total_productos": total_productos,
    }


@supplier_orders_bp.route("/sugeridos")
@login_required
@role_required("administrador")
def pedidos_sugeridos():
    """Pedidos sugeridos por proveedor usando stock actual + stock minimo/maximo
    + historial de ventas SISCOM 2026."""
    from app.models import Category
    ctx = _datos_pedidos_sugeridos(request.args)
    categorias = Category.query.order_by(Category.name).all()
    suppliers = Supplier.query.order_by(Supplier.name).all()
    return render_template(
        "supplier_orders_sugeridos.html", categorias=categorias, suppliers=suppliers,
        today=date.today().isoformat(),
        now=datetime.now().strftime("%d/%m/%Y %H:%M"),
        **ctx,
    )


@supplier_orders_bp.route("/sugeridos/excel")
@login_required
@role_required("administrador")
def pedidos_sugeridos_excel():
    """Exporta los pedidos sugeridos filtrados a Excel."""
    ctx = _datos_pedidos_sugeridos(request.args)
    wb = Workbook()
    ws = wb.active
    ws.title = "Pedidos sugeridos"
    bold = Font(bold=True)
    header_fill = PatternFill("solid", fgColor="0B3A4F")
    header_font = Font(bold=True, color="FFFFFF")
    group_fill = PatternFill("solid", fgColor="DCEFF4")
    total_fill = PatternFill("solid", fgColor="FFF3CD")
    thin = Side(style="thin", color="D9E2E8")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    ws["A1"] = "Pedidos Sugeridos a Proveedor"
    ws["A1"].font = Font(bold=True, size=14, color="0B3A4F")
    ws.merge_cells("A1:S1")
    ws["A2"] = (f"Periodo de ventas: {ctx['periodo_label']}  |  Cobertura: {ctx['cobertura']} días  |  "
                f"Historial SISCOM {ctx['anio_hist']}  |  Productos: {ctx['total_productos']}  |  "
                f"Unidades: {ctx['total_unidades']}  |  Costo estimado: ${ctx['total_general']:,.2f}"
                + (f"  |  Proveedor: {ctx['selected_supplier_nombre']} (todos sus productos)" if ctx.get('mostrar_todos') else ""))
    ws["A2"].font = Font(size=10, color="44546A")
    ws.merge_cells("A2:S2")

    headers = ["Proveedor", "C?digo", "Producto", "Marca", "Categor?a", "Stock Local", "Stock Matriz",
               "Stock Total", "M?n.", "M?x.", f"Vendidos ({ctx['periodo_label']})", "Promedio/mes",
               "Cobertura actual (días)", "Objetivo", "Pedir", "Costo unit.", "Subtotal", "Última venta", "Situación"]
    header_row = 4
    for col, titulo in enumerate(headers, 1):
        c = ws.cell(row=header_row, column=col, value=titulo)
        c.font = header_font; c.fill = header_fill; c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True); c.border = border
    ws.freeze_panes = "A5"
    ws.auto_filter.ref = f"A{header_row}:{get_column_letter(len(headers))}{header_row}"

    row = header_row + 1
    money_fmt = '#,##0.00'
    for g in ctx["grupos"]:
        proveedor = g["supplier"].name if g["supplier"] else "Sin proveedor asignado"
        for it in g["items"]:
            p = it["product"]
            valores = [
                proveedor, p.sku or p.barcode or p.product_id, p.name, it["marca"], it["categoria"],
                it["stock_local"], it["stock_matriz"], it["stock"], it["min_stock"], it["max_stock"],
                it["uds"], it["promedio_mes"], it["cobertura_actual"] if it["cobertura_actual"] is not None else "",
                it["objetivo"], it["sugerido"], it["costo"], it["subtotal"],
                it["ultima_venta"].strftime("%d/%m/%Y") if it["ultima_venta"] else "",
                it.get("estado") or ("Por ventas" if it["por_demanda"] else "Bajo stock mínimo"),
            ]
            for col, valor in enumerate(valores, 1):
                c = ws.cell(row=row, column=col, value=valor)
                c.border = border
                if col in (16, 17):
                    c.number_format = money_fmt
                if col in (10, 11, 13, 14, 15):
                    c.alignment = Alignment(horizontal="right")
            row += 1
        c = ws.cell(row=row, column=1, value=f"Total {proveedor}")
        c.font = bold; c.fill = total_fill
        ws.cell(row=row, column=2, value=f"{len(g['items'])} producto(s)").font = bold
        ws.cell(row=row, column=2).fill = total_fill
        ws.cell(row=row, column=13, value=g["unidades"]).font = bold
        ws.cell(row=row, column=13).fill = total_fill
        ws.cell(row=row, column=15, value=g["total"]).font = bold
        ws.cell(row=row, column=15).fill = total_fill
        ws.cell(row=row, column=15).number_format = money_fmt
        for col in range(1, len(headers) + 1):
            ws.cell(row=row, column=col).border = border
        row += 1

    row += 1
    ws.cell(row=row, column=1, value="TOTAL GENERAL").font = bold
    ws.cell(row=row, column=1).fill = total_fill
    ws.cell(row=row, column=2, value=f"{ctx['total_productos']} producto(s)").font = bold
    ws.cell(row=row, column=2).fill = total_fill
    ws.cell(row=row, column=13, value=ctx["total_unidades"]).font = bold
    ws.cell(row=row, column=13).fill = total_fill
    ws.cell(row=row, column=15, value=ctx["total_general"]).font = bold
    ws.cell(row=row, column=15).fill = total_fill
    ws.cell(row=row, column=15).number_format = money_fmt

    widths = [30, 18, 46, 16, 20, 11, 11, 11, 8, 8, 16, 13, 16, 10, 9, 12, 12, 12, 18]
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w

    ws2 = wb.create_sheet("Resumen proveedores")
    ws2.append(["Proveedor", "Productos", "Unidades sugeridas", "Costo estimado"])
    for col in range(1, 5):
        c = ws2.cell(row=1, column=col); c.font = header_font; c.fill = header_fill; c.alignment = Alignment(horizontal="center")
    for g in ctx["grupos"]:
        ws2.append([g["supplier"].name if g["supplier"] else "Sin proveedor asignado",
                    len(g["items"]), g["unidades"], round(g["total"], 2)])
    ws2.append(["TOTAL", ctx["total_productos"], ctx["total_unidades"], round(ctx["total_general"], 2)])
    for c in ws2[ws2.max_row]:
        c.font = bold; c.fill = total_fill
    for r in range(2, ws2.max_row + 1):
        ws2.cell(row=r, column=4).number_format = money_fmt
    for i, w in enumerate([34, 12, 18, 16], 1):
        ws2.column_dimensions[get_column_letter(i)].width = w

    salida = io.BytesIO()
    wb.save(salida)
    salida.seek(0)
    nombre = f"pedidos_sugeridos_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
    return send_file(salida, as_attachment=True, download_name=nombre,
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@supplier_orders_bp.route("/nuevo", methods=["GET", "POST"])
@login_required
@role_required("administrador")
def order_new():
    suppliers = Supplier.query.order_by(Supplier.name).all()
    products = []

    if request.method == "POST":
        supplier_id = request.form.get("supplier_id")
        supplier = Supplier.query.get(supplier_id) if supplier_id else None
        if not supplier:
            flash("Debes seleccionar un proveedor.", "danger")
            return render_template("supplier_order_form.html", suppliers=suppliers, products=products, today=date.today().isoformat())

        line_items, error = _line_items_desde_form()
        if error:
            flash(error, "danger")
            return render_template("supplier_order_form.html", suppliers=suppliers, products=products, today=date.today().isoformat())

        try:
            order_date = datetime.strptime(request.form.get("order_date", ""), "%Y-%m-%d").date()
        except (ValueError, TypeError):
            order_date = date.today()

        from app.stock import es_ubicacion_valida
        bodega_destino = request.form.get("bodega_destino", "local")
        if not es_ubicacion_valida(bodega_destino):
            bodega_destino = "local"

        order = SupplierOrder(
            order_number=request.form.get("order_number", "").strip() or None,
            supplier_id=supplier.supplier_id,
            order_date=order_date,
            bodega_destino=bodega_destino,
            status="borrador",
            notes=request.form.get("notes", "").strip() or None,
            created_by=current_user.user_id,
        )
        db.session.add(order)
        db.session.flush()

        # Codigo generado si no se indico uno
        if not order.order_number:
            order.order_number = f"PED-{order.order_id:05d}"

        total = redondear(0)
        for product, quantity, unit_cost in line_items:
            db.session.add(SupplierOrderDetail(
                order_id=order.order_id,
                product_id=product.product_id,
                quantity=quantity,
                unit_cost=redondear(unit_cost),
            ))
            total += redondear(redondear(unit_cost) * quantity)

        order.total_amount = total
        _aplicar_stock(order, line_items, accion="creado")

        # Control anti-duplicado: avisar si algun producto ya esta en otro pedido
        # pendiente del mismo proveedor (para no pedir lo mismo dos veces).
        pids = [p.product_id for p, _, _ in line_items]
        repetidos = []
        for o in SupplierOrder.query.filter(
                SupplierOrder.supplier_id == supplier.supplier_id,
                SupplierOrder.order_id != order.order_id,
                SupplierOrder.purchase_invoice_id.is_(None),
                SupplierOrder.status != "anulado").all():
            for d in o.details:
                if d.product_id in pids and d.product.name not in repetidos:
                    repetidos.append(d.product.name)
        if repetidos:
            flash("Aviso anti-duplicado: este proveedor ya tiene un pedido pendiente con: "
                  + ", ".join(repetidos) + ". Revisa que no estés duplicando el pedido.", "warning")

        db.session.commit()
        flash(f"Pedido a proveedor {order.codigo()} creado. Stock sumado a {order.bodega_label()}.", "success")
        registrar("pedido_creado", detalle=f"Pedido {order.codigo()} por ${float(order.total_amount or 0):.2f}", entidad="pedido", entidad_id=order.order_id)
        return redirect(url_for("supplier_orders.order_detail", order_id=order.order_id))

    return render_template("supplier_order_form.html", suppliers=suppliers, products=products, today=date.today().isoformat())


@supplier_orders_bp.route("/<int:order_id>")
@login_required
@role_required("administrador")
def order_detail(order_id):
    order = SupplierOrder.query.get_or_404(order_id)
    return render_template("supplier_order_detail.html", order=order)


@supplier_orders_bp.route("/<int:order_id>/editar", methods=["GET", "POST"])
@login_required
@role_required("administrador")
def order_edit(order_id):
    order = SupplierOrder.query.get_or_404(order_id)
    if order.convertido():
        flash("Este pedido ya fue convertido en Compra. Edítalo desde el módulo Compras.", "warning")
        return redirect(url_for("supplier_orders.order_detail", order_id=order.order_id))
    suppliers = Supplier.query.order_by(Supplier.name).all()
    products = []

    if request.method == "POST":
        supplier_id = request.form.get("supplier_id")
        supplier = Supplier.query.get(supplier_id) if supplier_id else None
        if not supplier:
            flash("Debes seleccionar un proveedor.", "danger")
            return render_template("supplier_order_form.html", order=order, suppliers=suppliers, products=products, today=date.today().isoformat())

        line_items, error = _line_items_desde_form()
        if error:
            flash(error, "danger")
            return render_template("supplier_order_form.html", order=order, suppliers=suppliers, products=products, today=date.today().isoformat())

        try:
            order_date = datetime.strptime(request.form.get("order_date", ""), "%Y-%m-%d").date()
        except (ValueError, TypeError):
            order_date = order.order_date

        from app.stock import es_ubicacion_valida
        bodega_destino = request.form.get("bodega_destino", order.bodega_destino)
        if not es_ubicacion_valida(bodega_destino):
            bodega_destino = order.bodega_destino

        # Revertir stock y movimientos anteriores antes de re-aplicar
        _revertir_stock(order)
        for detalle in list(order.details):
            db.session.delete(detalle)
        db.session.flush()

        order.supplier_id = supplier.supplier_id
        order.order_date = order_date
        order.bodega_destino = bodega_destino
        order.order_number = request.form.get("order_number", "").strip() or order.order_number
        order.notes = request.form.get("notes", "").strip() or None
        status = request.form.get("status", order.status)
        if status in ("borrador", "enviado", "recibido", "anulado"):
            order.status = status

        total = redondear(0)
        for product, quantity, unit_cost in line_items:
            db.session.add(SupplierOrderDetail(
                order_id=order.order_id,
                product_id=product.product_id,
                quantity=quantity,
                unit_cost=redondear(unit_cost),
            ))
            total += redondear(redondear(unit_cost) * quantity)

        order.total_amount = total
        _aplicar_stock(order, line_items, accion="editado")

        db.session.commit()
        flash(f"Pedido a proveedor {order.codigo()} actualizado. Stock recalculado.", "success")
        return redirect(url_for("supplier_orders.order_detail", order_id=order.order_id))

    return render_template("supplier_order_form.html", order=order, suppliers=suppliers, products=products, today=date.today().isoformat())


@supplier_orders_bp.route("/<int:order_id>/marcar", methods=["POST"])
@login_required
@role_required("administrador")
def order_marcar(order_id):
    order = SupplierOrder.query.get_or_404(order_id)
    nuevo = request.form.get("status", "")
    if nuevo in ("borrador", "enviado", "recibido", "anulado"):
        order.status = nuevo
        db.session.commit()
        flash(f"Pedido {order.codigo()} marcado como {order.status_label()}.", "success")
    return redirect(url_for("supplier_orders.order_detail", order_id=order.order_id))


@supplier_orders_bp.route("/<int:order_id>/eliminar", methods=["POST"])
@login_required
@role_required("administrador")
def order_delete(order_id):
    order = SupplierOrder.query.get_or_404(order_id)
    if order.convertido():
        flash("Este pedido ya fue convertido en Compra. No se puede eliminar; gestiona la factura desde Compras.", "warning")
        return redirect(url_for("supplier_orders.order_detail", order_id=order.order_id))
    codigo = order.codigo()
    _revertir_stock(order)
    db.session.delete(order)
    db.session.commit()
    flash(f"Pedido a proveedor {codigo} eliminado. Stock devuelto.", "info")
    registrar("pedido_eliminado", detalle=f"Pedido {codigo} eliminado", entidad="pedido", entidad_id=order_id)
    return redirect(url_for("supplier_orders.orders_list"))


@supplier_orders_bp.route("/<int:order_id>/convertir", methods=["GET", "POST"])
@login_required
@role_required("administrador")
def order_convert(order_id):
    """
    Convierte un pedido a proveedor en una Factura de Compra (cuando la
    mercaderia ya llego). Se quita el stock que sumo el pedido y la compra
    lo vuelve a registrar, quedando todo bajo el modulo Compras con su plazo.
    """
    order = SupplierOrder.query.get_or_404(order_id)

    if order.convertido():
        flash("Este pedido ya fue convertido en compra.", "info")
        return redirect(url_for("supplier_orders.order_detail", order_id=order.order_id))
    if not order.details:
        flash("El pedido no tiene productos para convertir.", "danger")
        return redirect(url_for("supplier_orders.order_detail", order_id=order.order_id))

    stock_ya_aplicado = _stock_aplicado(order)

    if request.method == "POST":
        # Control anti-duplicado: si el pedido ya sumo stock, exigir confirmacion
        # (asi se traspasa el inventario una sola vez, sin duplicar).
        if stock_ya_aplicado and request.form.get("confirmar_stock") != "1":
            flash("Este pedido ya sumó stock. Marca la casilla de confirmación para convertir sin duplicar.", "warning")
            return render_template("supplier_order_convert.html", order=order,
                                   today=date.today().isoformat(), stock_aplicado=True)

        try:
            invoice_date = datetime.strptime(request.form.get("invoice_date", ""), "%Y-%m-%d").date()
        except (ValueError, TypeError):
            invoice_date = date.today()

        payment_type = request.form.get("payment_type", "credito")
        if payment_type not in ("efectivo", "credito"):
            payment_type = "credito"

        term = request.form.get("credit_term_days", order.supplier.credit_term_days or "0")
        if term not in ("0", "30", "60", "90"):
            term = "0"

        from app.stock import es_ubicacion_valida, sumar_stock, etiqueta_ubicacion
        bodega = request.form.get("bodega_destino", order.bodega_destino)
        if not es_ubicacion_valida(bodega):
            bodega = order.bodega_destino

        due_date = None
        if payment_type == "credito":
            dias = int(term) if int(term) > 0 else 30
            due_date = invoice_date + timedelta(days=dias)

        # 1) Quitar el stock que habia sumado el pedido
        _revertir_stock(order)
        db.session.flush()

        # 2) Crear la factura de compra con el plazo del proveedor
        invoice = PurchaseInvoice(
            supplier_id=order.supplier_id,
            invoice_number=request.form.get("invoice_number", "").strip() or None,
            invoice_date=invoice_date,
            source_type="manual",
            registered_by=current_user.user_id,
            payment_type=payment_type,
            due_date=due_date,
            status="pendiente",
            bodega_destino=bodega,
        )
        db.session.add(invoice)
        db.session.flush()

        # Adjuntar imagen/PDF de la factura del proveedor (opcional)
        archivo = request.files.get("factura_imagen")
        if archivo and archivo.filename:
            ext = archivo.filename.rsplit(".", 1)[-1].lower() if "." in archivo.filename else ""
            if ext in ("png", "jpg", "jpeg", "webp", "gif", "pdf"):
                os.makedirs(current_app.config["UPLOAD_FOLDER"], exist_ok=True)
                fname = secure_filename(archivo.filename)
                unique = f"{uuid.uuid4().hex}_{fname}"
                save_path = os.path.join(current_app.config["UPLOAD_FOLDER"], unique)
                archivo.save(save_path)
                invoice.file_path = save_path
                invoice.source_type = "pdf" if ext == "pdf" else "imagen"

        total = redondear(0)
        for detalle in order.details:
            db.session.add(PurchaseInvoiceDetail(
                invoice_id=invoice.invoice_id,
                product_id=detalle.product_id,
                quantity=detalle.quantity,
                unit_cost=redondear(detalle.unit_cost),
            ))
            product = detalle.product
            if product:
                sumar_stock(product, bodega, detalle.quantity)
                product.cost_price = como_float(detalle.unit_cost)
                db.session.add(InventoryMovement(
                    product_id=product.product_id,
                    movement_type="entrada",
                    quantity=detalle.quantity,
                    reference_type="compra",
                    reference_id=invoice.invoice_id,
                    user_id=current_user.user_id,
                    notes=f"Compra #{invoice.invoice_id} desde pedido {order.codigo()} -> {etiqueta_ubicacion(bodega)}",
                ))
            total += redondear(redondear(detalle.unit_cost) * detalle.quantity)

        invoice.subtotal = total
        from app.impuestos import iva_porcentaje_actual
        iva_pct = redondear(iva_porcentaje_actual())
        iva_monto = redondear(total * iva_pct / 100)
        invoice.iva_porcentaje = iva_pct
        invoice.iva_amount = iva_monto
        invoice.total_amount = redondear(total + iva_monto)
        order.purchase_invoice_id = invoice.invoice_id
        order.status = "recibido"

        db.session.commit()
        flash(f"Pedido {order.codigo()} convertido en Compra #{invoice.invoice_id}. "
              f"Stock registrado en bodega {bodega}.", "success")
        registrar("pedido_convertido", detalle=f"Pedido {order.codigo()} -> Compra #{invoice.invoice_id}", entidad="pedido", entidad_id=order.order_id)
        return redirect(url_for("purchases.purchase_detail", invoice_id=invoice.invoice_id))

    return render_template("supplier_order_convert.html", order=order,
                           today=date.today().isoformat(), stock_aplicado=stock_ya_aplicado)
