from datetime import datetime, timedelta
from flask import Blueprint, render_template, request, redirect, url_for, flash
from flask_login import login_required, current_user
from app.extensions import db
from app.models import Product, Customer, Sale, SaleDetail, Payment, InventoryMovement, Seller, SriConfig, User
from app.audit import registrar
from app.utils import role_required, perm_required, datos_empresa_desde_sri, logo_emisor_url
from app.dinero import redondear, parsear_monto, como_float
from app.impuestos import iva_porcentaje_actual

sales_bp = Blueprint("sales", __name__, url_prefix="/ventas")


def _caja_para_pago():
    """Caja que recibe un cobro: la del usuario actual; el admin puede elegir otra caja activa."""
    if current_user.is_admin():
        raw = (request.form.get("caja_user_id") or "").strip()
        if raw.isdigit():
            usuario = db.session.get(User, int(raw))
            if usuario and usuario.active:
                return usuario.user_id
    return current_user.user_id


def _validar_metodo_pago_detalle(metodo, request_form):
    """Valida tipo de tarjeta o banco de transferencia cuando corresponde."""
    metodo = (metodo or "").strip().lower()
    if metodo == "tarjeta" and not _card_type_valido(metodo, request_form.get("card_type")):
        return "Elige si la tarjeta es de débito o de crédito."
    if metodo == "transferencia" and not _transfer_bank_valido(metodo, request_form.get("transfer_bank")):
        return "Elige el banco de la transferencia (Guayaquil, Pichincha o DeUna)."
    return None


def _emisor_desde_formulario():
    """Emisor SRI elegido en el formulario (o el predeterminado si no se indico)."""
    raw = (request.form.get("emisor_id") or "").strip()
    if raw.isdigit():
        emisor = SriConfig.query.filter_by(id=int(raw), activo=True).first()
        if emisor:
            return emisor
    return SriConfig.actual()


def _productos_vendibles(incluir_ids=None):
    """
    Productos activos que el usuario actual puede vender.
    El administrador y los vendedores sin restriccion ven todo.
    Un vendedor con categorias asignadas solo ve esas.

    incluir_ids: productos (aunque esten archivados) que ya pertenecen a una
    venta existente que se esta editando; asi el historial no se rompe.
    """
    incluir = set(incluir_ids or [])
    if current_user.is_admin() or not current_user.allowed_categories:
        categorias_permitidas = None
    else:
        categorias_permitidas = {c.category_id for c in current_user.allowed_categories}

    resultado = []
    for p in Product.query.order_by(Product.name).all():
        if not p.active and p.product_id not in incluir:
            continue
        if (categorias_permitidas is not None
                and p.product_id not in incluir
                and p.category_id not in categorias_permitidas):
            continue
        resultado.append(p)
    return resultado


def _bodega_label(bodega):
    from app.stock import etiqueta_ubicacion
    return etiqueta_ubicacion(bodega)


def _stock_bodega(product, bodega):
    """Stock del producto en la ubicacion indicada (bodega o sucursal)."""
    from app.stock import stock_en
    return stock_en(product, bodega)


def _sumar_stock_bodega(product, bodega, cantidad):
    from app.stock import sumar_stock
    return sumar_stock(product, bodega, cantidad)


def _restar_stock_bodega(product, bodega, cantidad):
    from app.stock import restar_stock
    return restar_stock(product, bodega, cantidad)


def _bodega_formulario():
    """Ubicacion con la que opera el usuario actual. El admin/sin-ubicacion elige; el resto, la suya."""
    if current_user.ve_todas_bodegas():
        from app.stock import es_ubicacion_valida
        b = request.form.get("bodega", "local")
        return b if es_ubicacion_valida(b) else "local"
    return current_user.bodega or "local"


def _permite_venta_sin_stock():
    """Lee la configuracion del negocio: ¿se permite vender sin stock suficiente?"""
    try:
        from app.models import CompanySetting
        company = CompanySetting.actual()
        return bool(company and company.permitir_venta_sin_stock)
    except Exception:
        return False


def _avisar_stock_bajo(sale):
    """Tras vender, avisa de los productos que quedaron agotados o con stock bajo."""
    bodega = sale.bodega or "local"
    agotados = []
    bajos = []
    for detail in sale.details:
        p = detail.product
        if not p:
            continue
        disp = _stock_bodega(p, bodega)
        if disp <= 0:
            agotados.append(p.name)
        elif p.min_stock and disp <= p.min_stock:
            bajos.append(f"{p.name} (quedan {disp})")
    if agotados:
        flash("⛔ AGOTADO: " + ", ".join(agotados) + ". Reponer stock lo antes posible.", "warning")
    if bajos:
        flash("⚠️ Stock bajo: " + ", ".join(bajos) + ".", "warning")


def _validar_line_items(product_ids, quantities, precios, bodega="local",
                        validar_stock=True, permitir_inactivos=None, stock_extra=None):
    """
    Valida stock (de la bodega indicada), permisos de categoria y precio.
    validar_stock=False omite la revision de stock (proformas o venta sin stock).
    permitir_inactivos: ids de productos archivados que ya estaban en la venta
    que se edita (para no romper el historial).
    Devuelve (line_items, error) -- si hay error, line_items es None.
    """
    permitidos_inactivos = set(permitir_inactivos or [])
    line_items = []
    for pid, qty, precio_str in zip(product_ids, quantities, precios):
        if not pid or not qty:
            continue
        product = Product.query.get(int(pid))
        quantity = int(qty)
        if quantity <= 0:
            continue
        if not product or (not product.active and product.product_id not in permitidos_inactivos):
            return None, "Uno de los productos seleccionados ya no está disponible."
        disponible = _stock_bodega(product, bodega)
        if stock_extra:
            disponible += int(stock_extra.get(product.product_id, 0) or 0)
        if validar_stock and quantity > disponible:
            return None, f"Stock insuficiente en {_bodega_label(bodega)} para '{product.name}'. Disponible: {disponible}."
        if not current_user.can_sell_category(product.category_id):
            return None, f"No tienes permiso para vender '{product.name}' (categoría restringida)."

        try:
            unit_price = como_float(parsear_monto(precio_str)) if precio_str else float(product.sale_price)
        except (ValueError, TypeError):
            unit_price = float(product.sale_price)
        unit_price = como_float(unit_price)
        if unit_price < 0:
            return None, f"El precio de '{product.name}' no puede ser negativo."
        if unit_price == 0:
            return None, (f"'{product.name}' todavía no tiene precio de venta. "
                          "Asígnalo en Productos antes de venderlo.")

        line_items.append((product, quantity, unit_price))

    if not line_items:
        return None, "Debes agregar al menos un producto válido a la venta."

    return line_items, None


def _card_type_valido(payment_method, card_type):
    c = (card_type or "").strip().lower()
    if (payment_method or "").strip().lower() == "tarjeta" and c in ("debito", "credito"):
        return c
    return None


def _transfer_bank_valido(payment_method, transfer_bank):
    b = (transfer_bank or "").strip().lower()
    if (payment_method or "").strip().lower() == "transferencia" and b in ("guayaquil", "pichincha", "deuna"):
        return b
    return None


def _ejecutar_entrega(sale, descontar_stock=True, marcar_pagada=True, payment_method="efectivo", receipt_number=None,
                      card_type=None, transfer_bank=None, pagos=None, sumar_puntos=True):
    """
    Descuenta stock, registra movimientos de inventario y, si corresponde,
    marca la venta como pagada de inmediato. Se usa tanto al crear una
    Factura/Nota de Venta directa como al liquidar una Proforma aceptada.

    marcar_pagada: si es False y el pago es en efectivo, la venta queda
    'pendiente' igual que una venta a credito, para poder registrar el
    pago mas tarde (ej. "fio" del dia, o el cliente paga en la semana).
    """
    total_amount = 0
    total_cost = 0
    bodega = sale.bodega or "local"
    permitir_sin_stock = _permite_venta_sin_stock()

    for detail in sale.details:
        product = detail.product

        if descontar_stock and not permitir_sin_stock:
            if detail.quantity > _stock_bodega(product, bodega):
                return False, f"Stock insuficiente en {_bodega_label(bodega)} para '{product.name}'. Disponible: {_stock_bodega(product, bodega)}."

        # Redondear cada linea al centavo: asi el total coincide con el detalle.
        total_amount += como_float(redondear(redondear(detail.unit_price) * detail.quantity))
        total_cost += como_float(redondear(redondear(detail.unit_cost) * detail.quantity))

    if descontar_stock:
        for detail in sale.details:
            product = detail.product
            _restar_stock_bodega(product, bodega, detail.quantity)
            db.session.add(InventoryMovement(
                product_id=product.product_id,
                movement_type="salida",
                quantity=detail.quantity,
                reference_type="venta",
                reference_id=sale.sale_id,
                user_id=current_user.user_id,
                notes=f"Venta #{sale.sale_id} ({sale.document_type_label()}) — {_bodega_label(bodega)}",
            ))

    sale.total_amount = total_amount
    sale.total_cost = total_cost
    sale.iva_porcentaje = iva_porcentaje_actual() if sale.document_type == "factura" else 0

    if sale.payment_type == "credito":
        days = int(sale.customer.credit_term_days) if sale.customer.credit_term_days and sale.customer.credit_term_days != "0" else 30
        sale.due_date = (datetime.now() + timedelta(days=days)).date()
        sale.status = "pendiente"
    elif marcar_pagada:
        sale.status = "pagado"
        if pagos:
            for pago in pagos:
                metodo_p = pago.get("payment_method", "efectivo")
                monto_p = como_float(redondear(pago.get("amount") or 0))
                if monto_p <= 0:
                    continue
                db.session.add(Payment(
                    sale_id=sale.sale_id,
                    amount=monto_p,
                    payment_method=metodo_p,
                    card_type=_card_type_valido(metodo_p, pago.get("card_type")),
                    transfer_bank=_transfer_bank_valido(metodo_p, pago.get("transfer_bank")),
                    receipt_number=receipt_number,
                    registered_by=current_user.user_id,
                    caja_user_id=current_user.user_id,
                ))
        else:
            db.session.add(Payment(
                sale_id=sale.sale_id,
                amount=total_amount,
                payment_method=payment_method,
                card_type=_card_type_valido(payment_method, card_type),
                transfer_bank=_transfer_bank_valido(payment_method, transfer_bank),
                receipt_number=receipt_number,
                registered_by=current_user.user_id,
                caja_user_id=current_user.user_id,
            ))
    else:
        # Efectivo, pero pendiente de cobro (ej. se entrega hoy, se cobra en la semana)
        sale.status = "pendiente"

    sale.liquidada = True
    sale.liquidated_by = current_user.user_id
    sale.liquidated_at = datetime.now()

    # Programa de fidelidad: el cliente gana puntos al completar la venta
    if sumar_puntos:
        try:
            from app.models import CompanySetting
            comp = CompanySetting.actual()
            por = int(comp.puntos_por_dolar) if comp and comp.puntos_por_dolar else 1
            if sale.customer is not None and por > 0 and total_amount > 0:
                sale.customer.points = (sale.customer.points or 0) + int(total_amount * por)
        except Exception:
            pass

    return True, None


@sales_bp.route("/")
@login_required
@perm_required("can_view_ventas")
def sales_list():
    status = request.args.get("status", "").strip()
    doc = request.args.get("doc", "").strip()
    q = request.args.get("q", "").strip()
    query = Sale.query
    if status in ("pendiente", "pagado", "vencido"):
        query = query.filter(Sale.status == status)
    if doc == "proforma":
        query = query.filter(Sale.document_type == "proforma")
    elif doc == "pendientes":
        query = query.filter(Sale.liquidada == False)  # noqa: E712
    elif doc in ("factura", "nota_venta_autorizada", "nota_pedido"):
        query = query.filter(Sale.document_type == doc)
    if q:
        like = f"%{q}%"
        query = query.join(Customer).filter(
            db.or_(
                Customer.full_name.ilike(like),
                db.cast(Sale.sale_id, db.String).ilike(like),
            )
        )
    sales = query.order_by(Sale.sale_date.desc()).all()
    return render_template("sales_list.html", sales=sales, status=status, q=q, doc=doc)


@sales_bp.route("/nueva", methods=["GET", "POST"])
@login_required
@perm_required("can_view_ventas")
def sale_new():
    customers = Customer.query.filter_by(active=True).order_by(Customer.full_name).all()
    products = Product.query.filter_by(active=True).first() is not None
    sellers = Seller.query.filter_by(active=True).order_by(Seller.name).all()
    from app.models import Employee
    mecanicos = Employee.query.filter_by(active=True, role="mecanico").order_by(Employee.name).all()
    emisores = SriConfig.activos()
    bodega = current_user.bodega or "local"

    if request.method == "POST":
        customer_id = request.form.get("customer_id")
        customer = Customer.query.get(customer_id) if customer_id else None

        if not customer:
            flash("Debes seleccionar un cliente.", "danger")
            return render_template("sale_form.html", customers=customers, products=products, sellers=sellers, mecanicos=mecanicos, bodega=bodega, emisores=emisores)

        payment_type = request.form.get("payment_type", "efectivo")
        document_type = request.form.get("document_type", "nota_venta_autorizada")
        if document_type not in ("factura", "nota_venta_autorizada", "nota_pedido", "proforma"):
            document_type = "nota_venta_autorizada"
        marcar_pagada = request.form.get("marcar_pagada") == "on"
        payment_method_inicial = request.form.get("initial_payment_method", "efectivo")
        card_type_inicial = request.form.get("initial_card_type", "") or request.form.get("card_type", "")
        transfer_bank_inicial = request.form.get("initial_transfer_bank", "") or request.form.get("transfer_bank", "")
        receipt_number_inicial = request.form.get("initial_receipt_number", "").strip() or None
        vendedor_id = request.form.get("vendedor_id") or None
        bodega = _bodega_formulario()

        product_ids = request.form.getlist("product_id[]")
        quantities = request.form.getlist("quantity[]")
        precios = request.form.getlist("unit_price[]")

        if not product_ids or all(not pid for pid in product_ids):
            flash("Debes agregar al menos un producto a la venta.", "danger")
            return render_template("sale_form.html", customers=customers, products=products, sellers=sellers, mecanicos=mecanicos, bodega=bodega, emisores=emisores)

        line_items, error = _validar_line_items(product_ids, quantities, precios, bodega,
                                                validar_stock=(document_type != "proforma" and not _permite_venta_sin_stock()))
        if error:
            flash(error, "danger")
            return render_template("sale_form.html", customers=customers, products=products, sellers=sellers, mecanicos=mecanicos, bodega=bodega, emisores=emisores)

        total_lineas = como_float(sum((redondear(unit_price * quantity) for _, quantity, unit_price in line_items),
                                     redondear(0)))
        mec_raw = request.form.get("mecanico_id")
        mecanico = None
        if mec_raw and str(mec_raw).isdigit():
            mecanico = Employee.query.filter_by(employee_id=int(mec_raw), active=True, role="mecanico").first()
        mec_pago = parsear_monto(request.form.get("mecanico_pago")) if (mecanico and request.form.get("mecanico_pago")) else 0
        mec_pago = como_float(redondear(mec_pago or 0))
        if not mecanico or mec_pago < 0:
            mec_pago = 0.0
        elif mec_pago > total_lineas:
            mec_pago = total_lineas

        emisor = _emisor_desde_formulario() if document_type == "factura" else None
        sale = Sale(
            customer_id=customer.customer_id,
            user_id=current_user.user_id,
            vendedor_id=int(vendedor_id) if vendedor_id else None,
            mecanico_id=mecanico.employee_id if mecanico else None,
            mecanico_pago=mec_pago,
            sri_emisor_id=emisor.id if emisor else None,
            bodega=bodega,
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

        if document_type == "proforma":
            # Es solo una cotizacion: se calculan totales de referencia,
            # pero NO se descuenta stock ni se registra pago todavia.
            sale.total_amount = como_float(sum((redondear(unit_price * quantity) for _, quantity, unit_price in line_items),
                                               redondear(0)))
            sale.total_cost = como_float(sum((redondear(redondear(product.cost_price) * quantity) for product, quantity, _ in line_items),
                                             redondear(0)))
            sale.iva_porcentaje = 0
            sale.liquidada = False
            db.session.commit()
            flash(f"Proforma #{sale.sale_id} guardada. No afecta el inventario; al autorizarla se convertirá en venta real.", "info")
            registrar("venta_creada", detalle=f"Proforma #{sale.sale_id} por ${float(sale.total_amount):.2f}", entidad="venta", entidad_id=sale.sale_id)
        else:
            ok, error = _ejecutar_entrega(sale, marcar_pagada=marcar_pagada,
                                           payment_method=payment_method_inicial,
                                           receipt_number=receipt_number_inicial,
                                           card_type=card_type_inicial,
                                           transfer_bank=transfer_bank_inicial)
            if not ok:
                db.session.rollback()
                flash(error, "danger")
                return render_template("sale_form.html", customers=customers, products=products, sellers=sellers, mecanicos=mecanicos, bodega=bodega, emisores=emisores)

            # Canje de puntos de fidelidad (opcional)
            try:
                puntos_canje = int(request.form.get("puntos_canje") or 0)
            except ValueError:
                puntos_canje = 0
            if puntos_canje > 0 and customer and (customer.points or 0) >= puntos_canje:
                from app.models import CompanySetting, Payment
                comp = CompanySetting.actual()
                valor = float(comp.valor_punto) if comp and comp.valor_punto else 0.01
                descuento = min(como_float(redondear(puntos_canje * valor)), float(sale.total_amount))
                if descuento > 0:
                    sale.total_amount = como_float(redondear(float(sale.total_amount) - descuento))
                    customer.points = (customer.points or 0) - puntos_canje
                    if marcar_pagada and sale.payment_type != "credito":
                        pago = Payment.query.filter_by(sale_id=sale.sale_id).first()
                        if pago:
                            pago.amount = sale.total_amount
                    flash(f"Se canjearon {puntos_canje} punto(s): descuento de ${descuento:.2f}.", "success")

            db.session.commit()
            flash(f"{sale.document_type_label()} #{sale.sale_id} registrada correctamente por ${sale.total_amount:.2f}.", "success")
            _avisar_stock_bajo(sale)
            registrar("venta_creada", detalle=f"{sale.document_type_label()} #{sale.sale_id} por ${float(sale.total_amount):.2f}", entidad="venta", entidad_id=sale.sale_id)

        return redirect(url_for("sales.sale_detail", sale_id=sale.sale_id))

    return render_template("sale_form.html", customers=customers, products=products, sellers=sellers, mecanicos=mecanicos, bodega=bodega, emisores=emisores, doc_inicial=request.args.get("document_type", ""))


@sales_bp.route("/<int:sale_id>")
@login_required
@perm_required("can_view_ventas")
def sale_detail(sale_id):
    sale = Sale.query.get_or_404(sale_id)
    cfg = sale.sri_emisor or SriConfig.actual()
    contexto = {"sale": sale, "emisores": SriConfig.activos(),
                "usuarios_caja": User.query.filter_by(active=True).order_by(User.full_name).all(),
                "emisor_logo_url": logo_emisor_url(cfg)}
    if cfg:
        contexto["empresa"] = datos_empresa_desde_sri(cfg)
    return render_template("sale_detail.html", **contexto)


def _revertir_stock_venta(sale):
    """Devuelve el stock de una venta liquidada y borra sus movimientos de inventario."""
    if not sale.liquidada:
        return
    bodega = sale.bodega or "local"
    for detalle in sale.details:
        product = detalle.product
        if product:
            _sumar_stock_bodega(product, bodega, detalle.quantity)
        for mv in InventoryMovement.query.filter_by(
            reference_type="venta", reference_id=sale.sale_id, product_id=detalle.product_id
        ).all():
            db.session.delete(mv)


@sales_bp.route("/<int:sale_id>/editar", methods=["GET", "POST"])
@login_required
@perm_required("can_edit_pedidos")
def sale_edit(sale_id):
    sale = Sale.query.get_or_404(sale_id)
    # Las ventas ya liquidadas se editan desde la Caja (editar + cobrar + reimprimir).
    # Proformas/pedidos sin liquidar o facturas autorizadas siguen usando este formulario.
    if (request.method == "GET" and sale.liquidada
            and sale.document_type != "proforma"
            and sale.sri_status != "autorizada"):
        return redirect(url_for("caja.caja_index", editar_venta=sale.sale_id, bodega=sale.bodega or "local"))
    # Productos que ya estaban en la venta (aunque hoy esten archivados):
    # se permiten para editar sin romper el historial.
    ids_originales = {d.product_id for d in sale.details}
    customers = Customer.query.filter_by(active=True).order_by(Customer.full_name).all()
    products = Product.query.filter(Product.active.is_(True)).first() is not None
    sellers = Seller.query.filter_by(active=True).order_by(Seller.name).all()
    from app.models import Employee
    mecanicos = Employee.query.filter_by(active=True, role="mecanico").order_by(Employee.name).all()
    emisores = SriConfig.activos()
    bodega = sale.bodega or "local"

    if request.method == "POST":
        customer_id = request.form.get("customer_id")
        customer = Customer.query.get(customer_id) if customer_id else None

        if not customer:
            flash("Debes seleccionar un cliente.", "danger")
            return render_template("sale_form.html", sale=sale, customers=customers, products=products, sellers=sellers, mecanicos=mecanicos, bodega=bodega, emisores=emisores)

        payment_type = request.form.get("payment_type", "efectivo")
        document_type = request.form.get("document_type", "nota_venta_autorizada")
        if document_type not in ("factura", "nota_venta_autorizada", "nota_pedido", "proforma"):
            document_type = "nota_venta_autorizada"

        # Si la venta ya estaba liquidada, primero devolvemos su stock y limpiamos
        # los movimientos anteriores para poder re-descontar con los nuevos datos.
        _revertir_stock_venta(sale)
        bodega = _bodega_formulario()

        product_ids = request.form.getlist("product_id[]")
        quantities = request.form.getlist("quantity[]")
        precios = request.form.getlist("unit_price[]")

        line_items, error = _validar_line_items(
            product_ids, quantities, precios, bodega,
            validar_stock=(document_type != "proforma" and not _permite_venta_sin_stock()),
            permitir_inactivos=ids_originales,
        )
        if error:
            db.session.rollback()  # deshace la devolución de stock anterior
            flash(error, "danger")
            return render_template("sale_form.html", sale=sale, customers=customers, products=products, sellers=sellers, mecanicos=mecanicos, bodega=bodega, emisores=emisores)

        # Reemplazar los detalles de la venta
        for detalle in list(sale.details):
            db.session.delete(detalle)

        sale.customer_id = customer.customer_id
        sale.payment_type = payment_type
        sale.document_type = document_type
        sale.iva_porcentaje = iva_porcentaje_actual() if document_type == "factura" else 0
        sale.bodega = bodega
        if document_type == "factura":
            # No cambiar el emisor si la factura ya fue generada/enviada al SRI.
            if not sale.sri_xml and sale.sri_status != "autorizada":
                emisor_edit = _emisor_desde_formulario()
                if emisor_edit:
                    sale.sri_emisor_id = emisor_edit.id
        else:
            sale.sri_emisor_id = None
        vendedor_id = request.form.get("vendedor_id") or None
        sale.vendedor_id = int(vendedor_id) if vendedor_id else None
        _mec = request.form.get("mecanico_id")
        mecanico_edit = None
        if _mec and str(_mec).isdigit():
            mecanico_edit = Employee.query.filter_by(employee_id=int(_mec), active=True, role="mecanico").first()
        sale.mecanico_id = mecanico_edit.employee_id if mecanico_edit else None

        total_amount = 0
        total_cost = 0
        for product, quantity, unit_price in line_items:
            db.session.add(SaleDetail(
                sale_id=sale.sale_id,
                product_id=product.product_id,
                quantity=quantity,
                unit_price=unit_price,
                unit_cost=como_float(product.cost_price),
            ))
            total_amount += como_float(redondear(redondear(unit_price) * quantity))
            total_cost += como_float(redondear(redondear(product.cost_price) * quantity))
            if sale.liquidada:
                _restar_stock_bodega(product, bodega, quantity)
                db.session.add(InventoryMovement(
                    product_id=product.product_id,
                    movement_type="salida",
                    quantity=quantity,
                    reference_type="venta",
                    reference_id=sale.sale_id,
                    user_id=current_user.user_id,
                    notes=f"Venta #{sale.sale_id} ({sale.document_type_label()}) — {_bodega_label(bodega)}",
                ))

        sale.total_amount = total_amount
        sale.total_cost = total_cost
        _mec_pago = parsear_monto(request.form.get("mecanico_pago")) if (mecanico_edit and request.form.get("mecanico_pago")) else 0
        _mec_pago = como_float(redondear(_mec_pago or 0))
        if not mecanico_edit or _mec_pago < 0:
            _mec_pago = 0.0
        elif _mec_pago > total_amount:
            _mec_pago = total_amount
        sale.mecanico_pago = _mec_pago

        # Si el nuevo total es menor que lo ya cobrado, recortar los pagos
        # (empezando por el mas reciente) para no dejar sobrepagos ni descuadrar
        # caja/reportes. Si el nuevo total es mayor, se mantienen y queda saldo.
        if sale.liquidada:
            monto_total = redondear(sale.total_amount)
            pagado = redondear(sale.pagado_total())
            exceso = redondear(pagado - monto_total)
            if exceso > 0:
                pagos = sorted(
                    list(sale.payments),
                    key=lambda p: (p.payment_date or datetime.min, p.payment_id or 0),
                    reverse=True,
                )
                for pago in pagos:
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

        # Recalcular estado de pago según los pagos ya registrados
        if sale.liquidada:
            if sale.payment_type == "credito":
                days = int(sale.customer.credit_term_days) if sale.customer.credit_term_days and sale.customer.credit_term_days != "0" else 30
                sale.due_date = (datetime.now() + timedelta(days=days)).date()
                sale.status = "pendiente"
            else:
                sale.due_date = None
                sale.status = "pagado" if redondear(sale.pagado_total()) >= redondear(sale.total_amount) else "pendiente"
        else:
            sale.due_date = None
            sale.status = "pendiente"

        db.session.commit()
        flash(f"Venta #{sale.sale_id} actualizada correctamente.", "success")
        registrar("venta_editada", detalle=f"Venta #{sale.sale_id} por ${float(sale.total_amount):.2f}", entidad="venta", entidad_id=sale.sale_id)
        return redirect(url_for("sales.sale_detail", sale_id=sale.sale_id))

    return render_template("sale_form.html", sale=sale, customers=customers, products=products, sellers=sellers, mecanicos=mecanicos, bodega=bodega, emisores=emisores)


@sales_bp.route("/<int:sale_id>/eliminar", methods=["POST"])
@login_required
@perm_required("can_edit_pedidos")
def sale_delete(sale_id):
    sale = Sale.query.get_or_404(sale_id)
    _revertir_stock_venta(sale)
    db.session.delete(sale)  # borra tambien detalles y pagos (cascade)
    db.session.commit()
    flash(f"Venta #{sale.sale_id} eliminada correctamente. Stock devuelto a inventario.", "info")
    registrar("venta_eliminada", detalle=f"Venta #{sale_id} eliminada", entidad="venta", entidad_id=sale_id)
    return redirect(url_for("sales.sales_list"))


@sales_bp.route("/<int:sale_id>/liquidar", methods=["POST"])
@login_required
@perm_required("can_edit_pedidos")
def sale_liquidar(sale_id):
    """
    Autoriza una Nota de Pedido o confirma que una Proforma se ejecuto de verdad
    (entrega/venta aceptada). Aqui recien se descuenta el stock y se convierte
    en Nota de Venta Autorizada o Factura.
    """
    sale = Sale.query.get_or_404(sale_id)

    if sale.liquidada:
        flash("Esta venta ya fue liquidada.", "warning")
        return redirect(url_for("sales.sale_detail", sale_id=sale_id))

    final_document_type = request.form.get("document_type", "nota_venta_autorizada")
    if final_document_type not in ("factura", "nota_venta_autorizada"):
        final_document_type = "nota_venta_autorizada"

    final_payment_type = request.form.get("payment_type", sale.payment_type)
    if final_payment_type not in ("efectivo", "credito"):
        final_payment_type = sale.payment_type

    sale.document_type = final_document_type
    sale.payment_type = final_payment_type
    if final_document_type == "factura":
        emisor_liq = _emisor_desde_formulario() or sale.sri_emisor
        if emisor_liq:
            sale.sri_emisor_id = emisor_liq.id
    else:
        sale.sri_emisor_id = None
    marcar_pagada = request.form.get("marcar_pagada") == "on"
    payment_method_inicial = request.form.get("initial_payment_method", "efectivo")
    card_type_inicial = request.form.get("initial_card_type", "") or request.form.get("card_type", "")
    transfer_bank_inicial = request.form.get("initial_transfer_bank", "") or request.form.get("transfer_bank", "")
    receipt_number_inicial = request.form.get("initial_receipt_number", "").strip() or None

    ok, error = _ejecutar_entrega(sale, marcar_pagada=marcar_pagada,
                                   payment_method=payment_method_inicial, receipt_number=receipt_number_inicial,
                                   card_type=card_type_inicial, transfer_bank=transfer_bank_inicial)
    if not ok:
        db.session.rollback()
        flash(error, "danger")
        return redirect(url_for("sales.sale_detail", sale_id=sale_id))

    db.session.commit()
    flash(f"Venta #{sale.sale_id} liquidada correctamente como {sale.document_type_label()}. Stock actualizado.", "success")
    _avisar_stock_bajo(sale)
    return redirect(url_for("sales.sale_detail", sale_id=sale_id))


DIAS_LIMITE_EDICION = 7


def _dentro_de_plazo_edicion(sale):
    """El personal solo puede editar el pago dentro de los primeros dias; el admin siempre puede."""
    if current_user.is_admin():
        return True
    referencia = sale.liquidated_at or sale.sale_date
    return (datetime.now() - referencia).days <= DIAS_LIMITE_EDICION


@sales_bp.route("/<int:sale_id>/estado-pago", methods=["POST"])
@login_required
@perm_required("can_edit_pedidos")
def sale_edit_payment_status(sale_id):
    """
    Permite marcar una venta como Cancelada (pagada completa) de un clic,
    o revertirla a Pendiente si se marcó por error. Respeta el plazo de edicion.
    """
    sale = Sale.query.get_or_404(sale_id)

    if not sale.liquidada:
        flash("Esta proforma todavía no ha sido liquidada.", "warning")
        return redirect(url_for("sales.sale_detail", sale_id=sale_id))

    if not _dentro_de_plazo_edicion(sale):
        flash(f"Ya pasaron más de {DIAS_LIMITE_EDICION} días desde esta venta. "
              f"Solo un administrador puede editar el estado de pago a estas alturas.", "danger")
        return redirect(url_for("sales.sale_detail", sale_id=sale_id))

    nueva_accion = request.form.get("accion")

    if nueva_accion == "marcar_cancelada":
        saldo = sale.saldo_pendiente()
        if saldo > 0:
            metodo_cancelacion = request.form.get("payment_method", "efectivo")
            error_metodo = _validar_metodo_pago_detalle(metodo_cancelacion, request.form)
            if error_metodo:
                flash(error_metodo, "danger")
                return redirect(url_for("sales.sale_detail", sale_id=sale_id))
            db.session.add(Payment(
                sale_id=sale.sale_id,
                amount=saldo,
                payment_method=metodo_cancelacion,
                card_type=_card_type_valido(metodo_cancelacion, request.form.get("card_type")),
                transfer_bank=_transfer_bank_valido(metodo_cancelacion, request.form.get("transfer_bank")),
                receipt_number=request.form.get("receipt_number", "").strip() or None,
                registered_by=current_user.user_id,
                caja_user_id=_caja_para_pago(),
            ))
        sale.status = "pagado"
        db.session.commit()
        flash(f"Venta #{sale.sale_id} marcada como Cancelada.", "success")
        registrar("venta_cancelada", detalle=f"Venta #{sale.sale_id} marcada como Cancelada (saldo ${saldo:.2f})", entidad="venta", entidad_id=sale.sale_id)

    elif nueva_accion == "revertir_pendiente":
        if not current_user.is_admin():
            flash("Solo un administrador puede revertir una venta ya cancelada.", "danger")
            return redirect(url_for("sales.sale_detail", sale_id=sale_id))
        # Elimina los pagos registrados para dejarla en pendiente otra vez
        for p in list(sale.payments):
            db.session.delete(p)
        sale.status = "pendiente"
        db.session.commit()
        flash(f"Venta #{sale.sale_id} revertida a Pendiente.", "info")
        registrar("venta_revertida", detalle=f"Venta #{sale.sale_id} revertida a Pendiente", entidad="venta", entidad_id=sale.sale_id)

    return redirect(url_for("sales.sale_detail", sale_id=sale_id))


@sales_bp.route("/<int:sale_id>/pago", methods=["POST"])
@login_required
@perm_required("can_edit_pedidos")
def sale_add_payment(sale_id):
    sale = Sale.query.get_or_404(sale_id)

    if not sale.liquidada:
        flash("Esta proforma todavía no ha sido liquidada.", "warning")
        return redirect(url_for("sales.sale_detail", sale_id=sale_id))

    if sale.status == "pagado":
        flash("Esta venta ya está cancelada (pagada en su totalidad).", "info")
        return redirect(url_for("sales.sale_detail", sale_id=sale_id))

    if not _dentro_de_plazo_edicion(sale):
        flash(f"Ya pasaron más de {DIAS_LIMITE_EDICION} días desde esta venta. "
              f"Solo un administrador puede editar el pago a estas alturas.", "danger")
        return redirect(url_for("sales.sale_detail", sale_id=sale_id))

    monto = parsear_monto(request.form.get("amount"))
    if monto is None:
        monto = 0
    amount = como_float(monto)
    saldo = redondear(sale.saldo_pendiente())

    if amount <= 0:
        flash("El monto del pago debe ser mayor a cero.", "danger")
        return redirect(url_for("sales.sale_detail", sale_id=sale_id))

    if redondear(amount) > saldo:
        flash(f"El pago (${amount:.2f}) es mayor al saldo pendiente (${saldo:.2f}).", "danger")
        return redirect(url_for("sales.sale_detail", sale_id=sale_id))

    metodo_pago = request.form.get("payment_method", "efectivo")
    error_metodo = _validar_metodo_pago_detalle(metodo_pago, request.form)
    if error_metodo:
        flash(error_metodo, "danger")
        return redirect(url_for("sales.sale_detail", sale_id=sale_id))
    db.session.add(Payment(
        sale_id=sale.sale_id,
        amount=amount,
        payment_method=metodo_pago,
        card_type=_card_type_valido(metodo_pago, request.form.get("card_type")),
        transfer_bank=_transfer_bank_valido(metodo_pago, request.form.get("transfer_bank")),
        receipt_number=request.form.get("receipt_number", "").strip() or None,
        registered_by=current_user.user_id,
        caja_user_id=_caja_para_pago(),
    ))

    nuevo_saldo = redondear(saldo - redondear(amount))
    if nuevo_saldo <= 0:
        sale.status = "pagado"

    db.session.commit()
    flash(f"Pago de ${amount:.2f} registrado correctamente.", "success")
    registrar("pago_venta", detalle=f"Cobro de ${amount:.2f} a venta #{sale.sale_id} ({sale.customer.full_name if sale.customer else ''})", entidad="venta", entidad_id=sale.sale_id)
    return redirect(url_for("sales.sale_detail", sale_id=sale_id))


@sales_bp.route("/liquidacion-diaria")
@login_required
def liquidacion_diaria():
    """
    Liquidacion diaria: muestra las ventas del dia (o de una fecha elegida)
    y los totales facturado, cobrado y pendiente por cobrar.
    """
    fecha_param = request.args.get("fecha")
    try:
        fecha = datetime.strptime(fecha_param, "%Y-%m-%d") if fecha_param else datetime.now()
    except ValueError:
        fecha = datetime.now()

    inicio = fecha.replace(hour=0, minute=0, second=0, microsecond=0)
    fin = inicio + timedelta(days=1)

    ventas_dia = Sale.query.filter(
        Sale.sale_date >= inicio,
        Sale.sale_date < fin,
    ).order_by(Sale.sale_date).all()

    total_dia = sum(s.total_amount or 0 for s in ventas_dia)
    cobrado_dia = sum(s.pagado_total() for s in ventas_dia)
    pendiente_dia = sum(s.saldo_pendiente() for s in ventas_dia)

    return render_template(
        "liquidacion_diaria.html",
        fecha=fecha,
        ventas_dia=ventas_dia,
        total_dia=total_dia,
        cobrado_dia=cobrado_dia,
        pendiente_dia=pendiente_dia,
    )
