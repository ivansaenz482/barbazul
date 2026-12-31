import os
import re
import uuid
from datetime import datetime, date, timedelta
from flask import Blueprint, render_template, request, redirect, url_for, flash, jsonify, send_file, abort, current_app
from flask_login import login_required, current_user
from werkzeug.utils import secure_filename
from app.extensions import db
from app.models import (Product, Category, Supplier, InventoryMovement, Sale,
                        HistorialVenta, HistorialVentaDetalle, HistorialCompra, HistorialCompraDetalle)
from app.utils import role_required, perm_required, generar_ean13, resolver_ruta_upload
from app.audit import registrar
from app.stock import listar_ubicaciones, mapa_stock_por_ubicacion, stock_en

products_bp = Blueprint("products", __name__, url_prefix="/productos")


# =====================================================================
# CATEGORÍAS
# =====================================================================

@products_bp.route("/categorias")
@login_required
@perm_required("can_view_inventario")
def categories_list():
    q = (request.args.get("q") or "").strip()[:100]
    query = Category.query
    if q:
        like = f"%{q}%"
        query = query.filter(db.or_(
            Category.name.ilike(like),
            Category.description.ilike(like),
        ))
    categories = query.order_by(Category.name).all()
    conteos = dict(
        db.session.query(Product.category_id, db.func.count(Product.product_id))
        .group_by(Product.category_id).all()
    )
    return render_template("categories_list.html", categories=categories, conteos=conteos, q=q)


@products_bp.route("/categorias/nueva", methods=["GET", "POST"])
@login_required
@role_required("administrador")
def category_new():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        description = request.form.get("description", "").strip()

        if not name:
            flash("El nombre de la categoría es obligatorio.", "danger")
            return render_template("category_form.html", category=None)

        db.session.add(Category(name=name, description=description or None))
        db.session.commit()
        flash("Categoría creada correctamente.", "success")
        return redirect(url_for("products.categories_list"))

    return render_template("category_form.html", category=None)


@products_bp.route("/categorias/<int:category_id>/editar", methods=["GET", "POST"])
@login_required
@role_required("administrador")
def category_edit(category_id):
    category = Category.query.get_or_404(category_id)

    if request.method == "POST":
        category.name = request.form.get("name", "").strip()
        category.description = request.form.get("description", "").strip() or None
        db.session.commit()
        flash("Categoría actualizada.", "success")
        return redirect(url_for("products.categories_list"))

    return render_template("category_form.html", category=category)


@products_bp.route("/categorias/<int:category_id>/eliminar", methods=["POST"])
@login_required
@role_required("administrador")
def category_delete(category_id):
    category = Category.query.get_or_404(category_id)
    # Al eliminar una categoría, sus productos quedan sin categoría (no se borran ni pierden historial).
    cantidad = Product.query.filter_by(category_id=category.category_id).update(
        {Product.category_id: None}, synchronize_session=False
    )
    db.session.delete(category)
    db.session.commit()
    if cantidad:
        flash(f"Categoría eliminada. {cantidad} producto(s) quedaron sin categoría (puedes asignarles otra).", "info")
    else:
        flash("Categoría eliminada.", "info")
    return redirect(url_for("products.categories_list"))


# =====================================================================
# PROVEEDORES
# =====================================================================

@products_bp.route("/proveedores")
@login_required
@perm_required("can_view_inventario")
def suppliers_list():
    search = request.args.get("q", "").strip()
    query = Supplier.query
    if search:
        like = f"%{search}%"
        query = query.filter(
            db.or_(
                Supplier.name.ilike(like),
                Supplier.ruc.ilike(like),
                Supplier.phone.ilike(like),
                Supplier.email.ilike(like),
            )
        )
    suppliers = query.order_by(Supplier.name).all()
    return render_template("suppliers_list.html", suppliers=suppliers, search=search)


@products_bp.route("/proveedores/nuevo", methods=["GET", "POST"])
@login_required
@role_required("administrador")
def supplier_new():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        if not name:
            flash("El nombre del proveedor es obligatorio.", "danger")
            return render_template("supplier_form.html", supplier=None)

        supplier = Supplier(
            name=name,
            ruc=request.form.get("ruc", "").strip() or None,
            phone=request.form.get("phone", "").strip() or None,
            email=request.form.get("email", "").strip() or None,
            address=request.form.get("address", "").strip() or None,
            credit_term_days=request.form.get("credit_term_days", "0") or "0",
        )
        db.session.add(supplier)
        db.session.commit()
        flash("Proveedor creado correctamente.", "success")
        return redirect(url_for("products.suppliers_list"))

    return render_template("supplier_form.html", supplier=None)


@products_bp.route("/proveedores/<int:supplier_id>/editar", methods=["GET", "POST"])
@login_required
@role_required("administrador")
def supplier_edit(supplier_id):
    supplier = Supplier.query.get_or_404(supplier_id)

    if request.method == "POST":
        supplier.name = request.form.get("name", "").strip()
        supplier.ruc = request.form.get("ruc", "").strip() or None
        supplier.phone = request.form.get("phone", "").strip() or None
        supplier.email = request.form.get("email", "").strip() or None
        supplier.address = request.form.get("address", "").strip() or None
        supplier.credit_term_days = request.form.get("credit_term_days", "0") or "0"
        db.session.commit()
        flash("Proveedor actualizado.", "success")
        return redirect(url_for("products.suppliers_list"))

    return render_template("supplier_form.html", supplier=supplier)


@products_bp.route("/proveedores/<int:supplier_id>/eliminar", methods=["POST"])
@login_required
@role_required("administrador")
def supplier_delete(supplier_id):
    supplier = Supplier.query.get_or_404(supplier_id)
    if supplier.products:
        flash("No puedes eliminar un proveedor que tiene productos asociados.", "danger")
    else:
        db.session.delete(supplier)
        db.session.commit()
        flash("Proveedor eliminado.", "info")
    return redirect(url_for("products.suppliers_list"))


# =====================================================================
# PRODUCTOS
# =====================================================================

def _barcode_unico(base=None):
    """Genera un EAN-13 unico que no este en uso. Base = product_id o el siguiente id."""
    usados = {p.barcode for p in Product.query.all() if p.barcode}
    base = base or ((Product.query.order_by(Product.product_id.desc()).first().product_id if Product.query.first() else 0) + 1)
    codigo = generar_ean13(base)
    intento = base
    while codigo in usados:
        intento += 1
        codigo = generar_ean13(intento)
    return codigo


def _stock_total_producto(product):
    """Stock total del producto sumando local, matriz y todas las sucursales."""
    from app.stock import listar_ubicaciones, stock_en
    return sum(stock_en(product, clave) for clave, _ in listar_ubicaciones(solo_activas=False))


def _productos_para_ajuste():
    """Activos + archivados que aun tengan stock (para poder cuadrarlos a 0)."""
    return [
        p for p in Product.query.order_by(Product.name).all()
        if p.active or _stock_total_producto(p) > 0
    ]


def _allowed_product_image(filename):
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    return ext in current_app.config["ALLOWED_PRODUCT_IMAGE_EXTENSIONS"]


def _guardar_imagen_producto(product, file):
    """Guarda (o reemplaza) la imagen de un producto y actualiza product.image_path."""
    if not file or not file.filename:
        return False
    if not _allowed_product_image(file.filename):
        flash("Formato de imagen no permitido. Usa PNG, JPG, JPEG, WEBP o GIF.", "danger")
        return False

    os.makedirs(current_app.config["PRODUCT_IMAGE_FOLDER"], exist_ok=True)
    filename = secure_filename(file.filename)
    unique_name = f"prod{product.product_id}_{uuid.uuid4().hex}_{filename}"
    save_path = os.path.join(current_app.config["PRODUCT_IMAGE_FOLDER"], unique_name)
    file.save(save_path)

    # Borra la imagen anterior para no acumular archivos
    if product.image_path and os.path.exists(product.image_path):
        try:
            os.remove(product.image_path)
        except OSError:
            pass

    product.image_path = save_path
    return True


@products_bp.route("/<int:product_id>/imagen")
def product_image(product_id):
    """Imagen real del producto (publica, para que se vea en el catalogo)."""
    product = Product.query.get_or_404(product_id)
    ruta = resolver_ruta_upload(product.image_path, current_app.config["PRODUCT_IMAGE_FOLDER"])
    if not ruta:
        abort(404)
    return send_file(ruta)


@products_bp.route("/<int:product_id>/imagen-placeholder.svg")
def product_placeholder(product_id):
    """Imagen generada (color + iniciales) para productos sin foto. Simula el catalogo con imagenes."""
    import colorsys
    from flask import Response
    product = Product.query.get(product_id)
    nombre = product.name if product else "Producto"
    hue = ((product_id or 1) * 137) % 360
    r, g, b = colorsys.hls_to_rgb(hue / 360.0, 0.55, 0.55)
    color = "#%02x%02x%02x" % (int(r * 255), int(g * 255), int(b * 255))
    partes = [w for w in nombre.split() if w]
    iniciales = ("".join(w[0] for w in partes[:2]) or "?").upper()
    nombre_corto = (nombre[:26] + "…") if len(nombre) > 27 else nombre
    # Escape basico para XML
    nombre_corto = (nombre_corto.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="600" height="450" viewBox="0 0 600 450">'
        f'<rect width="600" height="450" fill="{color}"/>'
        f'<circle cx="300" cy="185" r="120" fill="rgba(255,255,255,0.15)"/>'
        f'<text x="300" y="240" font-family="Arial, Helvetica, sans-serif" font-size="150" '
        f'font-weight="bold" fill="#ffffff" text-anchor="middle">{iniciales}</text>'
        f'<text x="300" y="400" font-family="Arial, Helvetica, sans-serif" font-size="30" '
        f'fill="#ffffff" text-anchor="middle">{nombre_corto}</text>'
        f'</svg>'
    )
    return Response(svg, mimetype="image/svg+xml",
                    headers={"Cache-Control": "public, max-age=86400"})


@products_bp.route("/<int:product_id>/imagen/eliminar", methods=["POST"])
@login_required
@perm_required("can_edit_stock")
def product_image_delete(product_id):
    product = Product.query.get_or_404(product_id)
    if product.image_path and os.path.exists(product.image_path):
        try:
            os.remove(product.image_path)
        except OSError:
            pass
    product.image_path = None
    db.session.commit()
    flash("Imagen del producto eliminada.", "info")
    return redirect(url_for("products.product_edit", product_id=product_id))


@products_bp.route("/api/generar-barcode")
@login_required
@perm_required("can_edit_stock")
def api_generar_barcode():
    product_id = request.args.get("product_id", "").strip()
    base = int(product_id) if product_id.isdigit() else None
    return jsonify({"barcode": _barcode_unico(base)})


@products_bp.route("/api/buscar")
@login_required
def api_buscar_productos():
    """Búsqueda rápida de productos (autocompletar estilo Caja) para Ventas, Compras, Transferencias, Ajustes y Pedidos."""
    puede_inv = (current_user.is_admin() or current_user.can_view_inventario()
                 or current_user.can_edit_stock())
    puede_ventas = current_user.is_admin() or current_user.can_view_ventas()
    if not (puede_inv or puede_ventas):
        abort(403)
    q = (request.args.get("q") or "").strip()[:80]
    contexto = (request.args.get("contexto") or "").strip().lower()
    if not puede_inv and contexto != "venta":
        contexto = "venta"
    ver_inactivos = request.args.get("inactivos") == "1" and puede_inv
    solo_pendientes = request.args.get("pendientes") == "1" and not ver_inactivos
    try:
        limit = max(1, min(500, int(request.args.get("limit") or 200)))
    except (TypeError, ValueError):
        limit = 200
    query = Product.query
    if contexto == "venta" or not puede_inv:
        query = query.filter(Product.active.is_(True))
        if not current_user.is_admin() and current_user.allowed_categories:
            query = query.filter(Product.category_id.in_(
                [c.category_id for c in current_user.allowed_categories]))
    elif not ver_inactivos:
        query = query.filter(Product.active.is_(True))
    if solo_pendientes:
        query = query.filter((Product.sale_price.is_(None)) | (Product.sale_price <= 0))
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
    puede_editar = current_user.can_edit_stock() if hasattr(current_user, "can_edit_stock") else False
    ubicaciones = listar_ubicaciones()
    salida = []
    for p in items:
        if puede_editar and p.active:
            destino = url_for("products.product_edit", product_id=p.product_id)
        else:
            destino = url_for("products.product_kardex", product_id=p.product_id)
        salida.append({
            "product_id": p.product_id, "sku": p.sku or "", "barcode": p.barcode or "",
            "name": p.name, "brand": p.brand or "",
            "category": p.category.name if p.category else "",
            "presentacion": p.presentacion or p.unit_measure or "",
            "cost_price": float(p.cost_price or 0),
            "sale_price": float(p.sale_price or 0),
            "price_mayorista": float(p.price_mayorista or 0),
            "price_credito": float(p.price_credito or 0),
            "stock_local": int(p.current_stock or 0),
            "stock_matriz": int(p.stock_matriz or 0),
            "stock_por_ubicacion": {clave: int(stock_en(p, clave) or 0) for clave, _etq in ubicaciones},
            "active": bool(p.active), "url": destino,
        })
    return jsonify({"total": int(total), "items": salida})


@products_bp.route("/<int:product_id>/precios", methods=["POST"])
@login_required
@perm_required("can_edit_stock")
def product_update_precios(product_id):
    """Actualiza Precio 1 (contado), Precio 2 (mayorista) y sincroniza crédito si aplica."""
    product = Product.query.get_or_404(product_id)
    data = request.get_json(silent=True) or request.form
    try:
        nuevo1 = round(float(data.get("sale_price", 0) or 0), 2)
        nuevo2 = round(float(data.get("price_mayorista", 0) or 0), 2)
    except (TypeError, ValueError):
        return jsonify({"error": "Precio inválido."}), 400
    if nuevo1 < 0 or nuevo2 < 0:
        return jsonify({"error": "El precio no puede ser negativo."}), 400
    old1 = float(product.sale_price or 0)
    old2 = float(product.price_mayorista or 0)
    product.sale_price = nuevo1
    product.price_mayorista = nuevo2
    # Si crédito estaba igual al contado (o vacío), mantenerlo sincronizado
    if float(product.price_credito or 0) <= 0 or abs(float(product.price_credito or 0) - old1) < 0.005:
        product.price_credito = nuevo1
    db.session.commit()
    registrar(
        "producto_precios",
        detalle=(f"'{product.name}' Precio 1 ${old1:.2f}->${nuevo1:.2f} | "
                 f"Precio 2 ${old2:.2f}->${nuevo2:.2f}"),
        entidad="producto", entidad_id=product.product_id,
    )
    return jsonify({"ok": True, "sale_price": float(product.sale_price),
                    "price_mayorista": float(product.price_mayorista),
                    "price_credito": float(product.price_credito or 0)})


@products_bp.route("/")
@login_required
@perm_required("can_view_inventario")
def products_list():
    search = request.args.get("q", "").strip()
    ver_inactivos = request.args.get("inactivos") == "1"
    solo_pendientes = request.args.get("pendientes") == "1" and not ver_inactivos
    if ver_inactivos:
        query = Product.query.filter(Product.active.is_(False))
    else:
        query = Product.query.filter(Product.active.is_(True))
    if search:
        # Busqueda por nombre, SKU o codigo de barras (permite ingresar por codigo)
        query = query.filter(
            (Product.name.ilike(f"%{search}%"))
            | (Product.sku.ilike(f"%{search}%"))
            | (Product.barcode.ilike(f"%{search}%"))
            | (Product.brand.ilike(f"%{search}%"))
        )
    sin_precio_query = Product.query.filter(
        Product.active.is_(True),
        (Product.sale_price.is_(None)) | (Product.sale_price <= 0),
    )
    if solo_pendientes:
        query = query.filter(
            (Product.sale_price.is_(None)) | (Product.sale_price <= 0),
        )
    sin_precio = sin_precio_query.count()
    inactivos_count = Product.query.filter(Product.active.is_(False)).count()
    page = request.args.get("page", 1, type=int) or 1
    page = max(1, page)
    por_pagina = 50
    paginacion = query.order_by(Product.name).paginate(page=page, per_page=por_pagina, error_out=False)
    if paginacion.pages and page > paginacion.pages:
        paginacion = query.order_by(Product.name).paginate(
            page=paginacion.pages, per_page=por_pagina, error_out=False)
    return render_template(
        "products_list.html", products=paginacion.items, search=search,
        solo_pendientes=solo_pendientes, sin_precio=sin_precio,
        ver_inactivos=ver_inactivos, inactivos_count=inactivos_count,
        paginacion=paginacion,
    )


@products_bp.route("/nuevo", methods=["GET", "POST"])
@login_required
@perm_required("can_edit_stock")
def product_new():
    categories = Category.query.order_by(Category.name).all()
    suppliers = Supplier.query.order_by(Supplier.name).all()

    if request.method == "POST":
        name = request.form.get("name", "").strip()
        sku = request.form.get("sku", "").strip() or None

        if not name:
            flash("El nombre del producto es obligatorio.", "danger")
            return render_template("product_form.html", product=None, categories=categories, suppliers=suppliers)

        if sku and Product.query.filter_by(sku=sku).first():
            flash(
                f"Ya existe un producto con el SKU '{sku}'. Si está archivado, puedes "
                "reactivarlo desde Productos → Ver archivados o usar otro SKU.",
                "danger",
            )
            return render_template("product_form.html", product=None, categories=categories, suppliers=suppliers)

        product = Product(
            name=name,
            brand=request.form.get("brand", "").strip()[:100] or None,
            sku=sku,
            barcode=request.form.get("barcode", "").strip() or None,
            category_id=request.form.get("category_id") or None,
            supplier_id=request.form.get("supplier_id") or None,
            unit_measure=request.form.get("unit_measure", "unidad").strip() or "unidad",
            presentacion=request.form.get("presentacion", "").strip() or "unidad",
            cost_price=float(request.form.get("cost_price") or 0),
            sale_price=float(request.form.get("sale_price") or 0),
            price_credito=float(request.form.get("price_credito") or 0),
            price_mayorista=float(request.form.get("price_mayorista") or 0),
            min_stock=int(request.form.get("min_stock") or 0),
            max_stock=int(request.form.get("max_stock") or 0),
            current_stock=int(request.form.get("current_stock") or 0),
            stock_matriz=int(request.form.get("stock_matriz") or 0),
            active=True,
        )
        db.session.add(product)
        db.session.flush()
        if not product.barcode:
            product.barcode = _barcode_unico(product.product_id)
        _guardar_imagen_producto(product, request.files.get("imagen"))
        db.session.commit()
        flash(f"Producto '{name}' creado correctamente.", "success")
        registrar("producto_creado", detalle=f"Producto '{name}'", entidad="producto", entidad_id=product.product_id)
        return redirect(url_for("products.products_list"))

    return render_template("product_form.html", product=None, categories=categories, suppliers=suppliers)


@products_bp.route("/<int:product_id>/editar", methods=["GET", "POST"])
@login_required
@perm_required("can_edit_stock")
def product_edit(product_id):
    product = Product.query.get_or_404(product_id)
    if not product.active:
        flash(
            "Este producto está archivado. Reactívalo primero si necesitas editarlo.",
            "warning",
        )
        return redirect(url_for("products.products_list", inactivos=1))
    categories = Category.query.order_by(Category.name).all()
    suppliers = Supplier.query.order_by(Supplier.name).all()

    if request.method == "POST":
        precio_antes = float(product.sale_price or 0)
        sku = request.form.get("sku", "").strip() or None
        if sku and sku != product.sku and Product.query.filter_by(sku=sku).first():
            flash(
                f"Ya existe otro producto con el SKU '{sku}'. Si está archivado, usa otro SKU.",
                "danger",
            )
            return render_template("product_form.html", product=product, categories=categories, suppliers=suppliers)

        product.name = request.form.get("name", "").strip()
        product.brand = request.form.get("brand", "").strip()[:100] or None
        product.sku = sku
        product.barcode = request.form.get("barcode", "").strip() or None
        if not product.barcode:
            product.barcode = _barcode_unico(product.product_id)
        product.category_id = request.form.get("category_id") or None
        product.supplier_id = request.form.get("supplier_id") or None
        product.unit_measure = request.form.get("unit_measure", "unidad").strip() or "unidad"
        product.presentacion = request.form.get("presentacion", "").strip() or "unidad"
        product.cost_price = float(request.form.get("cost_price") or 0)
        product.sale_price = float(request.form.get("sale_price") or 0)
        product.price_credito = float(request.form.get("price_credito") or 0)
        product.price_mayorista = float(request.form.get("price_mayorista") or 0)
        product.min_stock = int(request.form.get("min_stock") or 0)
        product.max_stock = int(request.form.get("max_stock") or 0)
        product.current_stock = int(request.form.get("current_stock") or 0)
        product.stock_matriz = int(request.form.get("stock_matriz") or 0)
        _guardar_imagen_producto(product, request.files.get("imagen"))
        db.session.commit()
        flash("Producto actualizado.", "success")
        registrar("producto_editado",
                  detalle=f"'{product.name}' precio contado ${precio_antes:.2f} -> ${float(product.sale_price or 0):.2f}",
                  entidad="producto", entidad_id=product.product_id)
        return redirect(url_for("products.products_list"))

    return render_template("product_form.html", product=product, categories=categories, suppliers=suppliers)


@products_bp.route("/<int:product_id>/eliminar", methods=["POST"])
@login_required
@perm_required("can_edit_stock")
def product_delete(product_id):
    """Inactiva/archiva el producto SIN borrar historial.

    - Nunca se elimina fisicamente: ventas, compras, movimientos, guias, conteos
      y kardex siguen apuntando al mismo producto y conservan su nombre.
    - El stock que tenga el producto se conserva; si se reactiva vuelve a estar disponible.
    """
    product = Product.query.get_or_404(product_id)
    if not product.active:
        flash(f"El producto '{product.name}' ya está inactivo.", "info")
        return redirect(url_for("products.products_list", inactivos=1))

    product.active = False  # archivo logico: conserva todo el historial
    db.session.commit()
    flash(
        f"Producto '{product.name}' inactivado. Ya no aparece en Caja; su historial y stock quedaron conservados.",
        "success",
    )
    registrar(
        "producto_archivado",
        detalle=f"Producto '{product.name}' inactivado (historial conservado)",
        entidad="producto", entidad_id=product.product_id,
    )
    return redirect(url_for("products.products_list"))


@products_bp.route("/<int:product_id>/reactivar", methods=["POST"])
@login_required
@perm_required("can_edit_stock")
def product_reactivate(product_id):
    product = Product.query.get_or_404(product_id)
    if not product.active:
        product.active = True
        db.session.commit()
        flash(f"Producto '{product.name}' reactivado.", "success")
        registrar(
            "producto_reactivado",
            detalle=f"Producto '{product.name}' reactivado",
            entidad="producto", entidad_id=product.product_id,
        )
    return redirect(url_for("products.products_list"))


# =====================================================================
# KARDEX POR PRODUCTO (historial de entradas, salidas y saldo)
# =====================================================================

def _efecto_movimiento(m):
    """Cambio con signo que un movimiento aplico al inventario total del producto."""
    if m.movement_type == "entrada":
        return m.quantity
    if m.movement_type == "salida":
        return -m.quantity
    # Ajuste: el signo esta en las notas "Ajuste <bodega>: <actual> -> <nuevo> (<motivo>)"
    mm = re.search(r":\s*(\d+)\s*->\s*(\d+)", m.notes or "")
    if mm:
        return int(mm.group(2)) - int(mm.group(1))
    return 0


@products_bp.route("/api/kardex/buscar")
@login_required
@perm_required("can_view_inventario")
def api_kardex_buscar():
    """Búsqueda en vivo para el Kardex: devuelve coincidencias y el código exacto si existe."""
    codigo = (request.args.get("codigo") or "").strip()[:100]
    nombre = (request.args.get("nombre") or "").strip()[:100]
    supplier_id = (request.args.get("supplier_id") or "").strip()
    estado = (request.args.get("estado") or "activos").strip().lower()
    if estado not in ("activos", "inactivos", "todos"):
        estado = "activos"

    query = Product.query
    if estado == "activos":
        query = query.filter(Product.active.is_(True))
    elif estado == "inactivos":
        query = query.filter(Product.active.is_(False))
    if supplier_id.isdigit():
        query = query.filter(Product.supplier_id == int(supplier_id))
    elif supplier_id == "sin":
        query = query.filter(Product.supplier_id.is_(None))

    termino = codigo or nombre
    if not termino:
        return jsonify({"exacto_id": None, "total": 0, "items": []})

    exacto = None
    if codigo:
        q_exacto = query.filter(db.or_(
            db.func.lower(db.func.coalesce(Product.barcode, "")) == codigo.lower(),
            db.func.lower(db.func.coalesce(Product.sku, "")) == codigo.lower(),
        ))
        if codigo.isdigit():
            q_exacto = query.filter(db.or_(
                db.func.lower(db.func.coalesce(Product.barcode, "")) == codigo.lower(),
                db.func.lower(db.func.coalesce(Product.sku, "")) == codigo.lower(),
                Product.product_id == int(codigo),
            ))
        exacto = q_exacto.first()

    filtro_query = query
    for tok in termino.split()[:6]:
        patron = f"%{tok}%"
        filtro_query = filtro_query.filter(db.or_(
            Product.name.ilike(patron),
            Product.sku.ilike(patron),
            Product.barcode.ilike(patron),
            Product.brand.ilike(patron),
        ))
    total = filtro_query.count()
    items = filtro_query.order_by(Product.name).limit(20).all()
    if exacto and exacto.product_id not in {p.product_id for p in items}:
        items = [exacto] + items[:19]
    elif exacto:
        items = [exacto] + [p for p in items if p.product_id != exacto.product_id][:19]

    salida = []
    for p in items:
        salida.append({
            "product_id": p.product_id,
            "name": p.name,
            "sku": p.sku or "",
            "barcode": p.barcode or "",
            "brand": p.brand or "",
            "stock_local": int(p.current_stock or 0),
            "stock_matriz": int(p.stock_matriz or 0),
            "active": bool(p.active),
        })
    return jsonify({
        "exacto_id": exacto.product_id if exacto else None,
        "total": int(total) + (1 if exacto and exacto.product_id not in {p.product_id for p in items[:total]} else 0),
        "items": salida,
        "match_unico": (items[0].product_id if len(items) == 1 and total <= 1 else None),
    })


@products_bp.route("/kardex")
@login_required
@perm_required("can_view_inventario")
def product_kardex_list():
    """Kardex unificado: busca por código/nombre en la misma página y muestra los movimientos."""
    args = request.args
    product_id = (args.get("product_id") or "").strip()
    codigo = (args.get("codigo") or args.get("q") or "").strip()[:100]
    nombre = (args.get("nombre") or "").strip()[:100]
    factura = (args.get("factura") or "").strip()[:80]
    supplier_id = (args.get("supplier_id") or "").strip()
    estado = (args.get("estado") or "activos").strip().lower()
    if estado not in ("activos", "inactivos", "todos"):
        estado = "activos"
    hoy = date.today()

    def _parse_fecha(valor):
        try:
            return datetime.strptime((valor or "").strip(), "%Y-%m-%d").date()
        except (TypeError, ValueError):
            return None

    product = None
    if product_id.isdigit():
        product = db.session.get(Product, int(product_id))

    # Búsqueda de productos (para resultados o para detectar código exacto)
    query = Product.query
    if estado == "activos":
        query = query.filter(Product.active.is_(True))
    elif estado == "inactivos":
        query = query.filter(Product.active.is_(False))
    if supplier_id.isdigit():
        query = query.filter(Product.supplier_id == int(supplier_id))
    elif supplier_id == "sin":
        query = query.filter(Product.supplier_id.is_(None))

    if not product and codigo:
        q_exacto = query.filter(db.or_(
            db.func.lower(db.func.coalesce(Product.barcode, "")) == codigo.lower(),
            db.func.lower(db.func.coalesce(Product.sku, "")) == codigo.lower(),
        ))
        if codigo.isdigit():
            q_exacto = query.filter(db.or_(
                db.func.lower(db.func.coalesce(Product.barcode, "")) == codigo.lower(),
                db.func.lower(db.func.coalesce(Product.sku, "")) == codigo.lower(),
                Product.product_id == int(codigo),
            ))
        product = q_exacto.first()

    search_query = query
    terminos = []
    if codigo:
        terminos.extend(codigo.split()[:4])
    if nombre:
        terminos.extend(nombre.split()[:4])
    for tok in terminos[:6]:
        patron = f"%{tok}%"
        search_query = search_query.filter(db.or_(
            Product.name.ilike(patron),
            Product.sku.ilike(patron),
            Product.barcode.ilike(patron),
            Product.brand.ilike(patron),
        ))

    page = max(1, args.get("page", 1, type=int) or 1)
    paginacion = None
    productos = []
    if not product:
        # Si hay búsqueda y coincide un solo producto, abrir su Kardex directo en la misma página
        if codigo or nombre or supplier_id:
            candidatos = search_query.limit(2).all()
            if len(candidatos) == 1:
                product = candidatos[0]
        if not product:
            paginacion = search_query.order_by(Product.name).paginate(page=page, per_page=50, error_out=False)
            if paginacion.pages and page > paginacion.pages:
                paginacion = search_query.order_by(Product.name).paginate(
                    page=paginacion.pages, per_page=50, error_out=False)
            productos = paginacion.items

    contexto = {
        "product": product,
        "productos": productos,
        "paginacion": paginacion,
        "suppliers": Supplier.query.order_by(Supplier.name).all(),
        "search": codigo,
        "codigo": codigo,
        "nombre": nombre,
        "selected_supplier": supplier_id,
        "estado": estado,
        "hoy": hoy,
    }

    if product:
        all_movs = (InventoryMovement.query
                    .filter(InventoryMovement.product_id == product.product_id)
                    .order_by(InventoryMovement.movement_date.asc(), InventoryMovement.movement_id.asc()).all())

        # Historial de ventas y compras migradas de SISCOM para este producto.
        # Es informativo: no altera el saldo del Kardex operativo.
        hist_ventas_raw = (
            db.session.query(
                HistorialVenta.fecha, HistorialVenta.documento, HistorialVenta.documento_label,
                HistorialVenta.numero, HistorialVenta.numero_documento,
                HistorialVenta.establecimiento, HistorialVenta.punto_emision, HistorialVenta.secuencial,
                HistorialVenta.cliente_nombre, HistorialVenta.id,
                HistorialVentaDetalle.cantidad, HistorialVentaDetalle.precio_unitario,
                HistorialVentaDetalle.total_linea,
            )
            .join(HistorialVentaDetalle, HistorialVentaDetalle.venta_id == HistorialVenta.id)
            .filter(HistorialVentaDetalle.product_id == product.product_id,
                    HistorialVenta.estado == "activa")
            .order_by(HistorialVenta.fecha.desc(), HistorialVenta.id.desc())
            .all()
        )
        hist_compras_raw = (
            db.session.query(
                HistorialCompra.fecha, HistorialCompra.numero_factura, HistorialCompra.serie_secuencia,
                HistorialCompra.proveedor_nombre, HistorialCompra.id,
                HistorialCompraDetalle.cantidad, HistorialCompraDetalle.precio_unitario,
                HistorialCompraDetalle.total_linea,
            )
            .join(HistorialCompraDetalle, HistorialCompraDetalle.compra_id == HistorialCompra.id)
            .filter(HistorialCompraDetalle.product_id == product.product_id,
                    HistorialCompra.estado == "activa")
            .order_by(HistorialCompra.fecha.desc(), HistorialCompra.id.desc())
            .all()
        )
        fechas_movs = [m.movement_date.date() for m in all_movs if m.movement_date]
        fechas_hist = [r[0].date() for r in hist_ventas_raw if r[0]] + [r[0].date() for r in hist_compras_raw if r[0]]
        fecha_inicio = min(fechas_movs + fechas_hist) if (fechas_movs or fechas_hist) else hoy
        desde_date = _parse_fecha(args.get("desde")) or fecha_inicio
        hasta_date = _parse_fecha(args.get("hasta")) or hoy

        inicio_dt = datetime.combine(desde_date, datetime.min.time())
        fin_dt = datetime.combine(hasta_date + timedelta(days=1), datetime.min.time())
        movimientos = [m for m in all_movs if m.movement_date and inicio_dt <= m.movement_date < fin_dt]

        # Historial SISCOM unificado: compras (ingreso) y ventas (salida) con saldo corrido.
        hist_eventos = []
        for (fecha, documento, doc_label, numero, num_doc, est, pto, sec, cliente, vid,
             cant, _precio, _total) in hist_ventas_raw:
            if not fecha:
                continue
            tipo_doc = (doc_label or "").strip() or {
                "factura": "Factura", "nota_venta": "Nota de Venta",
            }.get(documento, (documento or "Comprobante").capitalize())
            if num_doc:
                comprobante = str(num_doc)
            elif est and pto and sec:
                comprobante = f"{est}-{pto}-{sec}"
            elif numero is not None:
                comprobante = f"{tipo_doc} #{numero}"
            else:
                comprobante = f"SISCOM #{vid}"
            cantidad = float(cant or 0)
            if cantidad <= 0:
                continue
            hist_eventos.append({
                "fecha_dt": fecha, "fecha": fecha.strftime("%d/%m/%Y"),
                "movimiento": "Venta", "tipo_doc": tipo_doc,
                "comprobante": comprobante,
                "tercero": (cliente or "").strip() or "Consumidor Final",
                "ingreso": 0.0, "salida": cantidad, "efecto": -cantidad,
                "orden": (fecha, 0, vid or 0),
                "url_detalle": (url_for("historial.historial_venta_detalle", venta_id=vid)
                                if current_user.is_admin() else None),
            })
        for (fecha, num_fact, serie, prov, cid, cant, _precio, _total) in hist_compras_raw:
            if not fecha:
                continue
            comprobante = str(num_fact or serie or f"SISCOM #{cid}")
            cantidad = float(cant or 0)
            if cantidad <= 0:
                continue
            hist_eventos.append({
                "fecha_dt": fecha, "fecha": fecha.strftime("%d/%m/%Y"),
                "movimiento": "Compra", "tipo_doc": "Compra",
                "comprobante": comprobante,
                "tercero": (prov or "").strip() or "Proveedor",
                "ingreso": cantidad, "salida": 0.0, "efecto": cantidad,
                "orden": (fecha, 1, cid or 0),
                "url_detalle": (url_for("historial.historial_compra_detalle", compra_id=cid)
                                if current_user.is_admin() else None),
            })
        hist_eventos.sort(key=lambda x: x["orden"])

        # Saldo histórico coherente con el saldo inicial del Kardex operativo actual.
        hist_total_actual = product.total_stock()
        hist_saldo_global = hist_total_actual - sum(_efecto_movimiento(m) for m in all_movs)
        hist_saldo_base = hist_saldo_global - sum(ev["efecto"] for ev in hist_eventos)
        saldo_hist = hist_saldo_base
        for ev in hist_eventos:
            if ev["fecha_dt"] < inicio_dt:
                saldo_hist += ev["efecto"]
        historial_saldo_inicial = round(saldo_hist, 2)
        historial_movimientos = []
        for ev in hist_eventos:
            if not (inicio_dt <= ev["fecha_dt"] < fin_dt):
                continue
            saldo_hist += ev["efecto"]
            historial_movimientos.append({
                "fecha": ev["fecha"],
                "movimiento": ev["movimiento"],
                "tipo_doc": ev["tipo_doc"],
                "comprobante": ev["comprobante"],
                "tercero": ev["tercero"],
                "ingreso": ev["ingreso"],
                "salida": ev["salida"],
                "saldo": round(saldo_hist, 2),
                "es_compra": ev["movimiento"] == "Compra",
                "url_detalle": ev.get("url_detalle"),
            })
        historial_saldo_final = round(saldo_hist, 2)
        historial_ingresos_uds = round(sum(x["ingreso"] for x in historial_movimientos), 2)
        historial_salidas_uds = round(sum(x["salida"] for x in historial_movimientos), 2)

        total_actual = product.total_stock()
        saldo_inicial_global = total_actual - sum(_efecto_movimiento(m) for m in all_movs)
        previos = [m for m in all_movs if m.movement_date and m.movement_date < inicio_dt]
        saldo_inicial = saldo_inicial_global + sum(_efecto_movimiento(m) for m in previos)

        ref_labels = {
            "venta": "Venta", "compra": "Compra", "ajuste_manual": "Ajuste manual",
            "nota_credito": "Nota de crédito", "transferencia": "Transferencia",
            "pedido_proveedor": "Pedido proveedor",
        }
        saldo = saldo_inicial
        total_ingresos = total_egresos = total_ajustes = 0
        filas = []
        for m in movimientos:
            efecto = _efecto_movimiento(m)
            saldo += efecto
            ingreso = efecto if efecto > 0 else 0
            egreso = -efecto if efecto < 0 else 0
            if m.movement_type == "entrada":
                total_ingresos += ingreso
            elif m.movement_type == "salida":
                total_egresos += egreso
            else:
                total_ajustes += efecto
            filas.append({
                "mov": m, "efecto": efecto, "ingreso": ingreso, "egreso": egreso,
                "saldo": saldo, "ref_label": ref_labels.get(m.reference_type, m.reference_type or "Movimiento"),
            })

        contexto.update({
            "filas": filas,
            "saldo_inicial": saldo_inicial,
            "saldo_final": saldo,
            "desde": desde_date.isoformat(),
            "hasta": hasta_date.isoformat(),
            "fecha_inicio": fecha_inicio,
            "total_ingresos": total_ingresos,
            "total_egresos": total_egresos,
            "total_ajustes": total_ajustes,
            "total_actual": total_actual,
            "codigo": codigo or product.barcode or product.sku or str(product.product_id),
            "nombre": nombre or product.name,
            "historial_movimientos": historial_movimientos,
            "historial_saldo_inicial": historial_saldo_inicial,
            "historial_saldo_final": historial_saldo_final,
            "historial_ingresos_uds": historial_ingresos_uds,
            "historial_salidas_uds": historial_salidas_uds,
            "historial_total": len(historial_movimientos),
            "generated_at": datetime.now().strftime("%d/%m/%Y %H:%M"),
        })

    # Buscador de factura / comprobante en el historial SISCOM y ventas nuevas
    resultados_factura = []
    if factura:
        like_f = f"%{factura.lower()}%"
        factura_norm = re.sub(r"[\s-]", "", factura.lower())
        like_norm = f"%{factura_norm}%"
        m_fact = re.match(r"^\s*(\d{3})-(\d{3})-(\d+)\s*$", factura)
        variantes_sec = []
        if m_fact:
            try:
                n_sec = int(m_fact.group(3))
                for pad in range(len(m_fact.group(3)), max(len(m_fact.group(3)), 12) + 1):
                    variantes_sec.append(str(n_sec).zfill(pad))
                if str(n_sec) not in variantes_sec:
                    variantes_sec.append(str(n_sec))
            except ValueError:
                m_fact = None
        vars_full = [f"{m_fact.group(1)}-{m_fact.group(2)}-{v}" for v in variantes_sec] if m_fact else []

        cond_v = [
            db.func.lower(db.func.coalesce(HistorialVenta.numero_documento, "")).like(like_f),
            db.func.lower(db.func.coalesce(HistorialVenta.clave_acceso, "")).like(like_f),
            db.func.lower(db.func.coalesce(HistorialVenta.cliente_nombre, "")).like(like_f),
            db.func.lower(db.func.replace(db.func.replace(
                db.func.coalesce(HistorialVenta.numero_documento, ""), "-", ""), " ", ""
            )).like(like_norm),
        ]
        if factura.isdigit():
            cond_v.extend([HistorialVenta.id == int(factura), HistorialVenta.numero == int(factura)])
        if m_fact:
            g1_sec, g2_sec, sec_txt = m_fact.groups()
            cond_v.append(db.and_(
                HistorialVenta.establecimiento == g1_sec,
                HistorialVenta.punto_emision == g2_sec,
                db.or_(
                    HistorialVenta.numero_documento.in_(vars_full),
                    HistorialVenta.secuencial.in_(variantes_sec),
                    HistorialVenta.numero == int(sec_txt),
                ),
            ))
        ventas_hist = (HistorialVenta.query.filter(db.or_(*cond_v))
                       .order_by(HistorialVenta.fecha.desc(), HistorialVenta.id.desc()).limit(20).all())

        cond_c = [
            db.func.lower(db.func.coalesce(HistorialCompra.numero_factura, "")).like(like_f),
            db.func.lower(db.func.coalesce(HistorialCompra.serie_secuencia, "")).like(like_f),
            db.func.lower(db.func.coalesce(HistorialCompra.proveedor_nombre, "")).like(like_f),
            db.func.lower(db.func.replace(db.func.replace(
                db.func.coalesce(HistorialCompra.numero_factura, ""), "-", ""), " ", ""
            )).like(like_norm),
            db.func.lower(db.func.replace(db.func.replace(
                db.func.coalesce(HistorialCompra.serie_secuencia, ""), "-", ""), " ", ""
            )).like(like_norm),
        ]
        if factura.isdigit():
            cond_c.append(HistorialCompra.id == int(factura))
        if m_fact:
            cond_c.append(db.or_(
                HistorialCompra.numero_factura.in_(variantes_sec),
                HistorialCompra.numero_factura.in_(vars_full),
                HistorialCompra.serie_secuencia.in_(vars_full),
            ))
        compras_hist = (HistorialCompra.query.filter(db.or_(*cond_c))
                        .order_by(HistorialCompra.fecha.desc(), HistorialCompra.id.desc()).limit(20).all())

        cond_s = [
            db.func.lower(db.func.coalesce(Sale.sri_clave_acceso, "")).like(like_f),
        ]
        if factura.isdigit():
            cond_s.append(Sale.sale_id == int(factura))
        if m_fact:
            try:
                cond_s.append(Sale.sri_secuencial == int(m_fact.group(3)))
            except ValueError:
                pass
        ventas_nuevas = (Sale.query.filter(db.or_(*cond_s))
                         .order_by(Sale.sale_date.desc(), Sale.sale_id.desc()).limit(20).all())

        for v in ventas_hist:
            resultados_factura.append({
                "fecha": v.fecha.strftime("%d/%m/%Y") if v.fecha else "",
                "fecha_orden": v.fecha or datetime.min,
                "origen": "Venta SISCOM",
                "comprobante": v.numero_documento or f"SISCOM #{v.id}",
                "tercero": v.cliente_nombre or "Consumidor Final",
                "total": float(v.total or 0),
                "estado": v.estado_label() if hasattr(v, "estado_label") else (v.estado or "").capitalize(),
                "url": url_for("historial.historial_venta_detalle", venta_id=v.id) if current_user.is_admin() else None,
            })
        for c in compras_hist:
            comp = " ".join(x for x in [(c.serie_secuencia or "").strip(), (c.numero_factura or "").strip()] if x)
            resultados_factura.append({
                "fecha": c.fecha.strftime("%d/%m/%Y") if c.fecha else "",
                "fecha_orden": c.fecha or datetime.min,
                "origen": "Compra SISCOM",
                "comprobante": comp or f"SISCOM #{c.id}",
                "tercero": c.proveedor_nombre or "Proveedor",
                "total": float(c.total or 0),
                "estado": c.estado_label() if hasattr(c, "estado_label") else (c.estado or "").capitalize(),
                "url": url_for("historial.historial_compra_detalle", compra_id=c.id) if current_user.is_admin() else None,
            })
        for s in ventas_nuevas:
            if s.document_type == "factura" and s.sri_emisor and s.sri_secuencial:
                comp = f"{s.sri_emisor.establecimiento or '001'}-{s.sri_emisor.punto_emision or '001'}-{int(s.sri_secuencial):09d}"
            else:
                comp = f"{s.document_type_label()} #{s.sale_id}"
            resultados_factura.append({
                "fecha": s.sale_date.strftime("%d/%m/%Y") if s.sale_date else "",
                "fecha_orden": s.sale_date or datetime.min,
                "origen": "Venta NovaSysT",
                "comprobante": comp,
                "tercero": s.customer.full_name if s.customer else "Consumidor Final",
                "total": float(s.total_amount or 0),
                "estado": "Pagado" if s.status == "pagado" else ("Pendiente" if s.status == "pendiente" else (s.status or "").capitalize()),
                "url": url_for("sales.sale_detail", sale_id=s.sale_id) if (current_user.is_admin() or current_user.can_view_ventas()) else None,
            })
        resultados_factura.sort(key=lambda x: x["fecha_orden"], reverse=True)

    contexto["factura_busqueda"] = factura
    contexto["resultados_factura"] = resultados_factura

    return render_template("products_kardex_list.html", **contexto)


@products_bp.route("/<int:product_id>/kardex")
@login_required
@perm_required("can_view_inventario")
def product_kardex(product_id):
    """Redirige al Kardex unificado conservando los filtros (misma página)."""
    args = request.args.to_dict(flat=True)
    args["product_id"] = product_id
    return redirect(url_for("products.product_kardex_list", **args))


# =====================================================================
# AJUSTE DE STOCK (corregir errores de inventario)
# =====================================================================

def _historial_ajustes(limit=30):
    return (InventoryMovement.query
            .filter(InventoryMovement.reference_type == "ajuste_manual")
            .order_by(InventoryMovement.movement_id.desc())
            .limit(limit).all())


@products_bp.route("/ajuste", methods=["GET", "POST"])
@login_required
@perm_required("can_edit_stock")
def stock_adjust():
    # Incluye archivados con stock para poder cuadrarlos a 0 antes de eliminarlos.
    products = []

    if request.method == "POST":
        product = Product.query.get(request.form.get("product_id")) if request.form.get("product_id") else None
        if not product:
            flash("Selecciona un producto.", "danger")
            return render_template("products_ajuste.html", products=products, historial=_historial_ajustes(),
                           ubicaciones=listar_ubicaciones(), stock_map=mapa_stock_por_ubicacion())

        from app.stock import es_ubicacion_valida, stock_en, sumar_stock, restar_stock, etiqueta_ubicacion
        bodega = request.form.get("bodega", "local")
        if not es_ubicacion_valida(bodega):
            bodega = "local"

        try:
            nuevo = int(request.form.get("nuevo_stock") or 0)
        except (ValueError, TypeError):
            nuevo = 0
        nuevo = max(0, nuevo)

        actual = stock_en(product, bodega)
        delta = nuevo - actual
        if delta == 0:
            flash("El stock no cambió (ya estaba en ese valor).", "info")
            return redirect(url_for("products.stock_adjust"))

        motivo = request.form.get("motivo", "").strip() or "Ajuste manual"

        if delta > 0:
            sumar_stock(product, bodega, delta)
        else:
            restar_stock(product, bodega, -delta)

        db.session.add(InventoryMovement(
            product_id=product.product_id,
            movement_type="ajuste",
            quantity=abs(delta),
            reference_type="ajuste_manual",
            reference_id=None,
            user_id=current_user.user_id,
            notes=f"Ajuste {etiqueta_ubicacion(bodega)}: {actual} -> {nuevo} ({motivo})",
        ))
        db.session.commit()
        signo = "+" if delta > 0 else ""
        flash(f"Stock de '{product.name}' ajustado ({signo}{delta}) a {nuevo} en {etiqueta_ubicacion(bodega)}.", "success")
        registrar("ajuste_stock",
                  detalle=f"Ajuste {signo}{delta} de '{product.name}' a {nuevo} en {etiqueta_ubicacion(bodega)} ({motivo})",
                  entidad="producto", entidad_id=product.product_id)
        return redirect(url_for("products.stock_adjust"))

    return render_template("products_ajuste.html", products=products, historial=_historial_ajustes(),
                           ubicaciones=listar_ubicaciones(), stock_map=mapa_stock_por_ubicacion())
