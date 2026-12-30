import json
import math
import os
import re
import unicodedata
import uuid
from datetime import datetime, date, time, timedelta

from flask import (Blueprint, render_template, request, redirect, url_for, flash,
                   current_app, send_file, abort, Response, jsonify)
from flask_login import login_required, current_user
from werkzeug.utils import secure_filename

from app.extensions import db
from app.models import (Supplier, Product, PurchaseInvoice, PurchaseInvoiceDetail,
                        SupplierPayment, InventoryMovement, SupplierOrder,
                        Sale, SaleDetail)
from app.ocr_utils import extract_text, configure_tesseract, OCRNotAvailableError
from app.utils import role_required, fecha_local
from app.audit import registrar
from app.dinero import redondear, parsear_monto, como_float, iguales, a_decimal
from app.etiquetas import TAMANOS, TAMANO_DEFAULT
from app.impuestos import iva_porcentaje_actual

purchases_bp = Blueprint("purchases", __name__, url_prefix="/compras")


@purchases_bp.route("/api/productos")
@login_required
@role_required("administrador")
def api_buscar_productos_compra():
    """Búsqueda de productos para las compras (sin cargar miles de opciones en el HTML)."""
    q = (request.args.get("q") or "").strip()[:100]
    incluir_inactivos = request.args.get("inactivos") == "1"
    try:
        limit = max(1, min(300, int(request.args.get("limit") or 100)))
    except (TypeError, ValueError):
        limit = 100
    query = Product.query
    if not incluir_inactivos:
        query = query.filter(Product.active.is_(True))
    if q:
        for tok in [t for t in q.split() if t][:5]:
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
    if exacto:
        items = [exacto] + [p for p in items if p.product_id != exacto.product_id]
        items = items[:limit]
    salida = []
    for p in items:
        salida.append({
            "product_id": p.product_id,
            "name": p.name,
            "sku": p.sku or "",
            "barcode": p.barcode or "",
            "brand": p.brand or "",
            "category": p.category.name if p.category else "",
            "cost_price": float(p.cost_price or 0),
            "sale_price": float(p.sale_price or 0),
            "price_mayorista": float(p.price_mayorista or 0),
            "stock_local": int(p.current_stock or 0),
            "stock_matriz": int(p.stock_matriz or 0),
            "active": bool(p.active),
        })
    return jsonify({"total": int(total), "items": salida})


def _totales_factura(subtotal, form):
    """
    Calcula IVA y total de una factura de compra.

    - Si el usuario escribe el total impreso en la factura del proveedor, manda
      ese total y el IVA se obtiene por diferencia (asi siempre cuadra).
    - Si no lo escribe, el IVA sale del porcentaje indicado.

    Devuelve (iva_porcentaje, iva, total, ajustado).
    """
    subtotal = redondear(subtotal)
    pct = redondear(parsear_monto(form.get("iva_porcentaje"), 0), 2)
    pct = min(max(pct, redondear(0)), redondear(50))

    total_txt = (form.get("total_factura") or "").strip()
    total_escrito = parsear_monto(total_txt) if total_txt else None

    if total_escrito is not None:
        total = redondear(total_escrito)
        iva = redondear(total - subtotal)
        esperado = redondear(subtotal * pct / 100)
        return pct, iva, total, not iguales(iva, esperado)
    iva = redondear(subtotal * pct / 100)
    return pct, iva, redondear(subtotal + iva), False


def _validar_totales(subtotal, iva, total):
    """Devuelve un mensaje de error o None."""
    if total < subtotal:
        return (f"El total (${total:.2f}) es menor que la suma de las líneas "
                f"(${subtotal:.2f}). Revisa cantidades y costos.")
    if subtotal > 0 and iva > redondear(subtotal):
        return "El IVA no puede ser mayor que el subtotal. Revisa el total de la factura."
    return None



def _allowed_file(filename):
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    return ext in current_app.config["ALLOWED_EXTENSIONS"]


def _normalizar_texto(valor):
    """Quita espacios repetidos y recorta (los OCR suelen traer ruido)."""
    return " ".join((valor or "").split()).strip()


def _clave_nombre(texto):
    """Clave para comparar nombres ignorando mayusculas, tildes y signos."""
    s = unicodedata.normalize("NFKD", _normalizar_texto(texto).lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def _normalizar_codigo(valor):
    """Los OCR a veces meten espacios dentro del código: se eliminan."""
    return re.sub(r"\s+", "", (valor or "").strip())[:50]


def _buscar_producto_existente(descripcion, codigo):
    """
    Busca un producto por código (SKU/código de barras) o por nombre.
    Devuelve el producto o None.
    """
    codigo = _normalizar_codigo(codigo)
    desc = _normalizar_texto(descripcion)[:150]

    if codigo:
        product = Product.query.filter(
            (Product.sku == codigo) | (Product.barcode == codigo)
        ).first()
        if product:
            return product

    if not desc:
        return None

    product = Product.query.filter(db.func.lower(Product.name) == desc.lower()).first()
    if product:
        return product

    # Comparación tolerante: mismo nombre aunque cambien tildes, mayúsculas
    # o signos (ej. "COCA-COLA 500 ML" vs "Coca Cola 500ml").
    clave = _clave_nombre(desc)
    if len(clave) >= 5:
        for pid, nombre in (
            Product.query.filter_by(active=True)
            .with_entities(Product.product_id, Product.name)
            .all()
        ):
            if _clave_nombre(nombre) == clave:
                return Product.query.get(pid)
    return None


def _buscar_o_crear_producto(item, supplier):
    """
    Busca un producto por su código (SKU/código de barras) o por nombre.
    Si no existe, lo crea automáticamente con el costo de la factura y SIN
    precio de venta (queda pendiente para que el usuario lo asigne).
    Devuelve (product, es_nuevo).
    """
    from app.routes.products import _barcode_unico

    desc = _normalizar_texto(item.get("descripcion"))[:150]
    codigo = _normalizar_codigo(item.get("codigo"))
    costo = float(redondear(parsear_monto(item.get("costo"), 0)))

    product = _buscar_producto_existente(desc, codigo)
    if product:
        # Actualiza datos útiles sin tocar el precio de venta ya definido.
        if costo > 0:
            product.cost_price = costo
        if supplier and not product.supplier_id:
            product.supplier_id = supplier.supplier_id
        return product, False

    product = Product(
        name=desc or codigo or "Producto",
        supplier_id=supplier.supplier_id if supplier else None,
        unit_measure="unidad",
        presentacion="unidad",
        cost_price=costo,
        # Precio de venta pendiente: no se inventa margen automáticamente.
        sale_price=0,
        price_credito=0,
        price_mayorista=0,
        current_stock=0,
        stock_matriz=0,
        active=True,
    )
    if codigo and not Product.query.filter_by(sku=codigo).first():
        product.sku = codigo
    db.session.add(product)
    db.session.flush()  # asigna product_id
    if not product.sku:
        product.sku = f"PROD-{product.product_id}"
    if not product.barcode:
        # Si el código del proveedor no choca con otro código de barras, se usa
        # para poder escanear el mismo producto tal como viene de fábrica.
        if codigo and len(codigo) >= 4:
            en_uso = Product.query.filter(
                Product.barcode == codigo, Product.product_id != product.product_id
            ).first()
            product.barcode = codigo if not en_uso else _barcode_unico(product.product_id)
        else:
            product.barcode = _barcode_unico(product.product_id)
    return product, True


def _precio_venta_compra(costo, profit_raw, sale_raw):
    """Calcula el precio de venta (Precio 1) desde el costo y % de ganancia o precio escrito."""
    venta = None
    if str(sale_raw or "").strip():
        venta = parsear_monto(sale_raw)
    pct = None
    try:
        pct = float(str(profit_raw or "").replace(",", "."))
    except (TypeError, ValueError):
        pct = None
    if (venta is None or venta <= 0) and pct is not None and pct > 0 and costo > 0:
        venta = redondear(costo * (1 + pct / 100.0))
    return float(venta) if venta is not None and venta > 0 else None


def _aplicar_precio_venta_compra(product, venta):
    if venta is None or venta <= 0:
        return
    old_sale = float(product.sale_price or 0)
    product.sale_price = como_float(redondear(venta))
    if float(product.price_credito or 0) <= 0 or abs(float(product.price_credito or 0) - old_sale) < 0.005:
        product.price_credito = product.sale_price


def _previsualizar_items(texto):
    """Parsea los items del texto y marca si cada producto ya existe (match)."""
    from app.invoice_parser import parsear_items
    items = []
    for it in parsear_items(texto):
        match = _buscar_producto_existente(it.get("descripcion"), it.get("codigo"))
        it["match_nombre"] = match.name if match else None
        items.append(it)
    return items


def _productos_de_factura(invoice):
    """Productos únicos (sin repetir) incluidos en una factura de compra."""
    vistos = set()
    productos = []
    for detalle in invoice.details:
        product = detalle.product
        if product and product.product_id not in vistos:
            vistos.add(product.product_id)
            productos.append(product)
    return productos


def _productos_precio_pendiente(invoice):
    """Productos de la factura que todavía no tienen precio de venta asignado."""
    return [p for p in _productos_de_factura(invoice) if float(p.sale_price or 0) <= 0]


def _clave_numero_factura(numero):
    """Normaliza el número de factura para comparar (ignora guiones y espacios)."""
    return re.sub(r"[^0-9a-z]", "", (numero or "").lower())


def _factura_duplicada(supplier, invoice_number, excluir_id=None):
    """
    Busca otra compra del mismo proveedor con el mismo número de factura.

    Evita que al importar dos veces la misma factura se duplique el stock.
    Devuelve la factura existente o None.
    """
    clave = _clave_numero_factura(invoice_number)
    if not supplier or not clave:
        return None

    query = PurchaseInvoice.query.filter_by(supplier_id=supplier.supplier_id)
    if excluir_id:
        query = query.filter(PurchaseInvoice.invoice_id != excluir_id)
    for existente in query.all():
        if _clave_numero_factura(existente.invoice_number) == clave:
            return existente
    return None


@purchases_bp.route("/")
@login_required
@role_required("administrador")
def purchases_list():
    invoices = PurchaseInvoice.query.order_by(PurchaseInvoice.created_at.desc()).all()
    return render_template("purchases_list.html", invoices=invoices)


@purchases_bp.route("/nueva", methods=["GET", "POST"])
@login_required
@role_required("administrador")
def purchase_new():
    suppliers = Supplier.query.order_by(Supplier.name).all()
    products = []

    context = {
        "suppliers": suppliers,
        "products": products,
        "ocr_text": "",
        "file_path": "",
        "source_type": "manual",
        "supplier_id": "",
        "invoice_number": "",
        "invoice_date": datetime.now().strftime("%Y-%m-%d"),
        "stage": "upload",
        "iva_pct_inicial": iva_porcentaje_actual(),
    }

    if request.method == "POST":
        action = request.form.get("action")

        # -----------------------------------------------------------
        # PASO 1: subir el archivo (imagen/PDF) y extraer el texto con OCR
        # -----------------------------------------------------------
        if action == "extract":
            context["supplier_id"] = request.form.get("supplier_id", "")
            context["invoice_number"] = request.form.get("invoice_number", "").strip()
            context["invoice_date"] = request.form.get("invoice_date") or context["invoice_date"]
            context["source_type"] = request.form.get("source_type", "manual")

            file = request.files.get("invoice_file")

            if context["source_type"] in ("imagen", "pdf"):
                if not file or file.filename == "":
                    flash("Debes seleccionar un archivo de imagen o PDF.", "danger")
                    return render_template("purchase_form.html", **context)

                if not _allowed_file(file.filename):
                    flash("Formato no permitido. Usa PDF, PNG o JPG.", "danger")
                    return render_template("purchase_form.html", **context)

                filename = secure_filename(file.filename)
                unique_name = f"{uuid.uuid4().hex}_{filename}"
                save_path = os.path.join(current_app.config["UPLOAD_FOLDER"], unique_name)
                os.makedirs(current_app.config["UPLOAD_FOLDER"], exist_ok=True)
                file.save(save_path)

                context["file_path"] = save_path

                try:
                    configure_tesseract(current_app.config["TESSERACT_CMD"])
                    extension = filename.rsplit(".", 1)[-1]
                    texto = extract_text(save_path, extension)
                    context["ocr_text"] = texto or "(No se pudo extraer texto legible de este archivo. Ingresa los productos manualmente abajo.)"
                    flash("Texto extraído correctamente. Revísalo y agrega los productos de la factura abajo.", "success")
                except OCRNotAvailableError as e:
                    context["ocr_text"] = ""
                    flash(str(e), "warning")
                except Exception as e:
                    context["ocr_text"] = ""
                    flash(f"No se pudo procesar el archivo: {e}", "danger")

            # Intentar detectar los productos automaticamente desde el texto
            if context.get("ocr_text") and not context["ocr_text"].startswith("(No se"):
                context["items_prev"] = _previsualizar_items(context["ocr_text"])

            # Si es "manual", simplemente continua al formulario de productos sin OCR
            context["stage"] = "products"
            return render_template("purchase_form.html", **context)

        # -----------------------------------------------------------
        # PASO 2: confirmar productos, cantidades y costos -> guardar compra
        # -----------------------------------------------------------
        elif action == "confirm":
            supplier_id = request.form.get("supplier_id")
            supplier = Supplier.query.get(supplier_id) if supplier_id else None
            invoice_date_str = request.form.get("invoice_date")
            source_type = request.form.get("source_type", "manual")
            file_path = request.form.get("file_path") or None
            ocr_text = request.form.get("ocr_text") or None

            context.update({
                "supplier_id": supplier_id or "",
                "invoice_number": request.form.get("invoice_number", ""),
                "invoice_date": invoice_date_str or context["invoice_date"],
                "source_type": source_type,
                "file_path": file_path or "",
                "ocr_text": ocr_text or "",
                "bodega_destino": request.form.get("bodega_destino", "local"),
                "stage": "products",
            })

            if not supplier:
                flash("Debes seleccionar un proveedor.", "danger")
                return render_template("purchase_form.html", **context)

            product_ids = request.form.getlist("product_id[]")
            nuevos_nombres = request.form.getlist("nuevo_nombre[]")
            quantities = request.form.getlist("quantity[]")
            costs = request.form.getlist("unit_cost[]")
            profits = request.form.getlist("profit_pct[]")
            sale_prices = request.form.getlist("sale_price[]")

            line_items = []
            nuevos_creados = 0
            for idx, (pid, nuevo_nombre, qty, cost) in enumerate(zip(product_ids, nuevos_nombres, quantities, costs)):
                if not pid or not qty or not cost:
                    continue
                try:
                    quantity = int(float(qty))
                except (TypeError, ValueError):
                    continue
                costo = parsear_monto(cost)
                if costo is None:
                    continue
                unit_cost = redondear(costo, 4)

                if pid == "__nuevo__":
                    nombre = _normalizar_texto(nuevo_nombre)[:150]
                    if not nombre:
                        continue
                    product, es_nuevo = _buscar_o_crear_producto(
                        {"descripcion": nombre, "codigo": "", "costo": unit_cost}, supplier
                    )
                    nuevos_creados += int(es_nuevo)
                else:
                    try:
                        product = Product.query.get(int(pid))
                    except (TypeError, ValueError):
                        product = None

                if not product or quantity <= 0 or unit_cost < 0:
                    continue
                venta = _precio_venta_compra(
                    unit_cost,
                    profits[idx] if idx < len(profits) else "",
                    sale_prices[idx] if idx < len(sale_prices) else "",
                )
                _aplicar_precio_venta_compra(product, venta)
                line_items.append((product, quantity, unit_cost))

            if not line_items:
                flash("Debes agregar al menos un producto con cantidad y costo válidos.", "danger")
                return render_template("purchase_form.html", **context)

            # Totales al centavo: cada linea se redondea y el total es la suma
            # exacta de las lineas + IVA (o el total impreso en la factura).
            subtotal = redondear(sum((redondear(unit_cost * quantity) for _, quantity, unit_cost in line_items),
                                     redondear(0)))
            iva_pct, iva, total, ajustado = _totales_factura(subtotal, request.form)
            error_totales = _validar_totales(subtotal, iva, total)
            if error_totales:
                flash(error_totales, "danger")
                return render_template("purchase_form.html", **context)

            try:
                invoice_date = datetime.strptime(invoice_date_str, "%Y-%m-%d").date()
            except (ValueError, TypeError):
                invoice_date = datetime.now().date()

            # Condición de pago: efectivo (contado) o crédito. El vencimiento se
            # calcula según el plazo del proveedor si el usuario no lo especifica.
            # Si el usuario la especifica, se valida que no exceda el plazo permitido.
            payment_type = request.form.get("payment_type", "efectivo")
            if payment_type not in ("efectivo", "credito"):
                payment_type = "efectivo"

            due_date_str = request.form.get("due_date", "").strip()
            due_date = None
            if payment_type == "credito":
                # Días permitidos por el proveedor (0 = contado, en crédito se usa 30 por defecto)
                term_dias = int(supplier.credit_term_days or "0")
                if term_dias == 0:
                    term_dias = 30
                max_due = invoice_date + timedelta(days=term_dias)
                if due_date_str:
                    try:
                        due_date = datetime.strptime(due_date_str, "%Y-%m-%d").date()
                    except ValueError:
                        flash("Fecha de vencimiento inválida.", "danger")
                        return render_template("purchase_form.html", **context)
                    if due_date < invoice_date:
                        flash("La fecha de vencimiento no puede ser anterior a la fecha de la factura.", "danger")
                        return render_template("purchase_form.html", **context)
                    if due_date > max_due:
                        flash(f"La fecha de vencimiento excede el plazo permitido para este proveedor (máx. {term_dias} días → {max_due.strftime('%d/%m/%Y')}).", "danger")
                        return render_template("purchase_form.html", **context)
                else:
                    due_date = max_due

            invoice_number = request.form.get("invoice_number", "").strip() or None
            duplicada = _factura_duplicada(supplier, invoice_number)
            if duplicada:
                flash(
                    f"La factura N° {invoice_number} del proveedor {supplier.name} ya está "
                    f"registrada (compra #{duplicada.invoice_id} del "
                    f"{duplicada.invoice_date.strftime('%d/%m/%Y')}). "
                    "No se volvió a cargar para no duplicar el stock.",
                    "danger",
                )
                return redirect(url_for("purchases.purchase_detail", invoice_id=duplicada.invoice_id))

            invoice = PurchaseInvoice(
                supplier_id=supplier.supplier_id,
                invoice_number=invoice_number,
                invoice_date=invoice_date,
                source_type=source_type,
                file_path=file_path,
                ocr_raw_text=ocr_text,
                registered_by=current_user.user_id,
                payment_type=payment_type,
                due_date=due_date,
                status="pendiente",
                subtotal=subtotal,
                iva_porcentaje=iva_pct,
                iva_amount=iva,
                total_amount=total,
            )
            db.session.add(invoice)
            db.session.flush()

            # Ubicacion destino: "local", "matriz" o "sucursal:<id>"
            from app.stock import es_ubicacion_valida, sumar_stock, etiqueta_ubicacion
            bodega_destino = request.form.get("bodega_destino", "local")
            if not es_ubicacion_valida(bodega_destino):
                bodega_destino = "local"
            invoice.bodega_destino = bodega_destino

            total_amount = total
            for product, quantity, unit_cost in line_items:
                db.session.add(PurchaseInvoiceDetail(
                    invoice_id=invoice.invoice_id,
                    product_id=product.product_id,
                    quantity=quantity,
                    unit_cost=unit_cost,
                ))

                # Actualizar stock (ubicacion elegida) y costo del producto (entrada de mercaderia)
                sumar_stock(product, bodega_destino, quantity)
                product.cost_price = como_float(unit_cost)  # actualiza al costo mas reciente

                db.session.add(InventoryMovement(
                    product_id=product.product_id,
                    movement_type="entrada",
                    quantity=quantity,
                    reference_type="compra",
                    reference_id=invoice.invoice_id,
                    user_id=current_user.user_id,
                    notes=f"Compra #{invoice.invoice_id} -> {etiqueta_ubicacion(bodega_destino)}",
                ))

            # Registrar pago inicial si se indicó (permite dejar como Pendiente de pago o marcar como Pagada)
            registrar_pago = request.form.get("registrar_pago") == "on"
            initial_amount_str = request.form.get("initial_payment_amount", "").strip()
            initial_method = request.form.get("initial_payment_method", "efectivo")
            initial_receipt = request.form.get("initial_receipt_number", "").strip() or None

            if registrar_pago:
                if initial_amount_str:
                    initial_amount = parsear_monto(initial_amount_str)
                    if initial_amount is None or initial_amount <= 0 or initial_amount > total:
                        flash(f"El monto del pago inicial debe estar entre 0.01 y {total:.2f}.", "danger")
                        return render_template("purchase_form.html", **context)
                    initial_amount = redondear(initial_amount)
                else:
                    # Si no se indica monto, se asume pago total (útil para contado pagado)
                    initial_amount = total

                db.session.add(SupplierPayment(
                    invoice_id=invoice.invoice_id,
                    amount=initial_amount,
                    payment_method=initial_method,
                    receipt_number=initial_receipt,
                    registered_by=current_user.user_id,
                ))
                # Estado según si cubre el total: Pendiente si queda saldo, Pagado si cubre todo
                invoice.status = "pagado" if iguales(total, initial_amount) else "pendiente"
            else:
                # Sin pago inicial → queda Pendiente de pago (ideal para plazos 30/60/90 días / 3 meses)
                invoice.status = "pendiente"

            db.session.commit()

            estado_txt = "Pendiente de pago" if invoice.status == "pendiente" else "Pagada"
            flash(f"Factura de compra #{invoice.invoice_id} registrada ({estado_txt}, {payment_type}, vencimiento {due_date.strftime('%d/%m/%Y') if due_date else '—'}). Stock actualizado (bodega {bodega_destino}). Ya puedes imprimir etiquetas con el botón «Etiquetas».", "success")
            registrar("compra_creada", detalle=f"Compra #{invoice.invoice_id} por ${float(invoice.total_amount or 0):.2f}", entidad="compra", entidad_id=invoice.invoice_id)
            pendientes_precio = _productos_precio_pendiente(invoice)
            if pendientes_precio:
                flash(f"{len(pendientes_precio)} producto(s) quedaron SIN precio de venta. Asígnalo ahora.", "warning")
                return redirect(url_for("purchases.purchase_prices", invoice_id=invoice.invoice_id))
            return redirect(url_for("purchases.purchase_detail", invoice_id=invoice.invoice_id))

        # -----------------------------------------------------------
        # PASO 2-bis: IMPORTAR AUTOMATICAMENTE (crear productos nuevos / sumar stock)
        # -----------------------------------------------------------
        elif action == "importar":
            from app.invoice_parser import parsear_items

            supplier_id = request.form.get("supplier_id")
            supplier = Supplier.query.get(supplier_id) if supplier_id else None
            invoice_date_str = request.form.get("invoice_date")
            invoice_number = request.form.get("invoice_number", "").strip() or None
            ocr_text = request.form.get("ocr_text") or ""
            file_path = request.form.get("file_path") or None
            payment_type = request.form.get("payment_type", "efectivo")
            if payment_type not in ("efectivo", "credito"):
                payment_type = "efectivo"
            from app.stock import es_ubicacion_valida, sumar_stock, etiqueta_ubicacion
            bodega_destino = request.form.get("bodega_destino", "local")
            if not es_ubicacion_valida(bodega_destino):
                bodega_destino = "local"

            context.update({
                "supplier_id": supplier_id or "",
                "invoice_number": invoice_number or "",
                "invoice_date": invoice_date_str or context["invoice_date"],
                "source_type": "pdf", "file_path": file_path or "",
                "ocr_text": ocr_text, "bodega_destino": bodega_destino, "stage": "products",
            })

            if not supplier:
                flash("Debes seleccionar un proveedor.", "danger")
                return render_template("purchase_form.html", **context)

            duplicada = _factura_duplicada(supplier, invoice_number)
            if duplicada:
                flash(
                    f"La factura N° {invoice_number} del proveedor {supplier.name} ya está "
                    f"registrada (compra #{duplicada.invoice_id} del "
                    f"{duplicada.invoice_date.strftime('%d/%m/%Y')}). "
                    "No se volvió a importar para no duplicar el stock.",
                    "danger",
                )
                return redirect(url_for("purchases.purchase_detail", invoice_id=duplicada.invoice_id))

            # Si el usuario revisó/editó las líneas, se usan esas; si no, se parsea el texto.
            descs = request.form.getlist("it_desc[]")
            items = []
            if descs:
                codigos = request.form.getlist("it_codigo[]")
                cants = request.form.getlist("it_cant[]")
                costos = request.form.getlist("it_costo[]")
                profits_it = request.form.getlist("it_profit[]")
                precios_it = request.form.getlist("it_precio[]")
                for i, (d, c, q, co) in enumerate(zip(descs, codigos, cants, costos)):
                    d = (d or "").strip()
                    if not d:
                        continue
                    try:
                        q = int(float(q or 0))
                    except (TypeError, ValueError):
                        q = 0
                    costo = parsear_monto(co, 0)
                    if q <= 0:
                        continue
                    items.append({"descripcion": d[:150], "codigo": (c or "").strip()[:50],
                                  "cantidad": q, "costo": redondear(costo),
                                  "profit_pct": profits_it[i] if i < len(profits_it) else "",
                                  "precio_venta": precios_it[i] if i < len(precios_it) else ""})
            else:
                items = parsear_items(ocr_text)

            if not items:
                flash("No se detectaron productos. Revisa el texto de la factura o ingrésalos manualmente.", "danger")
                return render_template("purchase_form.html", **context)

            subtotal = redondear(sum((redondear(parsear_monto(it.get("costo"), 0) * it["cantidad"])
                                      for it in items), redondear(0)))
            iva_pct, iva, total, _ajustado = _totales_factura(subtotal, request.form)
            error_totales = _validar_totales(subtotal, iva, total)
            if error_totales:
                flash(error_totales, "danger")
                return render_template("purchase_form.html", **context)

            try:
                invoice_date = datetime.strptime(invoice_date_str, "%Y-%m-%d").date()
            except (ValueError, TypeError):
                invoice_date = datetime.now().date()

            invoice = PurchaseInvoice(
                supplier_id=supplier.supplier_id, invoice_number=invoice_number,
                invoice_date=invoice_date, source_type="pdf", file_path=file_path,
                ocr_raw_text=ocr_text or None,
                registered_by=current_user.user_id, payment_type=payment_type, status="pendiente",
                bodega_destino=bodega_destino,
                subtotal=subtotal, iva_porcentaje=iva_pct, iva_amount=iva, total_amount=total,
            )
            db.session.add(invoice)
            db.session.flush()

            nuevos = sumados = 0
            nuevos_ids = []
            for it in items:
                product, es_nuevo = _buscar_o_crear_producto(it, supplier)
                if es_nuevo:
                    nuevos += 1
                    nuevos_ids.append(product.product_id)
                else:
                    sumados += 1

                costo = redondear(parsear_monto(it.get("costo"), 0))
                db.session.add(PurchaseInvoiceDetail(
                    invoice_id=invoice.invoice_id, product_id=product.product_id,
                    quantity=it["cantidad"], unit_cost=costo,
                ))
                sumar_stock(product, bodega_destino, it["cantidad"])
                if costo > 0:
                    product.cost_price = como_float(costo)
                venta_item = _precio_venta_compra(costo, it.get("profit_pct"), it.get("precio_venta"))
                _aplicar_precio_venta_compra(product, venta_item)
                db.session.add(InventoryMovement(
                    product_id=product.product_id, movement_type="entrada",
                    quantity=it["cantidad"], reference_type="compra",
                    reference_id=invoice.invoice_id, user_id=current_user.user_id,
                    notes=f"Compra #{invoice.invoice_id} (importada) -> {etiqueta_ubicacion(bodega_destino)}",
                ))

            db.session.commit()
            flash(f"Compra #{invoice.invoice_id} importada: {nuevos} producto(s) NUEVO(S) creado(s) "
                  f"y {sumados} sumado(s) al stock. Total ${total:.2f}.", "success")
            registrar("compra_importada",
                      detalle=f"Compra #{invoice.invoice_id}: {nuevos} nuevos, {sumados} sumados",
                      entidad="compra", entidad_id=invoice.invoice_id)
            pendientes_precio = _productos_precio_pendiente(invoice)
            if pendientes_precio:
                flash(f"{len(pendientes_precio)} producto(s) quedaron SIN precio de venta. "
                      "Asigna ahora el precio al que se venderán.", "warning")
                return redirect(url_for("purchases.purchase_prices", invoice_id=invoice.invoice_id))
            return redirect(url_for("purchases.purchase_detail", invoice_id=invoice.invoice_id))

    return render_template("purchase_form.html", **context)


@purchases_bp.route("/<int:invoice_id>/editar", methods=["GET", "POST"])
@login_required
@role_required("administrador")
def purchase_edit(invoice_id):
    invoice = PurchaseInvoice.query.get_or_404(invoice_id)
    suppliers = Supplier.query.order_by(Supplier.name).all()
    # Activos + productos archivados que ya estan en esta factura (para poder
    # editarla sin romper el historial de compras).
    ids_factura = {d.product_id for d in invoice.details}
    products = []

    # Ubicacion original donde ingreso el stock
    bodega_actual = invoice.bodega_destino or "local"

    if request.method == "POST":
        supplier_id = request.form.get("supplier_id")
        supplier = Supplier.query.get(supplier_id) if supplier_id else None
        invoice_number = request.form.get("invoice_number", "").strip() or None
        invoice_date_str = request.form.get("invoice_date")
        payment_type = request.form.get("payment_type", "efectivo")
        if payment_type not in ("efectivo", "credito"):
            payment_type = "efectivo"
        due_date_str = request.form.get("due_date", "").strip()
        bodega_destino = request.form.get("bodega_destino", bodega_actual)
        from app.stock import es_ubicacion_valida
        if not es_ubicacion_valida(bodega_destino):
            bodega_destino = bodega_actual

        if not supplier:
            flash("Debes seleccionar un proveedor.", "danger")
            return render_template("purchase_edit.html", invoice=invoice, suppliers=suppliers, products=products, bodega_actual=bodega_destino)

        try:
            invoice_date = datetime.strptime(invoice_date_str, "%Y-%m-%d").date()
        except (ValueError, TypeError):
            flash("Fecha de la factura inválida.", "danger")
            return render_template("purchase_edit.html", invoice=invoice, suppliers=suppliers, products=products, bodega_actual=bodega_destino)

        # Validar fecha de vencimiento dentro del plazo del proveedor
        due_date = None
        if payment_type == "credito":
            term_dias = int(supplier.credit_term_days or "0")
            if term_dias == 0:
                term_dias = 30
            max_due = invoice_date + timedelta(days=term_dias)
            if due_date_str:
                try:
                    due_date = datetime.strptime(due_date_str, "%Y-%m-%d").date()
                except ValueError:
                    flash("Fecha de vencimiento inválida.", "danger")
                    return render_template("purchase_edit.html", invoice=invoice, suppliers=suppliers, products=products, bodega_actual=bodega_destino)
                if due_date < invoice_date:
                    flash("La fecha de vencimiento no puede ser anterior a la fecha de la factura.", "danger")
                    return render_template("purchase_edit.html", invoice=invoice, suppliers=suppliers, products=products, bodega_actual=bodega_destino)
                if due_date > max_due:
                    flash(f"La fecha de vencimiento excede el plazo permitido para este proveedor (máx. {term_dias} días → {max_due.strftime('%d/%m/%Y')}).", "danger")
                    return render_template("purchase_edit.html", invoice=invoice, suppliers=suppliers, products=products, bodega_actual=bodega_destino)
            else:
                due_date = max_due

        duplicada = _factura_duplicada(supplier, invoice_number, excluir_id=invoice.invoice_id)
        if duplicada:
            flash(
                f"Ya existe otra compra del proveedor {supplier.name} con la factura "
                f"N° {invoice_number} (compra #{duplicada.invoice_id}). "
                "Corrige el número para poder guardar.",
                "danger",
            )
            return redirect(url_for("purchases.purchase_edit", invoice_id=invoice.invoice_id))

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
            costo = parsear_monto(cost)
            unit_cost = redondear(costo, 4) if costo is not None else None
            if (not product
                    or (not product.active and product.product_id not in ids_factura)
                    or quantity <= 0 or unit_cost is None or unit_cost < 0):
                continue
            line_items.append((product, quantity, unit_cost))

        if not line_items:
            flash("Debes agregar al menos un producto con cantidad y costo válidos.", "danger")
            return render_template("purchase_edit.html", invoice=invoice, suppliers=suppliers, products=products, bodega_actual=bodega_destino)

        # Revertir el stock anterior (de la ubicacion original) y reiniciar la ubicacion
        from app.stock import restar_stock, sumar_stock, etiqueta_ubicacion
        for detalle in list(invoice.details):
            mv_list = InventoryMovement.query.filter_by(reference_type="compra", reference_id=invoice.invoice_id, product_id=detalle.product_id).all()
            prod = detalle.product
            if prod:
                restar_stock(prod, bodega_actual, detalle.quantity)
            for m in mv_list:
                db.session.delete(m)
            db.session.delete(detalle)
        db.session.flush()

        # Actualizar cabecera
        invoice.supplier_id = supplier.supplier_id
        invoice.invoice_number = invoice_number
        invoice.invoice_date = invoice_date
        invoice.payment_type = payment_type
        invoice.due_date = due_date
        invoice.bodega_destino = bodega_destino

        total_amount = 0
        for product, quantity, unit_cost in line_items:
            db.session.add(PurchaseInvoiceDetail(
                invoice_id=invoice.invoice_id,
                product_id=product.product_id,
                quantity=quantity,
                unit_cost=unit_cost,
            ))
            sumar_stock(product, bodega_destino, quantity)
            product.cost_price = como_float(unit_cost)
            db.session.add(InventoryMovement(
                product_id=product.product_id,
                movement_type="entrada",
                quantity=quantity,
                reference_type="compra",
                reference_id=invoice.invoice_id,
                user_id=current_user.user_id,
                notes=f"Compra #{invoice.invoice_id} -> {etiqueta_ubicacion(bodega_destino)} (editada)",
            ))

        subtotal = redondear(sum((redondear(unit_cost * quantity) for _, quantity, unit_cost in line_items),
                                 redondear(0)))
        if request.form.get("total_factura") or request.form.get("iva_porcentaje"):
            iva_pct, iva, total, _ajustado = _totales_factura(subtotal, request.form)
        else:
            # Sin campos de IVA en el formulario: se conserva el IVA ya registrado.
            iva_pct = redondear(invoice.iva_porcentaje or 0)
            iva = redondear(invoice.iva_amount or 0)
            total = redondear(subtotal + iva)
        error_totales = _validar_totales(subtotal, iva, total)
        if error_totales:
            flash(error_totales, "danger")
            return redirect(url_for("purchases.purchase_edit", invoice_id=invoice.invoice_id))

        invoice.subtotal = subtotal
        invoice.iva_porcentaje = iva_pct
        invoice.iva_amount = iva
        invoice.total_amount = total
        # Actualizar estado según pagos existentes
        saldo = invoice.saldo_pendiente()
        if saldo <= 0 and invoice.total_amount > 0:
            # Si ya estaba pagada o los pagos cubren el nuevo total, mantener pagado
            invoice.status = "pagado" if invoice.payments else "pendiente"
        else:
            invoice.status = "pendiente"

        db.session.commit()
        flash(f"Factura de compra #{invoice.invoice_id} actualizada correctamente.", "success")
        return redirect(url_for("purchases.purchase_detail", invoice_id=invoice.invoice_id))

    return render_template("purchase_edit.html", invoice=invoice, suppliers=suppliers, products=products, bodega_actual=bodega_actual)


@purchases_bp.route("/<int:invoice_id>")
@login_required
@role_required("administrador")
def purchase_detail(invoice_id):
    invoice = PurchaseInvoice.query.get_or_404(invoice_id)
    origen_order = SupplierOrder.query.filter_by(purchase_invoice_id=invoice.invoice_id).first()
    return render_template(
        "purchase_detail.html", invoice=invoice, origen_order=origen_order,
        pendientes_precio=_productos_precio_pendiente(invoice),
    )


@purchases_bp.route("/<int:invoice_id>/etiquetas")
@login_required
@role_required("administrador")
def purchase_labels(invoice_id):
    """Etiquetas de código de barras de lo que entró en la compra."""
    invoice = PurchaseInvoice.query.get_or_404(invoice_id)

    cantidades = {}
    for detalle in invoice.details:
        cantidades[detalle.product_id] = cantidades.get(detalle.product_id, 0) + (detalle.quantity or 0)

    filas = []
    for product_id, cantidad in cantidades.items():
        product = Product.query.get(product_id)
        if product:
            filas.append({"product": product, "cantidad": cantidad})
    filas.sort(key=lambda f: (f["product"].name or "").lower())

    return render_template(
        "purchase_labels.html", invoice=invoice, filas=filas,
        tamanos=TAMANOS, tamano_default=TAMANO_DEFAULT,
    )


@purchases_bp.route("/<int:invoice_id>/precios", methods=["GET", "POST"])
@login_required
@role_required("administrador")
def purchase_prices(invoice_id):
    """
    Asignar el precio de venta a los productos de una factura de compra.

    Los productos nuevos que se crean al importar una factura quedan con
    precio 0 (pendiente). Esta pantalla permite definir el precio de contado,
    crédito y mayorista sin salir de la compra.
    """
    invoice = PurchaseInvoice.query.get_or_404(invoice_id)
    productos = _productos_de_factura(invoice)

    if request.method == "POST":
        guardados = 0
        bajo_costo = []
        for product in productos:
            bruto = request.form.get(f"sale_price_{product.product_id}", "").strip()
            if bruto:
                precio = parsear_monto(bruto)
                if precio is not None and precio >= 0:
                    product.sale_price = como_float(precio)
                    guardados += 1
                    if precio > 0 and precio < a_decimal(product.cost_price or 0):
                        bajo_costo.append(product.name)

            for campo, etiqueta in (("price_credito", "crédito"), ("price_mayorista", "mayorista")):
                valor = request.form.get(f"{campo}_{product.product_id}", "").strip()
                if not valor:
                    continue
                numero = parsear_monto(valor)
                if numero is not None and numero >= 0:
                    setattr(product, campo, como_float(numero))

        db.session.commit()
        registrar("precios_compra_asignados",
                  detalle=f"Compra #{invoice.invoice_id}: {guardados} producto(s) con precio de venta",
                  entidad="compra", entidad_id=invoice.invoice_id)

        pendientes = _productos_precio_pendiente(invoice)
        if pendientes:
            flash(f"Se guardaron {guardados} precio(s). Quedan {len(pendientes)} producto(s) sin precio de venta.", "warning")
            return redirect(url_for("purchases.purchase_prices", invoice_id=invoice.invoice_id))
        if bajo_costo:
            flash("Precio de venta guardado. Ojo: quedó por debajo del costo en: " + ", ".join(bajo_costo[:5]), "warning")
        else:
            flash(f"Precios de venta guardados para {guardados} producto(s).", "success")
        return redirect(url_for("purchases.purchase_detail", invoice_id=invoice.invoice_id))

    return render_template(
        "purchase_prices.html", invoice=invoice, productos=productos,
        pendientes=_productos_precio_pendiente(invoice),
    )


@purchases_bp.route("/<int:invoice_id>/archivo")
@login_required
@role_required("administrador")
def purchase_file(invoice_id):
    invoice = PurchaseInvoice.query.get_or_404(invoice_id)
    if not invoice.file_path or not os.path.isfile(invoice.file_path):
        abort(404)
    return send_file(invoice.file_path)


# =====================================================================
# IMPORTAR FACTURAS DE COMPRA DESDE LOS XML DEL SRI
# =====================================================================

@purchases_bp.route("/importar-sri", methods=["GET", "POST"])
@login_required
@role_required("administrador")
def purchase_sri_import():
    from app import sri_import

    if request.method == "GET":
        return render_template("purchase_sri_import.html")

    archivos = []
    for archivo in request.files.getlist("archivos"):
        if archivo and archivo.filename:
            archivos.append((archivo.filename, archivo.read()))

    if not archivos:
        flash("Selecciona al menos un archivo XML o ZIP del SRI.", "danger")
        return render_template("purchase_sri_import.html")

    facturas, errores, ignorados = sri_import.parsear_archivos(archivos)
    if not facturas:
        return render_template("purchase_sri_import.html", errores=errores, ignorados=ignorados)

    for factura in facturas:
        proveedor = sri_import.buscar_proveedor(factura["ruc"], factura["proveedor"])
        factura["proveedor_id"] = proveedor.supplier_id if proveedor else None
        factura["duplicada"] = sri_import.buscar_duplicada(factura)
        for linea in factura["detalles"]:
            producto = sri_import.buscar_producto(linea["descripcion"], linea["codigo"])
            linea["producto"] = producto.name if producto else None

    token = sri_import.guardar_preview(facturas)
    return render_template(
        "purchase_sri_preview.html", facturas=facturas, token=token,
        errores=errores, ignorados=ignorados,
        total_facturas=len(facturas),
        total_importe=sum(float(f["total"]) for f in facturas),
    )


@purchases_bp.route("/importar-sri/confirmar", methods=["POST"])
@login_required
@role_required("administrador")
def purchase_sri_import_confirm():
    from app import sri_import

    token = request.form.get("token", "")
    datos = sri_import.cargar_preview(token)
    if not datos:
        flash("La vista previa expiró. Vuelve a subir los XML.", "danger")
        return redirect(url_for("purchases.purchase_sri_import"))

    seleccion = set(request.form.getlist("clave"))
    bodega = request.form.get("bodega", "local")

    resultados = []
    for factura in datos:
        if factura["clave"] not in seleccion:
            continue
        try:
            resultado = sri_import.importar_factura(factura, bodega, current_user.user_id)
        except Exception as error:  # noqa: BLE001
            db.session.rollback()
            resultado = {
                "clave": factura["clave"], "numero": factura["numero"],
                "ok": False, "invoice_id": None,
                "mensaje": f"Error al guardar: {error}", "nuevos": 0, "advertencias": [],
            }
        resultados.append(resultado)

    if not resultados:
        flash("No seleccionaste ninguna factura para importar.", "warning")
        return redirect(url_for("purchases.purchase_sri_import"))

    sri_import.borrar_preview(token)
    for res in resultados:
        if res.get("ok"):
            registrar("compra_importada_sri",
                      detalle=f"Compra #{res['invoice_id']} desde XML SRI {res['numero']}",
                      entidad="compra", entidad_id=res["invoice_id"])
    return render_template("purchase_sri_result.html", resultados=resultados)


@purchases_bp.route("/<int:invoice_id>/pago", methods=["POST"])
@login_required
@role_required("administrador")
def purchase_add_payment(invoice_id):
    invoice = PurchaseInvoice.query.get_or_404(invoice_id)

    amount = request.form.get("amount", "").strip()
    method = request.form.get("payment_method", "efectivo")
    receipt = request.form.get("receipt_number", "").strip() or None
    notes = request.form.get("notes", "").strip() or None

    monto = parsear_monto(amount)
    if monto is None or monto <= 0:
        flash("El monto del pago debe ser mayor a cero.", "danger")
        return redirect(url_for("purchases.purchase_detail", invoice_id=invoice.invoice_id))

    amount = redondear(monto)
    saldo = redondear(invoice.saldo_pendiente())
    if amount > saldo:
        flash(f"El pago supera el saldo pendiente (${saldo:.2f}).", "danger")
        return redirect(url_for("purchases.purchase_detail", invoice_id=invoice.invoice_id))

    db.session.add(SupplierPayment(
        invoice_id=invoice.invoice_id,
        amount=amount,
        payment_method=method,
        receipt_number=receipt,
        notes=notes,
        registered_by=current_user.user_id,
    ))

    if iguales(saldo - amount, 0):
        invoice.status = "pagado"
    db.session.commit()

    flash(f"Pago de ${amount:.2f} registrado para la factura #{invoice.invoice_id}.", "success")
    registrar("pago_proveedor", detalle=f"Pago de ${amount:.2f} a factura de compra #{invoice.invoice_id}", entidad="compra", entidad_id=invoice.invoice_id)
    return redirect(url_for("purchases.purchase_detail", invoice_id=invoice.invoice_id))


@purchases_bp.route("/<int:invoice_id>/pago/<int:payment_id>/eliminar", methods=["POST"])
@login_required
@role_required("administrador")
def purchase_delete_payment(invoice_id, payment_id):
    invoice = PurchaseInvoice.query.get_or_404(invoice_id)
    payment = SupplierPayment.query.get_or_404(payment_id)
    if payment.invoice_id != invoice.invoice_id:
        abort(404)
    monto = float(payment.amount)
    db.session.delete(payment)
    db.session.flush()
    # Recalcular estado: pendiente si queda saldo, pagado si se cubre y aún hay pagos
    if redondear(invoice.saldo_pendiente()) <= 0 and invoice.payments:
        invoice.status = "pagado"
    else:
        invoice.status = "pendiente"
    db.session.commit()
    flash(f"Pago de ${monto:.2f} eliminado. Saldo actual: ${invoice.saldo_pendiente():.2f}.", "info")
    registrar("pago_proveedor_eliminado", detalle=f"Pago de ${monto:.2f} eliminado de compra #{invoice.invoice_id}", entidad="compra", entidad_id=invoice.invoice_id)
    return redirect(url_for("purchases.purchase_detail", invoice_id=invoice.invoice_id))


@purchases_bp.route("/<int:invoice_id>/eliminar", methods=["POST"])
@login_required
@role_required("administrador")
def purchase_delete(invoice_id):
    invoice = PurchaseInvoice.query.get_or_404(invoice_id)
    from app.stock import restar_stock
    bodega_destino = invoice.bodega_destino or "local"
    # Revertir stock en la ubicacion original
    for detalle in list(invoice.details):
        prod = detalle.product
        if prod:
            restar_stock(prod, bodega_destino, detalle.quantity)
    for m in InventoryMovement.query.filter_by(reference_type="compra", reference_id=invoice.invoice_id).all():
        db.session.delete(m)
    db.session.delete(invoice)
    db.session.commit()
    flash(f"Factura de compra #{invoice.invoice_id} eliminada. Stock revertido.", "info")
    registrar("compra_eliminada", detalle=f"Compra #{invoice_id} eliminada", entidad="compra", entidad_id=invoice_id)
    return redirect(url_for("purchases.purchases_list"))


@purchases_bp.route("/pagos")
@login_required
@role_required("administrador")
def purchases_payments_list():
    """Vista rápida de todos los pagos a proveedores con filtros + enlace al reporte."""
    supplier_id = request.args.get("supplier_id", "").strip()
    metodo = request.args.get("metodo", "").strip()
    desde = request.args.get("desde", "").strip()
    hasta = request.args.get("hasta", "").strip()

    query = SupplierPayment.query.join(PurchaseInvoice)
    if supplier_id:
        query = query.filter(PurchaseInvoice.supplier_id == int(supplier_id))
    if metodo in ("efectivo", "cheque", "transferencia", "tarjeta", "otro"):
        query = query.filter(SupplierPayment.payment_method == metodo)
    if desde:
        query = query.filter(SupplierPayment.payment_date >= datetime.strptime(desde, "%Y-%m-%d"))
    if hasta:
        query = query.filter(SupplierPayment.payment_date < datetime.strptime(hasta, "%Y-%m-%d").replace(hour=23, minute=59, second=59))

    pagos = query.order_by(SupplierPayment.payment_date.desc()).limit(200).all()
    suppliers = Supplier.query.order_by(Supplier.name).all()
    return render_template("purchases_pagos.html", pagos=pagos, suppliers=suppliers,
                           selected_supplier=supplier_id, selected_metodo=metodo, desde=desde, hasta=hasta)

# =====================================================================
# FACTURA DE COMPRA POR FOTO (IA de vision)
# =====================================================================

def _archivo_valido(filename):
    extension = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    return extension in ("png", "jpg", "jpeg", "webp", "pdf"), extension


def _guardar_foto(archivo):
    filename = secure_filename(archivo.filename or "factura.jpg")
    valido, extension = _archivo_valido(filename)
    if not valido:
        return None, None, "Formato no permitido. Usa JPG, PNG, WEBP o PDF."
    os.makedirs(current_app.config["UPLOAD_FOLDER"], exist_ok=True)
    nombre = f"foto_{uuid.uuid4().hex}_{filename}"
    ruta = os.path.join(current_app.config["UPLOAD_FOLDER"], nombre)
    archivo.save(ruta)
    return ruta, extension, None


def _borrar_archivo(ruta):
    try:
        if ruta and os.path.isfile(ruta):
            os.remove(ruta)
    except OSError:
        pass


def _datos_desde_form():
    """Reconstruye la factura con lo que el usuario editó en la vista previa."""
    items = []
    descripciones = request.form.getlist("item_desc[]")
    codigos = request.form.getlist("item_codigo[]")
    cantidades = request.form.getlist("item_cantidad[]")
    costos = request.form.getlist("item_costo[]")
    descuentos = request.form.getlist("item_descuento[]")
    profits = request.form.getlist("item_profit[]")
    precios = request.form.getlist("item_precio[]")

    for i, (desc, codigo, cantidad, costo) in enumerate(zip(descripciones, codigos, cantidades, costos)):
        desc = (desc or "").strip()
        if not desc:
            continue
        try:
            cant = max(1, int(float(cantidad or 1)))
        except (TypeError, ValueError):
            cant = 1
        valor = parsear_monto(costo) or 0
        desc_pct = 0.0
        if i < len(descuentos) and str(descuentos[i] or "").strip():
            try:
                desc_pct = float(str(descuentos[i]).replace(",", "."))
            except ValueError:
                desc_pct = 0.0
        items.append({
            "codigo": (codigo or "").strip()[:50],
            "descripcion": desc[:150],
            "cantidad": cant,
            "precio_unitario": como_float(valor),
            "total_linea": como_float(redondear(valor * cant)),
            "descuento_pct": round(desc_pct, 2),
            "descuento_monto": como_float(redondear(valor * cant * desc_pct / 100.0)),
            "profit_pct": profits[i] if i < len(profits) else "",
            "precio_venta": precios[i] if i < len(precios) else "",
        })

    subtotal = como_float(redondear(sum(i["total_linea"] for i in items)))
    total = parsear_monto(request.form.get("total"))
    total = como_float(total) if total is not None else 0.0
    iva_pct = parsear_monto(request.form.get("iva_pct"), 0)
    iva_pct = como_float(iva_pct) if iva_pct is not None else 0.0
    if total <= 0:
        total = como_float(redondear(subtotal * (1 + iva_pct / 100)))

    return {
        "proveedor": request.form.get("proveedor", "").strip()[:150],
        "ruc": request.form.get("ruc", "").strip()[:20],
        "numero": request.form.get("numero", "").strip()[:50],
        "fecha": request.form.get("fecha", "").strip(),
        "subtotal": subtotal,
        "iva_pct": iva_pct,
        "iva": como_float(redondear(max(0.0, total - subtotal))),
        "total": total,
        "archivo": request.form.get("archivo", "").strip() or None,
        "items": items,
        "confianza": "media",
        "notas": "",
        "precios_incluyen_iva": False,
    }


@purchases_bp.route("/foto", methods=["GET", "POST"])
@login_required
@role_required("administrador")
def purchase_photo():
    from app import ia_facturas
    from app.audit import registrar as auditar
    from app.models import AuditLog
    from app.utils import fecha_local

    if request.method == "GET":
        return render_template("purchase_photo.html", ia_activa=ia_facturas.disponible(), lectura_local=True)

    archivo = request.files.get("foto")
    if not archivo or not archivo.filename:
        flash("Selecciona o toma una foto de la factura.", "danger")
        return render_template("purchase_photo.html", ia_activa=ia_facturas.disponible(), lectura_local=True)

    if ia_facturas.disponible():
        limite = int(current_app.config.get("AI_LIMITE_FOTOS", 30))
        inicio = datetime.combine(fecha_local(), datetime.min.time())
        usadas = (AuditLog.query
                  .filter(AuditLog.accion == "ia_foto", AuditLog.created_at >= inicio)
                  .count())
        if usadas >= limite:
            flash("Llegaste al límite de lecturas por foto de hoy. Intenta mañana.", "warning")
            return render_template("purchase_photo.html", ia_activa=True, lectura_local=True)

    ruta, extension, error = _guardar_foto(archivo)
    if error:
        flash(error, "danger")
        return render_template("purchase_photo.html", ia_activa=ia_facturas.disponible(), lectura_local=True)

    try:
        datos = ia_facturas.extraer(ruta, extension)
    except ia_facturas.SinIA:
        _borrar_archivo(ruta)
        flash("Falta configurar AI_API_KEY.", "warning")
        return render_template("purchase_photo.html", ia_activa=False, lectura_local=True)
    except ia_facturas.LecturaFallida as fallo:
        _borrar_archivo(ruta)
        flash(str(fallo), "danger")
        return render_template("purchase_photo.html", ia_activa=ia_facturas.disponible(), lectura_local=True)
    except Exception as fallo:  # noqa: BLE001
        _borrar_archivo(ruta)
        current_app.logger.warning("Error leyendo factura por foto: %s", fallo)
        flash("No se pudo leer la factura. Revisa la conexión e inténtalo de nuevo.", "danger")
        return render_template("purchase_photo.html", ia_activa=ia_facturas.disponible(), lectura_local=True)

    # Si la IA avisa que los precios ya incluyen IVA, se convierten a costo sin IVA
    aviso_iva = False
    if datos.get("precios_incluyen_iva") and datos.get("iva_pct", 0) > 0:
        factor = 1 + datos["iva_pct"] / 100
        for item in datos["items"]:
            item["precio_unitario"] = como_float(redondear(item["precio_unitario"] / factor))
            item["total_linea"] = como_float(redondear(item["precio_unitario"] * item["cantidad"]))
        datos["subtotal"] = como_float(redondear(sum(i["total_linea"] for i in datos["items"])))
        aviso_iva = True

    auditar("ia_foto", detalle=f"Lectura de factura por foto ({datos.get('confianza', 'media')})",
            entidad="compra")
    return render_template(
        "purchase_photo_preview.html", datos=datos, archivo=ruta,
        archivo_nombre=os.path.basename(ruta), aviso_iva=aviso_iva,
    )


@purchases_bp.route("/foto/confirmar", methods=["POST"])
@login_required
@role_required("administrador")
def purchase_photo_confirm():
    from app import ia_facturas

    datos = _datos_desde_form()
    bodega = request.form.get("bodega", "local")

    archivo = datos.get("archivo")
    if archivo:
        carpeta = os.path.abspath(current_app.config["UPLOAD_FOLDER"])
        if not os.path.abspath(archivo).startswith(carpeta) or not os.path.isfile(archivo):
            datos["archivo"] = None

    if not datos["items"]:
        flash("Agrega al menos un producto.", "danger")
        return render_template("purchase_photo_preview.html", datos=datos,
                               archivo=datos.get("archivo"), archivo_nombre="",
                               aviso_iva=False)

    try:
        factura = ia_facturas.crear_compra(datos, bodega, current_user.user_id)
    except ValueError as error:
        flash(str(error), "danger")
        return render_template("purchase_photo_preview.html", datos=datos,
                               archivo=datos.get("archivo"), archivo_nombre="",
                               aviso_iva=False)

    registrar("compra_foto_creada",
              detalle=f"Compra #{factura.invoice_id} desde foto de factura",
              entidad="compra", entidad_id=factura.invoice_id)
    flash(f"Compra #{factura.invoice_id} creada desde la foto. Revisa que todo esté correcto "
          f"y luego puedes imprimir etiquetas.", "success")
    return redirect(url_for("purchases.purchase_detail", invoice_id=factura.invoice_id))

# =====================================================================
# FACTURAS RECIBIDAS POR CORREO (IMAP)
# =====================================================================

@purchases_bp.route("/correo")
@login_required
@role_required("administrador")
def purchase_mailbox():
    from app import correo_sri
    from app.models import FacturaRecibida

    pendientes = (FacturaRecibida.query.filter_by(estado="pendiente")
                  .order_by(FacturaRecibida.fecha.desc(), FacturaRecibida.id.desc())
                  .limit(100).all())
    importadas = (FacturaRecibida.query.filter_by(estado="importada")
                  .order_by(FacturaRecibida.importada_at.desc()).limit(10).all())
    ignoradas = (FacturaRecibida.query.filter_by(estado="ignorada")
                 .order_by(FacturaRecibida.created_at.desc()).limit(10).all())
    con_error = (FacturaRecibida.query.filter_by(estado="error")
                 .order_by(FacturaRecibida.created_at.desc()).limit(10).all())
    return render_template(
        "purchase_mailbox.html", pendientes=pendientes, importadas=importadas,
        ignoradas=ignoradas, con_error=con_error,
        configurado=correo_sri.configurado(),
        imap_host=current_app.config.get("IMAP_HOST", ""),
        imap_user=current_app.config.get("IMAP_USER", ""),
        imap_folder=current_app.config.get("IMAP_FOLDER", "INBOX"),
        imap_dias=current_app.config.get("IMAP_DIAS", 30),
    )


@purchases_bp.route("/correo/revisar", methods=["POST"])
@login_required
@role_required("administrador")
def purchase_mailbox_scan():
    from app import correo_sri
    try:
        resumen = correo_sri.escanear()
    except correo_sri.CorreoError as error:
        flash(str(error), "danger")
        return redirect(url_for("purchases.purchase_mailbox"))
    except Exception as error:  # noqa: BLE001
        current_app.logger.warning("Error revisando correo: %s", error)
        flash("No se pudo revisar el correo. Revisa la configuración IMAP.", "danger")
        return redirect(url_for("purchases.purchase_mailbox"))

    registrar("correo_revisado",
              detalle=f"{resumen['nuevos']} nueva(s), {resumen['repetidos']} repetida(s), "
                      f"{resumen['correos']} correo(s)")
    partes = [f"{resumen['correos']} correo(s) revisado(s)",
              f"{resumen['nuevos']} factura(s) nueva(s)",
              f"{resumen['repetidos']} repetida(s)"]
    if resumen["sin_xml"]:
        partes.append(f"{resumen['sin_xml']} sin XML")
    flash(" · ".join(partes) + ".", "success" if resumen["nuevos"] else "info")
    if resumen["errores"]:
        flash("Algunos archivos no se pudieron leer: " + " | ".join(resumen["errores"][:3]), "warning")
    return redirect(url_for("purchases.purchase_mailbox"))


@purchases_bp.route("/correo/<int:recibida_id>")
@login_required
@role_required("administrador")
def purchase_mailbox_detail(recibida_id):
    from app.models import FacturaRecibida
    registro = FacturaRecibida.query.get_or_404(recibida_id)
    try:
        datos = json.loads(registro.datos or "{}")
    except json.JSONDecodeError:
        datos = {}
    return render_template("purchase_mailbox_detail.html", registro=registro, datos=datos)


@purchases_bp.route("/correo/<int:recibida_id>/importar", methods=["POST"])
@login_required
@role_required("administrador")
def purchase_mailbox_import(recibida_id):
    from app import sri_import
    from app.models import FacturaRecibida
    registro = FacturaRecibida.query.get_or_404(recibida_id)
    bodega = request.form.get("bodega", "local")

    try:
        datos = json.loads(registro.datos or "{}")
    except json.JSONDecodeError:
        flash("Los datos de esta factura están dañados.", "danger")
        return redirect(url_for("purchases.purchase_mailbox"))

    resultado = sri_import.importar_factura(datos, bodega, current_user.user_id)
    if resultado["ok"]:
        registro.estado = "importada"
        registro.compra_id = resultado["invoice_id"]
        registro.importada_at = datetime.now()
        db.session.commit()
        registrar("compra_correo_importada",
                  detalle=f"Compra #{resultado['invoice_id']} desde correo ({registro.numero})",
                  entidad="compra", entidad_id=resultado["invoice_id"])
        flash(f"Compra #{resultado['invoice_id']} registrada desde el correo.", "success")
        return redirect(url_for("purchases.purchase_detail", invoice_id=resultado["invoice_id"]))

    registro.estado = "error"
    registro.mensaje = (resultado.get("mensaje") or "No se pudo importar")[:300]
    db.session.commit()
    flash(registro.mensaje, "danger")
    return redirect(url_for("purchases.purchase_mailbox_detail", recibida_id=registro.id))


@purchases_bp.route("/correo/<int:recibida_id>/ignorar", methods=["POST"])
@login_required
@role_required("administrador")
def purchase_mailbox_ignore(recibida_id):
    from app.models import FacturaRecibida
    registro = FacturaRecibida.query.get_or_404(recibida_id)
    registro.estado = "ignorada"
    db.session.commit()
    flash("Factura marcada como ignorada.", "info")
    return redirect(url_for("purchases.purchase_mailbox"))


@purchases_bp.route("/correo/importar-todas", methods=["POST"])
@login_required
@role_required("administrador")
def purchase_mailbox_import_all():
    from app import sri_import
    from app.models import FacturaRecibida
    bodega = request.form.get("bodega", "local")
    pendientes = FacturaRecibida.query.filter_by(estado="pendiente").all()
    importadas = 0
    errores = 0
    for registro in pendientes:
        try:
            datos = json.loads(registro.datos or "{}")
            resultado = sri_import.importar_factura(datos, bodega, current_user.user_id)
        except Exception:  # noqa: BLE001
            db.session.rollback()
            resultado = {"ok": False, "mensaje": "Error al importar"}
        if resultado.get("ok"):
            registro.estado = "importada"
            registro.compra_id = resultado["invoice_id"]
            registro.importada_at = datetime.now()
            importadas += 1
        else:
            registro.estado = "error"
            registro.mensaje = (resultado.get("mensaje") or "No se pudo importar")[:300]
            errores += 1
        db.session.commit()
    flash(f"Se importaron {importadas} factura(s)." + (f" {errores} con error." if errores else ""),
          "success" if importadas else "warning")
    return redirect(url_for("purchases.purchase_mailbox"))


# =====================================================================
# SUGERENCIA DE COMPRAS POR ROTACION
# =====================================================================

def _sugerencias_data():
    dias = max(7, min(int(request.args.get("dias", 30) or 30), 365))
    cobertura = max(0, min(int(request.args.get("cobertura", 15) or 15), 180))
    entrega = max(0, min(int(request.args.get("entrega", 7) or 7), 90))
    supplier_id = request.args.get("supplier_id", "").strip()

    hoy = fecha_local()
    desde = datetime.combine(hoy - timedelta(days=dias - 1), time.min)

    consulta = (db.session.query(SaleDetail.product_id, db.func.sum(SaleDetail.quantity))
                .join(Sale, Sale.sale_id == SaleDetail.sale_id)
                .filter(Sale.sale_date >= desde, Sale.document_type != "proforma")
                .group_by(SaleDetail.product_id))
    if supplier_id.isdigit():
        consulta = consulta.join(Product, Product.product_id == SaleDetail.product_id).filter(
            Product.supplier_id == int(supplier_id))
    ventas = consulta.all()

    filas = []
    for product_id, vendidos in ventas:
        producto = Product.query.get(product_id)
        if not producto or not producto.active:
            continue
        vendidos = int(vendidos or 0)
        if vendidos <= 0:
            continue
        promedio = vendidos / dias
        objetivo = math.ceil(promedio * (cobertura + entrega))
        stock = producto.total_stock()
        sugerido = max(0, objetivo - stock)
        if sugerido <= 0:
            continue
        costo = float(producto.cost_price or 0)
        filas.append({
            "producto": producto,
            "vendidos": vendidos,
            "promedio": round(promedio, 2),
            "stock": stock,
            "sugerido": sugerido,
            "costo_estimado": round(sugerido * costo, 2),
            "critico": stock <= promedio * entrega,
            "sin_ventas": False,
        })
    filas.sort(key=lambda f: (not f["critico"], -f["vendidos"]))

    # Productos sin ventas en el período pero con stock bajo
    con_ventas = {f["producto"].product_id for f in filas}
    sin_rotacion = []
    for producto in Product.query.filter_by(active=True).all():
        if producto.product_id in con_ventas:
            continue
        stock = producto.total_stock()
        minimo = producto.min_stock or 0
        if minimo and stock <= minimo:
            sugerido = max(1, minimo - stock)
            costo = float(producto.cost_price or 0)
            sin_rotacion.append({
                "producto": producto,
                "vendidos": 0,
                "promedio": 0,
                "stock": stock,
                "sugerido": sugerido,
                "costo_estimado": round(sugerido * costo, 2),
                "critico": stock <= 0,
                "sin_ventas": True,
            })
    sin_rotacion.sort(key=lambda f: f["stock"])

    return {
        "filas": filas,
        "sin_rotacion": sin_rotacion[:50],
        "dias": dias, "cobertura": cobertura, "entrega": entrega,
        "supplier_id": supplier_id,
        "suppliers": Supplier.query.order_by(Supplier.name).all(),
        "total_productos": len(filas) + len(sin_rotacion),
        "total_unidades": sum(f["sugerido"] for f in filas) + sum(f["sugerido"] for f in sin_rotacion),
        "costo_total": round(sum(f["costo_estimado"] for f in filas)
                             + sum(f["costo_estimado"] for f in sin_rotacion), 2),
        "agotados": sum(1 for f in filas if f["stock"] <= 0) + sum(1 for f in sin_rotacion if f["stock"] <= 0),
        "desde": (hoy - timedelta(days=dias - 1)).isoformat(),
        "hasta": hoy.isoformat(),
    }


@purchases_bp.route("/sugerencias")
@login_required
@role_required("administrador")
def purchase_suggestions():
    return render_template("purchase_suggestions.html", **_sugerencias_data())


@purchases_bp.route("/sugerencias.csv")
@login_required
@role_required("administrador")
def purchase_suggestions_csv():
    import csv
    import io
    data = _sugerencias_data()
    salida = io.StringIO()
    salida.write("\ufeff")
    writer = csv.writer(salida, delimiter=";")
    writer.writerow(["Producto", "Código", "Proveedor", "Vendidos", "Promedio diario",
                     "Stock", "Sugerido", "Costo estimado", "Crítico"])
    for fila in data["filas"] + data["sin_rotacion"]:
        producto = fila["producto"]
        writer.writerow([
            producto.name, producto.barcode or producto.sku or "",
            producto.supplier.name if producto.supplier else "",
            fila["vendidos"], fila["promedio"], fila["stock"], fila["sugerido"],
            f"{fila['costo_estimado']:.2f}", "Sí" if fila["critico"] else "No",
        ])
    nombre = f"sugerencias_compra_{data['desde']}_{data['hasta']}.csv"
    return Response(salida.getvalue(), mimetype="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f"attachment; filename={nombre}"})
