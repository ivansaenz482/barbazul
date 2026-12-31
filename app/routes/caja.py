from datetime import datetime, date, time, timedelta
import unicodedata
from flask import Blueprint, render_template, request, redirect, url_for, flash, jsonify, Response, abort, current_app
from flask_login import login_required, current_user
from sqlalchemy import func, or_
from app.extensions import db
from app.models import (Product, Customer, Sale, SaleDetail, Branch, Payment, Seller, Employee,
                        MechanicPayment, Category, SriConfig, CajaDia, CompanySetting)
from app.audit import registrar
from app.dinero import redondear, parsear_monto, como_float
from app.routes.sales import _validar_line_items, _ejecutar_entrega, _permite_venta_sin_stock, _avisar_stock_bajo
from app.utils import resolver_ruta_upload, generar_barcode_svg, role_required, perm_required, datos_empresa_desde_sri, datos_color, logo_emisor_url
from app.etiquetas import (TAMANOS, TAMANO_DEFAULT, ESTILOS, ESTILO_DEFAULT,
                           obtener_tamano, obtener_estilo, codigo_de, precio_de,
                           calcular_fuente_nombre, calcular_fuente_codigo, alto_barras_etiqueta, dimensiones_logo)
from app.impuestos import iva_porcentaje_actual

caja_bp = Blueprint("caja", __name__, url_prefix="/caja")

NOMBRE_CLIENTE_MOSTRADOR = "Venta de Mostrador"
NOMBRE_CLIENTE_CONSUMIDOR = "Consumidor Final"
TIPO_DOCUMENTOS = ("factura", "nota_venta_autorizada", "nota_pedido", "proforma")


def _query_productos_vendibles():
    """Query de productos activos que el usuario puede vender (respeta categorias)."""
    query = Product.query.filter_by(active=True)
    if not current_user.is_admin() and current_user.allowed_categories:
        categorias_permitidas = [c.category_id for c in current_user.allowed_categories]
        query = query.filter(Product.category_id.in_(categorias_permitidas))
    return query


def _productos_vendibles():
    """Productos activos que el usuario puede vender (respeta categorias asignadas)."""
    return _query_productos_vendibles().order_by(Product.name).all()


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


def _norm_nombre(texto):
    s = unicodedata.normalize("NFKD", str(texto or "").strip().lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return " ".join(s.split())


def _vendedor_de_caja(user):
    """Vendedor asignado a la caja: el propio usuario; el administrador usa 'Administrador'.

    Si el usuario no tiene un vendedor en el catalogo, se crea con 0% de comision
    para que sus ventas queden identificadas sin elegir entre todos los vendedores.
    """
    if user.is_admin():
        nombre = "Administrador"
    else:
        nombre = (getattr(user, "full_name", None) or getattr(user, "username", None) or "Vendedor").strip()
    objetivo = _norm_nombre(nombre)
    activos = [v for v in Seller.query.order_by(Seller.seller_id).all()
               if v.active and _norm_nombre(v.name) == objetivo]
    if activos:
        return activos[0]
    nuevo = Seller(name=nombre[:150], commission_percent=0, active=True)
    db.session.add(nuevo)
    db.session.commit()
    return nuevo


def _bodega_caja():
    """Ubicacion con la que opera el usuario en la caja."""
    if current_user.ve_todas_bodegas():
        from app.stock import es_ubicacion_valida
        b = request.values.get("bodega", "local")
        return b if es_ubicacion_valida(b) else "local"
    return current_user.bodega or "local"


def _info_producto(product, bodega=None):
    from app.stock import stock_en
    bodega = bodega or _bodega_caja()
    stock = stock_en(product, bodega)
    return {
        "product_id": product.product_id,
        "sku": product.sku or "",
        "barcode": product.barcode or "",
        "name": product.name,
        "brand": product.brand or "",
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
    hoy = date.today()
    caja_hoy = CajaDia.query.filter_by(user_id=current_user.user_id, fecha=hoy).first()
    color_ui_caja = datos_color(caja_hoy.color) if caja_hoy and caja_hoy.color else None
    inicio = datetime.combine(hoy, time.min)
    fin = datetime.combine(hoy + timedelta(days=1), time.min)
    ventas_hoy = (Sale.query
                  .filter(Sale.sale_date >= inicio, Sale.sale_date < fin, Sale.liquidada.is_(True))
                  .order_by(Sale.sale_date.desc()).all())
    total_hoy = sum(float(s.total_amount or 0) for s in ventas_hoy)
    ultima_venta_id = request.args.get("imprimir", type=int)
    venta_guardada_id = request.args.get("venta_guardada", type=int)
    auto_print = request.args.get("auto_print") == "1"
    bodega_actual = _bodega_caja()

    # ---- Edición de una venta existente desde la Caja ----
    editar_venta_id = request.args.get("editar_venta", type=int)
    venta_edicion = None
    if editar_venta_id:
        venta_edit = db.session.get(Sale, editar_venta_id)
        if not venta_edit:
            flash("La venta que quieres editar no existe.", "warning")
            return redirect(url_for("caja.caja_index"))
        if not current_user.can_edit_pedidos():
            flash("No tienes permiso para editar ventas.", "danger")
            return redirect(url_for("sales.sale_detail", sale_id=venta_edit.sale_id))
        if not venta_edit.liquidada or venta_edit.document_type == "proforma":
            flash("Solo puedes editar en Caja ventas ya liquidadas (no proformas ni pedidos sin autorizar).", "warning")
            return redirect(url_for("sales.sale_detail", sale_id=venta_edit.sale_id))
        if venta_edit.sri_status == "autorizada":
            flash("La factura ya está autorizada por el SRI; no se puede modificar desde Caja. Usa una Nota de Crédito.", "danger")
            return redirect(url_for("sales.sale_detail", sale_id=venta_edit.sale_id))
        from app.stock import es_ubicacion_valida
        bodega_edit = venta_edit.bodega or "local"
        if not es_ubicacion_valida(bodega_edit) or (not current_user.ve_todas_bodegas() and bodega_edit != (current_user.bodega or "local")):
            bodega_edit = bodega_actual
        items_edit = []
        for d in venta_edit.details:
            p = d.product
            if not p:
                continue
            info = _info_producto(p, bodega=bodega_edit)
            if venta_edit.liquidada and (venta_edit.bodega or "local") == bodega_edit:
                # El stock actual ya tiene descontada esta venta; sumamos lo que
                # devolverá al editarse para permitir conservar/aumentar cantidades.
                info["current_stock"] = int(info.get("current_stock") or 0) + int(d.quantity or 0)
            info["qty"] = int(d.quantity or 0)
            precio_edit = float(d.unit_price or 0)
            info["price"] = precio_edit
            info["sale_price"] = precio_edit
            info["price_mayorista"] = precio_edit
            items_edit.append(info)
        cliente_edit = venta_edit.customer
        if cliente_edit and cliente_edit.full_name in (NOMBRE_CLIENTE_MOSTRADOR, NOMBRE_CLIENTE_CONSUMIDOR):
            cliente_json = {"customer_id": "consumidor_final", "full_name": cliente_edit.full_name, "cedula": "", "phone": ""}
        elif cliente_edit:
            cliente_json = _cliente_caja_json(cliente_edit)
        else:
            cliente_json = {"customer_id": "consumidor_final", "full_name": "Consumidor Final", "cedula": "", "phone": ""}
        pagado_edit = round(venta_edit.pagado_total(), 2)
        venta_edicion = {
            "sale_id": venta_edit.sale_id,
            "items": items_edit,
            "cliente": cliente_json,
            "document_type": venta_edit.document_type if venta_edit.document_type in ("factura", "nota_venta_autorizada", "nota_pedido") else "nota_venta_autorizada",
            "emisor_id": venta_edit.sri_emisor_id,
            "vendedor_id": venta_edit.vendedor_id,
            "mecanico_id": venta_edit.mecanico_id,
            "mecanico_pago": float(venta_edit.mecanico_pago or 0),
            "total": float(venta_edit.total_amount or 0),
            "pagado": pagado_edit,
            "saldo": round(max(0.0, float(venta_edit.total_amount or 0) - pagado_edit), 2),
            "puede_cobrar": pagado_edit <= 0.009,
            "payment_type": venta_edit.payment_type,
        }
        if current_user.ve_todas_bodegas() and es_ubicacion_valida(venta_edit.bodega or "local"):
            bodega_actual = venta_edit.bodega or "local"

    # Catalogo inicial pequeno; el resto se busca por API (soporta miles de productos)
    query_prod = _query_productos_vendibles()
    total_productos = query_prod.count()
    productos_iniciales = [_info_producto(p) for p in query_prod.order_by(Product.name).limit(96).all()]
    categorias_caja = (
        db.session.query(Category.category_id, Category.name)
        .join(Product, Product.category_id == Category.category_id)
        .filter(Product.active.is_(True))
        .group_by(Category.category_id, Category.name)
        .order_by(Category.name).all()
    )
    if not current_user.is_admin() and current_user.allowed_categories:
        ids_cat = {c.category_id for c in current_user.allowed_categories}
        categorias_caja = [c for c in categorias_caja if c[0] in ids_cat]

    # ---- Totales del dia para comisiones y mecanicos ----
    ids_ventas_hoy = [s.sale_id for s in ventas_hoy]

    # ---- Vendedor de la caja y su comision de hoy ----
    # La Caja es compartida por varios vendedores: al vender/cobrar se elige el vendedor
    # que realiza la venta o el cobro (por defecto aparece el usuario de la caja).
    vendedor_caja = _vendedor_de_caja(current_user)
    puede_elegir_vendedor = True
    if puede_elegir_vendedor:
        vendedores = Seller.query.filter_by(active=True).order_by(Seller.name).all()
        if venta_edicion and venta_edicion.get("vendedor_id"):
            try:
                v_sel = db.session.get(Seller, int(venta_edicion["vendedor_id"]))
            except (TypeError, ValueError):
                v_sel = None
            if v_sel and not any(x.seller_id == v_sel.seller_id for x in vendedores):
                vendedores = [v_sel] + vendedores
        if not any(v.seller_id == vendedor_caja.seller_id for v in vendedores):
            vendedores = [vendedor_caja] + vendedores
    else:
        vendedores = [vendedor_caja]
    filas_comision = []
    ventas_v = [s for s in ventas_hoy if s.vendedor_id == vendedor_caja.seller_id]
    total_v = round(sum(float(s.total_amount or 0) for s in ventas_v), 2)
    pct = float(vendedor_caja.commission_percent or 0)
    filas_comision.append({
        "seller": vendedor_caja, "num": len(ventas_v), "ventas": total_v,
        "pct": pct, "comision": round(total_v * pct / 100.0, 2),
    })
    total_comision = round(sum(f["comision"] for f in filas_comision), 2)
    ventas_sin_vendedor = round(sum(float(s.total_amount or 0) for s in ventas_hoy if not s.vendedor_id), 2)
    sin_vendedor_count = sum(1 for s in ventas_hoy if not s.vendedor_id)

    # ---- Mecanicos: facturado, aporte y pagado de hoy ----
    mecanicos = Employee.query.filter_by(active=True, role="mecanico").order_by(Employee.name).all()
    pagos_mec_hoy = MechanicPayment.query.filter(MechanicPayment.fecha == hoy).all()
    filas_mecanicos = []
    for m in mecanicos:
        ventas_m = [s for s in ventas_hoy if s.mecanico_id == m.employee_id]
        facturado = round(sum(float(s.total_amount or 0) for s in ventas_m), 2)
        aporte = round(sum(float(s.mecanico_pago or 0) for s in ventas_m), 2)
        pagado = round(sum(float(p.amount or 0) for p in pagos_mec_hoy if p.employee_id == m.employee_id), 2)
        filas_mecanicos.append({
            "mecanico": m, "num": len(ventas_m), "facturado": facturado,
            "aporte": aporte, "pagado": pagado, "saldo": round(max(0.0, aporte - pagado), 2),
        })
    total_mec_aporte = round(sum(f["aporte"] for f in filas_mecanicos), 2)
    total_mec_pagado = round(sum(f["pagado"] for f in filas_mecanicos), 2)
    total_mec_saldo = round(max(0.0, total_mec_aporte - total_mec_pagado), 2)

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
        cat_permitidas = None
        if not current_user.is_admin() and current_user.allowed_categories:
            cat_permitidas = {c.category_id for c in current_user.allowed_categories}
        for pid, _uds in filas:
            prod = Product.query.get(pid)
            if not prod or not prod.active:
                continue
            if cat_permitidas is not None and prod.category_id not in cat_permitidas:
                continue
            frecuentes.append(_info_producto(prod))
            if len(frecuentes) >= 8:
                break
    except Exception:
        db.session.rollback()
        frecuentes = []

    return render_template("caja_index.html",
                           productos_iniciales=productos_iniciales, total_productos=total_productos,
                           categorias_caja=categorias_caja,
                           emisores=SriConfig.activos(), color_ui_caja=color_ui_caja,
                           ventas_hoy=ventas_hoy, total_hoy=total_hoy,
                           ultima_venta_id=ultima_venta_id, auto_print=auto_print,
                           venta_guardada=venta_guardada_id, bodega=bodega_actual,
                           venta_edicion=venta_edicion,
                           iva_pct=iva_porcentaje_actual(), frecuentes=frecuentes,
                           vendedores=vendedores, vendedor_caja=vendedor_caja,
                           puede_elegir_vendedor=puede_elegir_vendedor, mecanicos=mecanicos,
                           total_comision=total_comision, ventas_sin_vendedor=ventas_sin_vendedor,
                           sin_vendedor_count=sin_vendedor_count,
                           filas_mecanicos=filas_mecanicos, total_mec_aporte=total_mec_aporte,
                           total_mec_pagado=total_mec_pagado, total_mec_saldo=total_mec_saldo,
                           hoy=hoy.isoformat())


@caja_bp.route("/recibo/<int:sale_id>")
@login_required
@perm_required("can_view_ventas")
def caja_recibo(sale_id):
    """Recibo de la venta de caja, listo para imprimir."""
    sale = Sale.query.get_or_404(sale_id)
    cfg = sale.sri_emisor or SriConfig.actual()
    contexto = {"sale": sale, "emisor_logo_url": logo_emisor_url(cfg)}
    if cfg:
        contexto["empresa"] = datos_empresa_desde_sri(cfg)
    return render_template("caja_recibo.html", **contexto)


@caja_bp.route("/api/productos")
@login_required
@perm_required("can_view_ventas")
def caja_api_productos():
    """Busqueda paginada de productos para la Caja (evita cargar miles en el HTML)."""
    q = request.args.get("q", "").strip()
    categoria = request.args.get("categoria", "").strip()
    try:
        limit = max(1, min(500, int(request.args.get("limit") or 200)))
    except (TypeError, ValueError):
        limit = 200
    query = _query_productos_vendibles()
    if categoria.isdigit():
        query = query.filter(Product.category_id == int(categoria))
    if q:
        tokens = [t for t in q.split() if t][:5]
        for tok in tokens:
            patron = f"%{tok}%"
            query = query.filter(db.or_(
                Product.name.ilike(patron),
                Product.sku.ilike(patron),
                Product.barcode.ilike(patron),
                Product.brand.ilike(patron),
            ))
    total = query.count()
    items = query.order_by(Product.name).limit(limit).all()
    exacto = None
    if q:
        exacto = query.filter(db.func.lower(Product.barcode) == q.lower()).first()
        if not exacto:
            exacto = query.filter(db.func.lower(Product.sku) == q.lower()).first()
        if not exacto and q.isdigit():
            exacto = query.filter(Product.product_id == int(q)).first()
    if exacto:
        items = [exacto] + [p for p in items if p.product_id != exacto.product_id]
        items = items[:limit]
    return jsonify({"total": total, "items": [_info_producto(p) for p in items]})


def _cliente_caja_json(c):
    return {
        "customer_id": c.customer_id,
        "full_name": c.full_name or "",
        "cedula": c.cedula or "",
        "phone": c.phone or "",
        "email": c.email or "",
        "address": c.address or "",
        "price_list": c.price_list or "contado",
        "customer_type": c.customer_type or "efectivo",
    }


@caja_bp.route("/api/clientes")
@login_required
@perm_required("can_view_ventas")
def caja_api_clientes():
    """Busca clientes activos para la Caja (por nombre, cédula, razón social o teléfono)."""
    q = (request.args.get("q") or "").strip()[:80]
    genericos = (NOMBRE_CLIENTE_MOSTRADOR, NOMBRE_CLIENTE_CONSUMIDOR)
    query = Customer.query.filter(Customer.active.is_(True), ~Customer.full_name.in_(genericos))
    if q:
        like = f"%{q.lower()}%"
        query = query.filter(or_(
            func.lower(func.coalesce(Customer.full_name, "")).like(like),
            func.lower(func.coalesce(Customer.cedula, "")).like(like),
            func.lower(func.coalesce(Customer.business_name, "")).like(like),
            func.lower(func.coalesce(Customer.phone, "")).like(like),
        ))
    clientes = query.order_by(Customer.full_name).limit(30).all()
    if q:
        qn = q.lower()
        clientes.sort(key=lambda c: (
            0 if (c.cedula or "").lower() == qn else 1 if (c.full_name or "").lower().startswith(qn) else 2,
            (c.full_name or "").lower()))
    return jsonify({"items": [_cliente_caja_json(c) for c in clientes[:20]]})


@caja_bp.route("/api/clientes/crear", methods=["POST"])
@login_required
@perm_required("can_view_ventas")
def caja_api_cliente_crear():
    """Crea un cliente rápido desde la Caja y lo devuelve para continuar la venta."""
    data = request.get_json(silent=True) or request.form
    full_name = " ".join(str(data.get("full_name") or "").split())[:150]
    if not full_name:
        return jsonify({"error": "El nombre del cliente es obligatorio."}), 400
    if full_name.lower() in (NOMBRE_CLIENTE_MOSTRADOR.lower(), NOMBRE_CLIENTE_CONSUMIDOR.lower()):
        return jsonify({"error": "Ese nombre está reservado. Escribe el nombre real del cliente."}), 400

    cedula = " ".join(str(data.get("cedula") or "").split())[:20] or None
    if cedula:
        existente = Customer.query.filter(func.lower(Customer.cedula) == cedula.lower()).first()
        if existente:
            return jsonify({
                "error": f"Ya existe un cliente con esa identificación: {existente.full_name}. Búscalo y selecciónalo.",
                "existente": _cliente_caja_json(existente),
            }), 409

    email = str(data.get("email") or "").strip()[:100] or None
    if email and "@" not in email:
        return jsonify({"error": "El correo no es válido."}), 400
    telefono = " ".join(str(data.get("phone") or "").split())[:20] or None
    direccion = " ".join(str(data.get("address") or "").split())[:200] or None

    customer = Customer(
        cedula=cedula,
        full_name=full_name,
        phone=telefono,
        email=email,
        address=direccion,
        customer_type="efectivo",
        price_list="contado",
        credit_limit=0,
        credit_term_days="0",
        active=True,
    )
    db.session.add(customer)
    db.session.commit()
    registrar("cliente_creado", detalle=f"Cliente '{full_name}' creado desde Caja",
              entidad="customer", entidad_id=customer.customer_id)
    return jsonify({"ok": True, "customer": _cliente_caja_json(customer)}), 201


@caja_bp.route("/api/producto")
@login_required
@perm_required("can_view_ventas")
def caja_api_producto():
    q = request.args.get("q", "").strip()
    if not q:
        return jsonify({"error": "Búsqueda vacía"}), 400

    # Busqueda exacta: codigo de barras, luego SKU, luego id numerico
    producto = Product.query.filter(Product.active.is_(True), db.func.lower(Product.barcode) == q.lower()).first()
    if not producto:
        producto = Product.query.filter(Product.active.is_(True), db.func.lower(Product.sku) == q.lower()).first()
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
    product_ids = request.form.getlist("product_id[]")
    quantities = request.form.getlist("quantity[]")
    precios = request.form.getlist("unit_price[]")

    editar_raw = (request.form.get("editar_venta_id") or "").strip()
    venta_edit = db.session.get(Sale, int(editar_raw)) if editar_raw.isdigit() else None
    if editar_raw and not venta_edit:
        flash("La venta que quieres editar no existe.", "warning")
        return redirect(url_for("caja.caja_index"))
    if venta_edit:
        if not current_user.can_edit_pedidos():
            flash("No tienes permiso para editar ventas.", "danger")
            return redirect(url_for("sales.sale_detail", sale_id=venta_edit.sale_id))
        if not venta_edit.liquidada or venta_edit.document_type == "proforma":
            flash("Solo puedes editar en Caja ventas ya liquidadas (no proformas).", "warning")
            return redirect(url_for("sales.sale_detail", sale_id=venta_edit.sale_id))
        if venta_edit.sri_status == "autorizada":
            flash("La factura ya está autorizada por el SRI; no se puede modificar desde Caja. Usa una Nota de Crédito.", "danger")
            return redirect(url_for("sales.sale_detail", sale_id=venta_edit.sale_id))

    if not product_ids or all(not pid for pid in product_ids):
        flash("Agrega al menos un producto a la venta.", "danger")
        return redirect(url_for("caja.caja_index", editar_venta=venta_edit.sale_id) if venta_edit else url_for("caja.caja_index"))

    document_type = request.form.get("document_type", "nota_venta_autorizada")
    if document_type not in TIPO_DOCUMENTOS:
        document_type = "nota_venta_autorizada"
    es_proforma = (document_type == "proforma")
    if venta_edit and es_proforma:
        flash("No puedes convertir una venta existente en proforma desde Caja.", "danger")
        return redirect(url_for("caja.caja_index", editar_venta=venta_edit.sale_id))

    bodega_caja = _bodega_caja()
    ids_originales = {d.product_id for d in venta_edit.details} if venta_edit else None
    stock_extra = {}
    pagos_previos = 0.0
    modo_solo_edicion = False
    if venta_edit:
        if (venta_edit.bodega or "local") == bodega_caja:
            for d in venta_edit.details:
                stock_extra[d.product_id] = stock_extra.get(d.product_id, 0) + int(d.quantity or 0)
        pagos_previos = round(venta_edit.pagado_total(), 2)
        modo_solo_edicion = pagos_previos > 0.009

    line_items, error = _validar_line_items(
        product_ids, quantities, precios, bodega_caja,
        validar_stock=(not es_proforma and not _permite_venta_sin_stock()),
        permitir_inactivos=ids_originales,
        stock_extra=stock_extra)
    if error:
        flash(error, "danger")
        return redirect(url_for("caja.caja_index", editar_venta=venta_edit.sale_id) if venta_edit else url_for("caja.caja_index"))

    precios_anteriores = {}
    if venta_edit:
        for d in venta_edit.details:
            precios_anteriores.setdefault(d.product_id, set()).add(round(float(d.unit_price or 0), 2))

    # El precio en Caja no es libre: debe coincidir con PVP 1, PVP 2 o precio crédito definidos en Productos.
    for producto_l, _qty_l, precio_l in line_items:
        permitidos = [
            round(float(v or 0), 2)
            for v in (producto_l.sale_price, producto_l.price_mayorista, producto_l.price_credito)
        ]
        permitidos = [v for v in permitidos if v > 0]
        permitidos.extend(precios_anteriores.get(producto_l.product_id, ()))
        if not any(abs(round(float(precio_l), 2) - p) <= 0.009 for p in permitidos):
            flash(
                f"El precio de '{producto_l.name}' no coincide con PVP 1, PVP 2 ni crédito. "
                "Edita los precios del producto en Productos.",
                "danger",
            )
            return redirect(url_for("caja.caja_index", editar_venta=venta_edit.sale_id) if venta_edit else url_for("caja.caja_index"))

    customer_id = request.form.get("customer_id", "").strip()
    accion_caja = (request.form.get("accion") or "").strip().lower()
    guardar_solo = accion_caja in ("guardar", "guardar_imprimir")
    guardar_imprimir = accion_caja == "guardar_imprimir"
    quiere_imprimir = guardar_imprimir or ((request.form.get("imprimir_opcion", "0") or "0").strip() == "1")
    # En Caja el cobro siempre es de contado, salvo que se pulse "Guardar y pendiente de pago":
    # en ese caso la venta queda pendiente (igual que una venta a credito) para cobrarla despues.
    guardar_pendiente = (accion_caja == "pendiente") and not es_proforma
    payment_type = "credito" if guardar_pendiente else "efectivo"
    if modo_solo_edicion or guardar_solo:
        payment_type = venta_edit.payment_type or "efectivo"

    if customer_id == "consumidor_final":
        customer = _cliente_consumidor_final()
    elif customer_id and customer_id.isdigit():
        customer = Customer.query.get(int(customer_id))
    else:
        customer = _cliente_mostrador()

    if not es_proforma and payment_type == "credito" and customer.full_name in (NOMBRE_CLIENTE_MOSTRADOR, NOMBRE_CLIENTE_CONSUMIDOR):
        flash("Para guardar una venta pendiente de pago debes seleccionar un cliente registrado.", "danger")
        return redirect(url_for("caja.caja_index"))

    # Emisor/RUC con el que se emite la factura (multi-RUC)
    emisor = None
    if document_type == "factura":
        emisor_raw = (request.form.get("emisor_id") or "").strip()
        if emisor_raw.isdigit():
            emisor = SriConfig.query.filter_by(id=int(emisor_raw), activo=True).first()
        if not emisor:
            emisor = SriConfig.actual()

    total_lineas = como_float(sum((redondear(redondear(up) * qty) for _, qty, up in line_items), redondear(0)))
    marcar_pagada = (not es_proforma) and (not guardar_pendiente) and (not modo_solo_edicion) and (not guardar_solo)
    pago_mixto = (not es_proforma) and (not guardar_pendiente) and (not modo_solo_edicion) and (not guardar_solo) and (request.form.get("pago_mixto") == "1" or request.form.get("pago_mixto") == "on")
    payment_method = (request.form.get("payment_method") or "efectivo").strip().lower()
    if payment_method not in ("efectivo", "cheque", "transferencia", "tarjeta", "otro"):
        payment_method = "efectivo"
    card_type = (request.form.get("card_type") or "").strip().lower()
    if payment_method != "tarjeta" or card_type not in ("debito", "credito"):
        card_type = None
    transfer_bank = (request.form.get("transfer_bank") or "").strip().lower()
    if payment_method != "transferencia" or transfer_bank not in ("guayaquil", "pichincha", "deuna"):
        transfer_bank = None
    es_mixto = bool(pago_mixto and not es_proforma and not guardar_pendiente and not modo_solo_edicion and not guardar_solo)
    pagos_detalle = None
    if es_mixto:
        def _monto_mix(campo):
            m = parsear_monto(request.form.get(campo))
            return como_float(redondear(m or 0)) if (m is not None and m > 0) else 0.0
        mix_ef = _monto_mix("mix_efectivo")
        mix_tr = _monto_mix("mix_transferencia")
        mix_tj = _monto_mix("mix_tarjeta")
        mix_banco = (request.form.get("mix_transfer_bank") or "").strip().lower()
        mix_tarjeta = (request.form.get("mix_card_type") or "").strip().lower()
        if mix_tr > 0 and mix_banco not in ("guayaquil", "pichincha", "deuna"):
            flash("Elige el banco de la transferencia del pago mixto (Guayaquil, Pichincha o DeUna).", "danger")
            return redirect(url_for("caja.caja_index"))
        if mix_tj > 0 and mix_tarjeta not in ("debito", "credito"):
            flash("Elige si la tarjeta del pago mixto es de d?bito o de cr?dito.", "danger")
            return redirect(url_for("caja.caja_index"))
        pagos_mixtos = []
        if mix_ef > 0:
            pagos_mixtos.append({"amount": mix_ef, "payment_method": "efectivo", "card_type": None, "transfer_bank": None})
        if mix_tr > 0:
            pagos_mixtos.append({"amount": mix_tr, "payment_method": "transferencia", "card_type": None, "transfer_bank": mix_banco})
        if mix_tj > 0:
            pagos_mixtos.append({"amount": mix_tj, "payment_method": "tarjeta", "card_type": mix_tarjeta, "transfer_bank": None})
        if not pagos_mixtos:
            flash("Agrega al menos un monto en el pago mixto (efectivo, transferencia o tarjeta).", "danger")
            return redirect(url_for("caja.caja_index"))
        suma_mixta = como_float(redondear(sum(p["amount"] for p in pagos_mixtos)))
        if abs(round(suma_mixta - total_lineas, 2)) > 0.009:
            flash(
                f"El pago mixto suma ${suma_mixta:.2f} y la venta es ${total_lineas:.2f}. "
                "Ajusta los montos para que coincidan.",
                "danger",
            )
            return redirect(url_for("caja.caja_index"))
        pagos_detalle = pagos_mixtos
        payment_method = pagos_mixtos[0]["payment_method"]
        card_type = pagos_mixtos[0]["card_type"]
        transfer_bank = pagos_mixtos[0]["transfer_bank"]
    elif not es_proforma and not guardar_pendiente and not modo_solo_edicion and not guardar_solo and payment_method == "transferencia":
        transferencias = []
        bancos = request.form.getlist("transf_banco[]")
        montos = request.form.getlist("transf_monto[]")
        for banco_raw, monto_raw in zip(bancos, montos):
            banco = (banco_raw or "").strip().lower()
            texto_monto = (monto_raw or "").strip()
            monto = parsear_monto(texto_monto) if texto_monto else None
            if not banco and (monto is None or monto <= 0):
                continue
            if banco not in ("guayaquil", "pichincha", "deuna"):
                flash("Elige el banco de cada transferencia (Guayaquil, Pichincha o DeUna).", "danger")
                return redirect(url_for("caja.caja_index"))
            if monto is None or monto <= 0:
                flash("Escribe el monto de cada transferencia.", "danger")
                return redirect(url_for("caja.caja_index"))
            transferencias.append({
                "amount": como_float(redondear(monto)),
                "payment_method": "transferencia", "card_type": None, "transfer_bank": banco,
            })
        if not transferencias and transfer_bank:
            # Compatibilidad con formularios antiguos que enviaban un solo banco
            transferencias.append({
                "amount": total_lineas, "payment_method": "transferencia",
                "card_type": None, "transfer_bank": transfer_bank,
            })
        if not transferencias:
            flash("Agrega al menos una transferencia con banco y monto.", "danger")
            return redirect(url_for("caja.caja_index"))
        suma_transf = como_float(redondear(sum(p["amount"] for p in transferencias)))
        if abs(round(suma_transf - total_lineas, 2)) > 0.009:
            flash(
                f"La suma de las transferencias (${suma_transf:.2f}) debe ser igual al total de la venta (${total_lineas:.2f}).",
                "danger",
            )
            return redirect(url_for("caja.caja_index"))
        pagos_detalle = transferencias
        transfer_bank = transferencias[0]["transfer_bank"]
    elif not es_proforma and not guardar_pendiente and not modo_solo_edicion and not guardar_solo and payment_method == "tarjeta" and not card_type:
        flash("Elige si el pago con tarjeta es de d?bito o de cr?dito.", "danger")
        return redirect(url_for("caja.caja_index"))
    receipt_number = request.form.get("receipt_number", "").strip() or None

    # Caja con varios vendedores: se usa el vendedor elegido al emitir/cobrar/editar;
    # si no llega ninguno, queda el vendedor del usuario de caja.
    puede_elegir_vendedor = True
    vendedor = None
    if puede_elegir_vendedor:
        vendedor_raw = (request.form.get("vendedor_id") or "").strip()
        if vendedor_raw.isdigit():
            vendedor = db.session.get(Seller, int(vendedor_raw))
            if vendedor and not vendedor.active and not venta_edit:
                vendedor = None
    if not vendedor:
        vendedor = _vendedor_de_caja(current_user)

    mecanico_raw = (request.form.get("mecanico_id") or "").strip()
    mecanico = None
    if mecanico_raw.isdigit():
        mecanico = Employee.query.filter_by(employee_id=int(mecanico_raw), role="mecanico", active=True).first()

    mec_pago = parsear_monto(request.form.get("mecanico_pago")) if (mecanico and request.form.get("mecanico_pago")) else 0
    mec_pago = como_float(redondear(mec_pago or 0))
    if not mecanico or mec_pago < 0:
        mec_pago = 0.0
    elif mec_pago > total_lineas:
        mec_pago = total_lineas

    if venta_edit:
        from app.routes.sales import _revertir_stock_venta
        sale = venta_edit
        # Devolver stock y limpiar movimientos/detalles anteriores antes de re-aplicar.
        _revertir_stock_venta(sale)
        for det in list(sale.details):
            sale.details.remove(det)
        db.session.flush()
        sale.customer_id = customer.customer_id
        sale.vendedor_id = vendedor.seller_id if vendedor else None
        sale.mecanico_id = mecanico.employee_id if mecanico else None
        sale.mecanico_pago = mec_pago
        if document_type == "factura":
            if not (sale.sri_xml or sale.sri_status == "autorizada"):
                sale.sri_emisor_id = emisor.id if emisor else None
        else:
            sale.sri_emisor_id = None
        sale.bodega = bodega_caja
        sale.payment_type = payment_type
        sale.document_type = document_type
        sale.status = "pendiente"
        for product, quantity, unit_price in line_items:
            sale.details.append(SaleDetail(
                product_id=product.product_id,
                quantity=quantity,
                unit_price=unit_price,
                unit_cost=float(product.cost_price),
            ))
        db.session.flush()
    else:
        sale = Sale(
            customer_id=customer.customer_id,
            user_id=current_user.user_id,
            vendedor_id=vendedor.seller_id if vendedor else None,
            mecanico_id=mecanico.employee_id if mecanico else None,
            mecanico_pago=mec_pago,
            sri_emisor_id=emisor.id if emisor else None,
            bodega=bodega_caja,
            payment_type=payment_type,
            document_type=document_type,
            status="pendiente",
        )
        db.session.add(sale)
        db.session.flush()
        for product, quantity, unit_price in line_items:
            sale.details.append(SaleDetail(
                product_id=product.product_id,
                quantity=quantity,
                unit_price=unit_price,
                unit_cost=float(product.cost_price),
            ))
        db.session.flush()

    if es_proforma:
        # Es una cotizacion: totales de referencia, sin descontar stock ni registrar pago.
        sale.total_amount = como_float(sum((redondear(redondear(up) * qty) for _, qty, up in line_items), redondear(0)))
        sale.total_cost = como_float(sum((redondear(redondear(product.cost_price) * qty) for product, qty, _ in line_items), redondear(0)))
        sale.iva_porcentaje = 0
        sale.liquidada = False
        db.session.commit()
        flash(f"Proforma #{sale.sale_id} guardada. No afecta el inventario; al autorizarla se convertirá en venta real.", "info")
        registrar("venta_creada", detalle=f"Proforma #{sale.sale_id} por ${float(sale.total_amount):.2f}", entidad="venta", entidad_id=sale.sale_id)
        return redirect(url_for("sales.sale_detail", sale_id=sale.sale_id))

    ok, error = _ejecutar_entrega(sale, marcar_pagada=marcar_pagada,
                                   payment_method=payment_method, receipt_number=receipt_number,
                                   card_type=card_type, transfer_bank=transfer_bank,
                                   pagos=pagos_detalle,
                                   sumar_puntos=(venta_edit is None))
    if not ok:
        db.session.rollback()
        flash(error, "danger")
        return redirect(url_for("caja.caja_index", editar_venta=venta_edit.sale_id) if venta_edit else url_for("caja.caja_index"))

    if venta_edit and not modo_solo_edicion and payment_type != "credito":
        sale.due_date = None

    if venta_edit and modo_solo_edicion:
        # La venta ya tenía pagos: conservar pagos, recortar exceso si el nuevo total
        # es menor y recalcular el estado según el saldo.
        monto_total = redondear(sale.total_amount)
        pagado = redondear(sale.pagado_total())
        exceso = redondear(pagado - monto_total)
        if exceso > 0:
            pagos_orden = sorted(
                list(sale.payments),
                key=lambda p: (p.payment_date or datetime.min, p.payment_id or 0),
                reverse=True,
            )
            for pago in pagos_orden:
                if exceso <= 0:
                    break
                disponible = redondear(pago.amount)
                recorte = min(disponible, exceso)
                restante = redondear(disponible - recorte)
                exceso = redondear(exceso - recorte)
                if restante <= 0:
                    db.session.delete(pago)
                else:
                    pago.amount = como_float(restante)
            db.session.flush()
        if sale.payment_type == "credito":
            days = int(sale.customer.credit_term_days) if sale.customer.credit_term_days and sale.customer.credit_term_days != "0" else 30
            sale.due_date = (datetime.now() + timedelta(days=days)).date()
            sale.status = "pagado" if redondear(sale.pagado_total()) >= redondear(sale.total_amount) else "pendiente"
        else:
            sale.due_date = None
            sale.status = "pagado" if redondear(sale.pagado_total()) >= redondear(sale.total_amount) else "pendiente"

    db.session.commit()
    if venta_edit:
        if modo_solo_edicion and guardar_solo:
            flash(f"Venta #{sale.sale_id} actualizada. Pagado ${sale.pagado_total():.2f} de ${sale.total_amount:.2f}.", "success")
        elif modo_solo_edicion:
            flash(f"Venta #{sale.sale_id} actualizada. Pagado ${sale.pagado_total():.2f} de ${sale.total_amount:.2f}.", "success")
        elif guardar_solo:
            flash(f"Venta #{sale.sale_id} actualizada correctamente.", "success")
        elif guardar_pendiente:
            flash(f"Venta #{sale.sale_id} actualizada y pendiente de pago por ${sale.total_amount:.2f}.", "warning")
        else:
            flash(f"Venta #{sale.sale_id} actualizada y cobrada por ${sale.total_amount:.2f}.", "success")
        _avisar_stock_bajo(sale)
        registrar("venta_editada", detalle=f"Venta #{sale.sale_id} editada en Caja por ${float(sale.total_amount):.2f}", entidad="venta", entidad_id=sale.sale_id)
        if quiere_imprimir and not guardar_pendiente:
            # Guardar e imprimir o cobrar e imprimir: mostrar recibo actualizado
            return redirect(url_for("caja.caja_recibo", sale_id=sale.sale_id, volver="venta"))
        return redirect(url_for("sales.sale_detail", sale_id=sale.sale_id))
    if guardar_pendiente:
        flash(f"Venta de caja #{sale.sale_id} guardada y pendiente de pago por ${sale.total_amount:.2f}.", "warning")
        _avisar_stock_bajo(sale)
        # Solo se imprime/consulta recibo cuando se cobra; al guardar pendiente solo se limpia el borrador.
        return redirect(url_for("caja.caja_index", venta_guardada=sale.sale_id))
    if marcar_pagada:
        flash(f"Venta de caja #{sale.sale_id} registrada por ${sale.total_amount:.2f}.", "success")
        _avisar_stock_bajo(sale)
        if quiere_imprimir:
            return redirect(url_for("caja.caja_index", imprimir=sale.sale_id, auto_print=1))
        return redirect(url_for("caja.caja_index", venta_guardada=sale.sale_id))
    flash(f"Venta de caja #{sale.sale_id} registrada (fiada) por ${sale.total_amount:.2f}.", "success")
    _avisar_stock_bajo(sale)
    return redirect(url_for("caja.caja_index", venta_guardada=sale.sale_id))


@caja_bp.route("/etiquetas")
@login_required
@role_required("administrador")
def caja_etiquetas():
    q = request.args.get("q", "").strip()
    page = max(1, request.args.get("page", 1, type=int) or 1)
    query = Product.query.filter_by(active=True)
    if q:
        for tok in q.split()[:5]:
            patron = f"%{tok}%"
            query = query.filter(db.or_(
                Product.name.ilike(patron),
                Product.sku.ilike(patron),
                Product.barcode.ilike(patron),
            ))
    por_pagina = 60
    paginacion = query.order_by(Product.name).paginate(page=page, per_page=por_pagina, error_out=False)
    if paginacion.pages and page > paginacion.pages:
        paginacion = query.order_by(Product.name).paginate(
            page=paginacion.pages, per_page=por_pagina, error_out=False)
    return render_template(
        "caja_etiquetas.html", productos=paginacion.items, paginacion=paginacion, q=q,
        tamanos=TAMANOS, tamano_default=TAMANO_DEFAULT,
        estilos=ESTILOS, estilo_default=ESTILO_DEFAULT,
    )


@caja_bp.route("/etiquetas/imprimir")
@login_required
@role_required("administrador")
def caja_etiquetas_imprimir():
    tamano = obtener_tamano(request.args.get("size"))
    estilo = obtener_estilo(request.args.get("estilo"))
    calibracion = request.args.get("prueba") == "1"
    mostrar_precio = request.args.get("precio", "1") != "0"
    lista = request.args.get("lista", "contado")
    try:
        columnas = int(request.args.get("columnas", "3") or 1)
    except (TypeError, ValueError):
        columnas = 1
    columnas = max(1, min(columnas, 4))
    sep_raw = request.args.get("separacion")
    if sep_raw is None:
        sep_raw = "2" if columnas > 1 else "0"
    try:
        separacion = float(str(sep_raw).replace(",", "."))
    except (TypeError, ValueError):
        separacion = 0.0
    separacion = max(0.0, min(separacion, 10.0))
    if columnas == 1:
        separacion = 0.0
    ancho_total = round(float(tamano["ancho"]) * columnas + separacion * (columnas - 1), 2)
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
                texto_etiqueta=False, quiet_zone=2.5,
            ),
        })
    company = CompanySetting.actual()
    modo_simple = (estilo == "solo_codigo_precio") or (tamano.get("ancho") == 30 and tamano.get("alto") == 30)
    logo_etiqueta_url = None
    if not modo_simple and company and company.etiqueta_logo_activo and company.etiqueta_logo_path:
        if resolver_ruta_upload(company.etiqueta_logo_path, current_app.config["LOGO_FOLDER"]):
            logo_etiqueta_url = url_for("settings.company_logo_etiqueta")
    mostrar_logo = bool((not modo_simple) and logo_etiqueta_url)
    for it in items:
        it["codigo_font_pt"] = calcular_fuente_codigo(it["codigo"], tamano, mostrar_logo, modo_simple)
        if not modo_simple:
            it["nombre_font_pt"] = calcular_fuente_nombre(it["product"].name, tamano, estilo, mostrar_logo)
    if not modo_simple:
        alto_barras = alto_barras_etiqueta(tamano, mostrar_logo)
    etiquetas_flat = []
    for it in items:
        etiquetas_flat.extend([it] * int(it["qty"]))
    return render_template(
        "etiquetas_print.html", items=items, etiquetas=etiquetas_flat, tamano=tamano,
        mostrar_precio=mostrar_precio, lista=lista, estilo=estilo,
        logo_etiqueta_url=logo_etiqueta_url, modo_simple=modo_simple,
        alto_barras=alto_barras,
        calibracion=calibracion,
        columnas=columnas, separacion=separacion, ancho_total=ancho_total,
        total_etiquetas=1 if calibracion else len(etiquetas_flat),
        auto=request.args.get("auto", "1") != "0",
    )
