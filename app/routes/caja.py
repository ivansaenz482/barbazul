from datetime import datetime, date, time, timedelta
from flask import Blueprint, render_template, request, redirect, url_for, flash, jsonify, Response, abort
from flask_login import login_required, current_user
from sqlalchemy import func
from app.extensions import db
from app.models import Product, Customer, Sale, SaleDetail, Branch
from app.routes.sales import _validar_line_items, _ejecutar_entrega, _permite_venta_sin_stock, _avisar_stock_bajo
from app.utils import generar_barcode_svg, role_required, perm_required
from app.etiquetas import TAMANOS, TAMANO_DEFAULT, obtener_tamano, codigo_de, precio_de
from app.impuestos import iva_porcentaje_actual

caja_bp = Blueprint("caja", __name__, url_prefix="/caja")

NOMBRE_CLIENTE_MOSTRADOR = "Venta de Mostrador"
NOMBRE_CLIENTE_CONSUMIDOR = "Consumidor Final"
TIPO_DOCUMENTOS = ("factura", "nota_venta_autorizada", "nota_pedido")


def _productos_vendibles():
    """Productos activos que el usuario puede vender (respeta categorias asignadas)."""
    query = Product.query.filter_by(active=True)
    if not current_user.is_admin() and current_user.allowed_categories:
        categorias_permitidas = [c.category_id for c in current_user.allowed_categories]
        query = query.filter(Product.category_id.in_(categorias_permitidas))
    return query.order_by(Product.name).all()


def _cliente_mostrador():
    """Devuelve (o crea la primera vez) el cliente generico 'Venta de Mostrador'."""
    cliente = Customer.query.filter_by(full_name=NOMBRE_CLIENTE_MOSTRADOR).first()
    if not cliente:
        cliente = Customer(
            full_name=NOMBRE_CLIENTE_MOSTRADOR,
            cedula="9999999999",
            customer_type="efectivo",
            active=True,
        )
        db.session.add(cliente)
        db.session.commit()
    return cliente


def _cliente_consumidor_final():
    """Devuelve (o crea la primera vez) el cliente generico 'Consumidor Final'."""
    cliente = Customer.query.filter_by(full_name=NOMBRE_CLIENTE_CONSUMIDOR).first()
    if not cliente:
        cliente = Customer(
            full_name=NOMBRE_CLIENTE_CONSUMIDOR,
            cedula="9999999998",
            customer_type="efectivo",
            active=True,
        )
        db.session.add(cliente)
        db.session.commit()
    return cliente


def _bodega_caja():
    """Ubicacion con la que opera el usuario en la caja."""
    if current_user.ve_todas_bodegas():
        from app.stock import es_ubicacion_valida
        b = request.values.get("bodega", "local")
        return b if es_ubicacion_valida(b) else "local"
    return current_user.bodega or "local"


def _info_producto(product):
    from app.stock import stock_en
    bodega = _bodega_caja()
    stock = stock_en(product, bodega)
    return {
        "product_id": product.product_id,
        "sku": product.sku or "",
        "barcode": product.barcode or "",
        "name": product.name,
        "presentacion": product.presentacion or product.unit_measure or "unidad",
        "category": product.category.name if product.category else "",
        "sale_price": float(product.sale_price or 0),
        "price": float(product.sale_price or 0),
        "price_credito": float(product.price_credito or product.sale_price or 0),
        "price_mayorista": float(product.price_mayorista or product.sale_price or 0),
        "cost_price": float(product.cost_price or 0),
        "current_stock": stock,
        "stock_local": product.current_stock or 0,
        "stock_matriz": product.stock_matriz or 0,
        "bodega": bodega,
        "image_url": url_for("products.product_image", product_id=product.product_id) if product.image_path else None,
    }


@caja_bp.route("/")
@login_required
@perm_required("can_view_ventas")
def caja_index():
    productos = _productos_vendibles()
    clientes = Customer.query.filter_by(active=True).order_by(Customer.full_name).all()
    hoy = date.today()
    inicio = datetime.combine(hoy, time.min)
    fin = datetime.combine(hoy + timedelta(days=1), time.min)
    ventas_hoy = (Sale.query
                  .filter(Sale.sale_date >= inicio, Sale.sale_date < fin)
                  .order_by(Sale.sale_date.desc()).all())
    total_hoy = sum(float(s.total_amount or 0) for s in ventas_hoy)
    productos_data = [_info_producto(p) for p in productos]
    ultima_venta_id = request.args.get("imprimir", type=int)

    # Productos mas vendidos de los ultimos 30 dias (accesos rapidos para el cajero)
    frecuentes = []
    try:
        desde = datetime.now() - timedelta(days=30)
        filas = (
            db.session.query(SaleDetail.product_id, func.sum(SaleDetail.quantity).label("uds"))
            .join(Sale, SaleDetail.sale_id == Sale.sale_id)
            .filter(Sale.sale_date >= desde)
            .group_by(SaleDetail.product_id)
            .order_by(func.sum(SaleDetail.quantity).desc())
            .limit(12).all()
        )
        por_id = {p["product_id"]: p for p in productos_data}
        frecuentes = [por_id[pid] for pid, _uds in filas if pid in por_id][:8]
    except Exception:
        db.session.rollback()
        frecuentes = []

    return render_template("caja_index.html", productos=productos_data, clientes=clientes,
                           ventas_hoy=ventas_hoy, total_hoy=total_hoy,
                           ultima_venta_id=ultima_venta_id, bodega=_bodega_caja(),
                           iva_pct=iva_porcentaje_actual(), frecuentes=frecuentes)


@caja_bp.route("/recibo/<int:sale_id>")
@login_required
@perm_required("can_view_ventas")
def caja_recibo(sale_id):
    """Recibo de la venta de caja, listo para imprimir."""
    sale = Sale.query.get_or_404(sale_id)
    return render_template("caja_recibo.html", sale=sale)


@caja_bp.route("/api/producto")
@login_required
@perm_required("can_view_ventas")
def caja_api_producto():
    q = request.args.get("q", "").strip()
    if not q:
        return jsonify({"error": "Búsqueda vacía"}), 400

    # Busqueda exacta: codigo de barras, luego SKU, luego id numerico
    producto = Product.query.filter_by(active=True, barcode=q).first()
    if not producto:
        producto = Product.query.filter(db.func.lower(Product.sku) == q.lower()).first()
    if not producto and q.isdigit():
        producto = Product.query.filter_by(active=True, product_id=int(q)).first()

    if not producto:
        return jsonify({"error": "Producto no encontrado"}), 404
    return jsonify(_info_producto(producto))


@caja_bp.route("/barcode/<codigo>")
@login_required
@perm_required("can_view_ventas")
def caja_barcode(codigo):
    """Devuelve la imagen SVG del codigo de barras para mostrarla en <img>."""
    svg = generar_barcode_svg(codigo)
    if not svg:
        abort(404)
    respuesta = Response(svg, mimetype="image/svg+xml")
    respuesta.headers["Cache-Control"] = "public, max-age=86400"
    return respuesta


@caja_bp.route("/registrar", methods=["POST"])
@login_required
@perm_required("can_view_ventas")
def caja_registrar():
    clientes = Customer.query.filter_by(active=True).order_by(Customer.full_name).all()
    productos = _productos_vendibles()
    productos_data = [_info_producto(p) for p in productos]

    product_ids = request.form.getlist("product_id[]")
    quantities = request.form.getlist("quantity[]")
    precios = request.form.getlist("unit_price[]")

    if not product_ids or all(not pid for pid in product_ids):
        flash("Agrega al menos un producto a la venta.", "danger")
        return redirect(url_for("caja.caja_index"))

    line_items, error = _validar_line_items(product_ids, quantities, precios, _bodega_caja(),
                                            validar_stock=not _permite_venta_sin_stock())
    if error:
        flash(error, "danger")
        return redirect(url_for("caja.caja_index"))

    customer_id = request.form.get("customer_id", "").strip()
    payment_type = request.form.get("payment_type", "efectivo")
    if payment_type not in ("efectivo", "credito"):
        payment_type = "efectivo"

    if customer_id == "consumidor_final":
        customer = _cliente_consumidor_final()
    elif customer_id and customer_id.isdigit():
        customer = Customer.query.get(int(customer_id))
    else:
        customer = _cliente_mostrador()

    if payment_type == "credito" and customer.full_name in (NOMBRE_CLIENTE_MOSTRADOR, NOMBRE_CLIENTE_CONSUMIDOR):
        flash("Para una venta a crédito debes seleccionar un cliente registrado.", "danger")
        return redirect(url_for("caja.caja_index"))

    document_type = request.form.get("document_type", "nota_venta_autorizada")
    if document_type not in TIPO_DOCUMENTOS:
        document_type = "nota_venta_autorizada"

    marcar_pagada = request.form.get("marcar_pagada") == "on"
    payment_method = request.form.get("payment_method", "efectivo")
    receipt_number = request.form.get("receipt_number", "").strip() or None

    sale = Sale(
        customer_id=customer.customer_id,
        user_id=current_user.user_id,
        bodega=_bodega_caja(),
        payment_type=payment_type,
        document_type=document_type,
        status="pendiente",
    )
    db.session.add(sale)
    db.session.flush()

    for product, quantity, unit_price in line_items:
        db.session.add(SaleDetail(
            sale_id=sale.sale_id,
            product_id=product.product_id,
            quantity=quantity,
            unit_price=unit_price,
            unit_cost=float(product.cost_price),
        ))
    db.session.flush()

    ok, error = _ejecutar_entrega(sale, marcar_pagada=marcar_pagada,
                                   payment_method=payment_method, receipt_number=receipt_number)
    if not ok:
        db.session.rollback()
        flash(error, "danger")
        return redirect(url_for("caja.caja_index"))

    db.session.commit()
    if marcar_pagada:
        flash(f"Venta de caja #{sale.sale_id} registrada por ${sale.total_amount:.2f}.", "success")
    else:
        flash(f"Venta de caja #{sale.sale_id} registrada (fiada) por ${sale.total_amount:.2f}.", "success")
    _avisar_stock_bajo(sale)
    return redirect(url_for("caja.caja_index", imprimir=sale.sale_id))


@caja_bp.route("/etiquetas")
@login_required
@role_required("administrador")
def caja_etiquetas():
    productos = Product.query.filter_by(active=True).order_by(Product.name).all()
    return render_template(
        "caja_etiquetas.html", productos=productos,
        tamanos=TAMANOS, tamano_default=TAMANO_DEFAULT,
    )


@caja_bp.route("/etiquetas/imprimir")
@login_required
@role_required("administrador")
def caja_etiquetas_imprimir():
    tamano = obtener_tamano(request.args.get("size"))
    mostrar_precio = request.args.get("precio", "1") != "0"
    lista = request.args.get("lista", "contado")
    alto_barras = 8 if tamano["alto"] <= 25 else 12

    items = []
    for item in request.args.get("items", "").split(","):
        item = item.strip()
        if not item or ":" not in item:
            continue
        pid, qty = item.split(":", 1)
        if not pid.isdigit():
            continue
        product = Product.query.get(int(pid))
        if not product:
            continue
        try:
            qty = max(1, min(int(qty), 500))
        except ValueError:
            qty = 1
        codigo = codigo_de(product)
        items.append({
            "product": product,
            "qty": qty,
            "codigo": codigo,
            "precio": precio_de(product, lista),
            "svg": generar_barcode_svg(
                codigo, incluir_texto=False, alto=alto_barras,
                texto_etiqueta=True, quiet_zone=0.9,
            ),
        })
    return render_template(
        "etiquetas_print.html", items=items, tamano=tamano,
        mostrar_precio=mostrar_precio, lista=lista,
        total_etiquetas=sum(i["qty"] for i in items),
        auto=request.args.get("auto", "1") != "0",
    )
