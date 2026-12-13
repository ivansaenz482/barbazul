"""
Importacion de facturas de compra desde los XML del SRI.

El SRI no ofrece una API para "listar" los comprobantes recibidos: el
contribuyente descarga el ZIP desde SRI en linea y aqui se procesa. El XML
trae los datos exactos (subtotal, IVA, total, clave de acceso), asi que no
hay errores de OCR ni de decimales.

Flujo:
  1. parsear_archivos()    -> lee ZIP/XML y devuelve facturas normalizadas
  2. guardar_preview()     -> guarda el resultado temporalmente para revisarlo
  3. importar_factura()    -> crea la compra, productos y stock
"""
import io
import json
import os
import re
import unicodedata
import uuid
import zipfile
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from xml.etree import ElementTree as ET

from app.dinero import redondear, como_float

MAX_ARCHIVOS = 150
MAX_XML_BYTES = 3 * 1024 * 1024
PREVIEW_DIAS = 2


class XmlInvalido(Exception):
    pass


# --------------------------------------------------------------------------
# Lectura y normalizacion
# --------------------------------------------------------------------------

def _a_decimal(valor, defecto="0"):
    try:
        return Decimal(str(valor).strip() or defecto)
    except (InvalidOperation, TypeError, ValueError):
        return Decimal(defecto)


def _texto(nodo, etiqueta, defecto=""):
    if nodo is None:
        return defecto
    hijo = nodo.find(etiqueta)
    if hijo is None or hijo.text is None:
        return defecto
    return hijo.text.strip()


def _sin_namespaces(root):
    for el in root.iter():
        if isinstance(el.tag, str) and "}" in el.tag:
            el.tag = el.tag.split("}", 1)[1]
    return root


def _fecha(texto):
    for formato in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y"):
        try:
            return datetime.strptime(texto.strip(), formato).date()
        except (ValueError, AttributeError):
            continue
    return None


def _normalizar(texto):
    s = unicodedata.normalize("NFKD", str(texto or "").lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def parsear_xml(data):
    """Devuelve un dict con la factura normalizada. Lanza XmlInvalido si no sirve."""
    if not data:
        raise XmlInvalido("El archivo está vacío.")
    cabeza = data[:4096].lower()
    if b"<!doctype" in cabeza or b"<!entity" in cabeza:
        raise XmlInvalido("El XML contiene definiciones no permitidas (DTD/entidades).")
    try:
        root = ET.fromstring(data)
    except ET.ParseError as error:
        raise XmlInvalido(f"XML dañado: {error}") from error
    root = _sin_namespaces(root)

    # El SRI entrega los comprobantes autorizados dentro de <autorizacion>,
    # con la factura real en <comprobante><![CDATA[...]]></comprobante>.
    if root.tag == "autorizacion":
        estado = _texto(root, "estado").upper()
        if estado and estado != "AUTORIZADO":
            raise XmlInvalido(f"El comprobante no está autorizado (estado: {estado}).")
        comprobante = root.find("comprobante")
        if comprobante is None:
            raise XmlInvalido("La autorización no contiene el comprobante.")
        interior = (comprobante.text or "").strip()
        if interior:
            try:
                root = ET.fromstring(interior.encode("utf-8"))
            except ET.ParseError as error:
                raise XmlInvalido(f"El comprobante interno está dañado: {error}") from error
            root = _sin_namespaces(root)
        else:
            hijos = list(comprobante)
            if not hijos:
                raise XmlInvalido("El comprobante interno está vacío.")
            root = _sin_namespaces(hijos[0])

    if root.tag != "factura":
        raise XmlInvalido(f"El comprobante es '{root.tag}', no una factura (01).")

    info_trib = root.find("infoTributaria")
    info_fact = root.find("infoFactura")
    if info_trib is None or info_fact is None:
        raise XmlInvalido("Al XML le faltan las secciones infoTributaria/infoFactura.")

    clave = _texto(info_trib, "claveAcceso")
    ruc = _texto(info_trib, "ruc")
    if not clave or not ruc:
        raise XmlInvalido("El XML no tiene clave de acceso o RUC del emisor.")

    estab = _texto(info_trib, "estab", "001").zfill(3)
    pto = _texto(info_trib, "ptoEmi", "001").zfill(3)
    secuencial = _texto(info_trib, "secuencial", "0").zfill(9)
    numero = f"{estab}-{pto}-{secuencial}"

    fecha = _fecha(_texto(info_fact, "fechaEmision"))
    if not fecha:
        raise XmlInvalido("El XML no tiene una fecha de emisión válida.")

    subtotal = _a_decimal(_texto(info_fact, "totalSinImpuestos"))
    descuento = _a_decimal(_texto(info_fact, "totalDescuento"))
    propina = _a_decimal(_texto(info_fact, "propina"))
    total = _a_decimal(_texto(info_fact, "importeTotal"))

    iva = Decimal("0")
    tarifas = []
    otros_impuestos = []
    mapa_iva = {"0": Decimal("0"), "2": Decimal("12"), "3": Decimal("14"),
                "4": Decimal("15"), "5": Decimal("5"), "6": Decimal("0"),
                "7": Decimal("0")}
    for imp in info_fact.findall("totalConImpuestos/totalImpuesto"):
        codigo = _texto(imp, "codigo")
        valor = _a_decimal(_texto(imp, "valor"))
        base = _a_decimal(_texto(imp, "baseImponible"))
        tarifa_txt = _texto(imp, "tarifa", "")
        if codigo == "2":
            iva += valor
            if tarifa_txt:
                tarifa = _a_decimal(tarifa_txt)
            elif base > 0:
                tarifa = (valor / base * 100).quantize(Decimal("0.01"))
            else:
                tarifa = mapa_iva.get(_texto(imp, "codigoPorcentaje"), Decimal("0"))
            tarifas.append(tarifa)
        else:
            otros_impuestos.append(codigo)

    iva_pct = max(tarifas) if tarifas else Decimal("0")
    # Normalizar tarifas que quedan a centésimas por redondeo (ej. 15.05 -> 15)
    for estandar in (Decimal("0"), Decimal("5"), Decimal("12"), Decimal("14"), Decimal("15")):
        if abs(iva_pct - estandar) <= Decimal("0.1"):
            iva_pct = estandar
            break

    # Plazo de pago (si el XML lo informa)
    plazo = 0
    for pago in info_fact.findall("pagos/pago"):
        try:
            plazo = max(plazo, int(float(_texto(pago, "plazo", "0") or 0)))
        except ValueError:
            pass

    advertencias = []
    if propina > 0:
        advertencias.append(f"La factura incluye propina (${propina:.2f}).")
    if otros_impuestos:
        advertencias.append("La factura incluye impuestos distintos al IVA (ICE/IRBPNR).")
    moneda = _texto(info_fact, "moneda", "DOLAR").upper()
    if moneda not in ("DOLAR", "USD"):
        advertencias.append(f"La factura está en {moneda}; revisa el tipo de cambio.")

    detalles = []
    suma_lineas = Decimal("0")
    for d in root.findall("detalles/detalle"):
        cantidad = _a_decimal(_texto(d, "cantidad"), "0")
        precio = _a_decimal(_texto(d, "precioUnitario"), "0")
        desc_linea = _a_decimal(_texto(d, "descuento"), "0")
        total_linea = _a_decimal(_texto(d, "precioTotalSinImpuesto"), "")
        if total_linea == 0 and cantidad and precio:
            total_linea = cantidad * precio - desc_linea

        if cantidad <= 0:
            advertencias.append(f"Línea con cantidad 0: {_texto(d, 'descripcion')[:40]}")
            cantidad = Decimal("1")

        cantidad_entera = int(cantidad.quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        if cantidad_entera < 1:
            cantidad_entera = 1
        if abs(cantidad - cantidad_entera) > Decimal("0.001"):
            advertencias.append(
                f"Cantidad {cantidad} ajustada a {cantidad_entera} en "
                f"'{_texto(d, 'descripcion')[:40]}' (el sistema maneja unidades enteras)."
            )

        costo_unitario = (total_linea / cantidad_entera) if cantidad_entera else precio
        costo_unitario = redondear(costo_unitario, 4)

        detalles.append({
            "codigo": _texto(d, "codigoPrincipal") or _texto(d, "codigoAuxiliar"),
            "descripcion": _texto(d, "descripcion")[:150],
            "cantidad": cantidad_entera,
            "cantidad_original": str(cantidad),
            "precio_unitario": str(redondear(precio)),
            "descuento": str(redondear(desc_linea)),
            "total_linea": str(redondear(total_linea)),
            "costo_unitario": str(costo_unitario),
        })
        suma_lineas += total_linea

    if abs(suma_lineas - subtotal) > Decimal("0.05"):
        advertencias.append(
            f"La suma de líneas (${suma_lineas:.2f}) no coincide exactamente con el "
            f"subtotal del SRI (${subtotal:.2f}). Se usa el subtotal del SRI."
        )

    return {
        "clave": clave,
        "ruc": ruc,
        "proveedor": _texto(info_trib, "razonSocial") or f"Proveedor {ruc}",
        "comercial": _texto(info_trib, "nombreComercial"),
        "direccion": _texto(info_trib, "dirMatriz"),
        "numero": numero,
        "fecha": fecha.isoformat(),
        "subtotal": str(redondear(subtotal)),
        "descuento": str(redondear(descuento)),
        "iva": str(redondear(iva)),
        "iva_pct": str(iva_pct),
        "total": str(redondear(total)),
        "plazo": plazo,
        "detalles": detalles,
        "advertencias": advertencias,
    }


def _extraer_xmls(nombre, contenido):
    """Devuelve [(nombre_interno, bytes)] desde un .xml o un .zip."""
    if len(contenido) > MAX_XML_BYTES * 10:
        raise XmlInvalido("El archivo es demasiado grande.")
    if nombre.lower().endswith(".xml"):
        return [(nombre, contenido)]
    if nombre.lower().endswith(".zip"):
        salida = []
        try:
            with zipfile.ZipFile(io.BytesIO(contenido)) as z:
                for info in z.infolist()[:MAX_ARCHIVOS]:
                    if info.is_dir() or not info.filename.lower().endswith(".xml"):
                        continue
                    if info.file_size > MAX_XML_BYTES:
                        continue
                    salida.append((info.filename, z.read(info)))
        except zipfile.BadZipFile as error:
            raise XmlInvalido("El ZIP no se pudo abrir.") from error
        return salida
    raise XmlInvalido("Solo se aceptan archivos .xml o .zip")


def parsear_archivos(archivos):
    """archivos: lista de (nombre, bytes). Devuelve (facturas, errores, ignorados)."""
    facturas, errores, ignorados = [], [], []
    vistos = set()
    for nombre, contenido in archivos:
        try:
            xmls = _extraer_xmls(nombre or "archivo.xml", contenido)
        except XmlInvalido as error:
            errores.append(f"{nombre}: {error}")
            continue
        for interno, data in xmls:
            try:
                factura = parsear_xml(data)
            except XmlInvalido as error:
                if "no una factura" in str(error):
                    ignorados.append(f"{interno}: {error}")
                else:
                    errores.append(f"{interno}: {error}")
                continue
            if factura["clave"] in vistos:
                ignorados.append(f"{interno}: repetida en el mismo lote")
                continue
            vistos.add(factura["clave"])
            factura["archivo"] = interno
            factura["xml"] = data.decode("utf-8", errors="replace")
            facturas.append(factura)
    return facturas, errores, ignorados[:50]


# --------------------------------------------------------------------------
# Coincidencia de proveedor / producto
# --------------------------------------------------------------------------

def buscar_proveedor(ruc, nombre):
    from app.models import Supplier
    ruc = (ruc or "").strip()
    if ruc:
        encontrado = Supplier.query.filter_by(ruc=ruc).first()
        if encontrado:
            return encontrado
    if nombre:
        clave = _normalizar(nombre)
        for proveedor in Supplier.query.all():
            if _normalizar(proveedor.name) == clave:
                return proveedor
    return None


def buscar_producto(descripcion, codigo):
    from app.extensions import db
    from app.models import Product
    codigo = re.sub(r"\s+", "", (codigo or "").strip())[:50]
    if codigo:
        producto = Product.query.filter(
            (Product.sku == codigo) | (Product.barcode == codigo)
        ).first()
        if producto:
            return producto
    descripcion = " ".join((descripcion or "").split())[:150]
    if not descripcion:
        return None
    producto = Product.query.filter(db.func.lower(Product.name) == descripcion.lower()).first()
    if producto:
        return producto
    clave = _normalizar(descripcion)
    if len(clave) >= 5:
        for producto in Product.query.filter_by(active=True).all():
            if _normalizar(producto.name) == clave:
                return producto
    return None


# --------------------------------------------------------------------------
# Vista previa (archivo temporal)
# --------------------------------------------------------------------------

def _carpeta_preview():
    from flask import current_app
    carpeta = os.path.join(current_app.instance_path, "sri_import")
    os.makedirs(carpeta, exist_ok=True)
    return carpeta


def _limpiar_previews():
    carpeta = _carpeta_preview()
    limite = datetime.now() - timedelta(days=PREVIEW_DIAS)
    for nombre in os.listdir(carpeta):
        ruta = os.path.join(carpeta, nombre)
        try:
            if datetime.fromtimestamp(os.path.getmtime(ruta)) < limite:
                os.remove(ruta)
        except OSError:
            pass


def guardar_preview(facturas):
    _limpiar_previews()
    token = uuid.uuid4().hex
    ruta = os.path.join(_carpeta_preview(), f"{token}.json")
    with open(ruta, "w", encoding="utf-8") as archivo:
        json.dump(facturas, archivo, ensure_ascii=False)
    return token


def cargar_preview(token):
    if not re.fullmatch(r"[0-9a-f]{32}", token or ""):
        return None
    ruta = os.path.join(_carpeta_preview(), f"{token}.json")
    if not os.path.isfile(ruta):
        return None
    with open(ruta, "r", encoding="utf-8") as archivo:
        return json.load(archivo)


def borrar_preview(token):
    if not re.fullmatch(r"[0-9a-f]{32}", token or ""):
        return
    ruta = os.path.join(_carpeta_preview(), f"{token}.json")
    if os.path.isfile(ruta):
        os.remove(ruta)


# --------------------------------------------------------------------------
# Importacion definitiva
# --------------------------------------------------------------------------

def _clave_factura(numero):
    return re.sub(r"[^0-9a-z]", "", (numero or "").lower())


def _duplicada(proveedor_id, numero, clave):
    from app.models import PurchaseInvoice
    if clave:
        existente = PurchaseInvoice.query.filter_by(sri_clave_acceso=clave).first()
        if existente:
            return existente
    clave_num = _clave_factura(numero)
    if not clave_num:
        return None
    for existente in PurchaseInvoice.query.filter_by(supplier_id=proveedor_id).all():
        if _clave_factura(existente.invoice_number) == clave_num:
            return existente
    return None


def buscar_duplicada(factura):
    """Devuelve {'invoice_id', 'fecha', 'total'} si la factura ya esta cargada."""
    proveedor = buscar_proveedor(factura.get("ruc"), factura.get("proveedor"))
    if not proveedor:
        return None
    existente = _duplicada(proveedor.supplier_id, factura.get("numero"), factura.get("clave"))
    if not existente:
        return None
    return {
        "invoice_id": existente.invoice_id,
        "fecha": existente.invoice_date.isoformat() if existente.invoice_date else "",
        "total": str(existente.total_amount or 0),
    }


def _crear_producto(datos_linea, proveedor, costo):
    from app.extensions import db
    from app.models import Product
    from app.routes.products import _barcode_unico

    codigo = re.sub(r"\s+", "", (datos_linea.get("codigo") or "").strip())[:50]
    nombre = (datos_linea.get("descripcion") or codigo or "Producto")[:150]

    producto = Product(
        name=nombre,
        supplier_id=proveedor.supplier_id,
        unit_measure="unidad",
        presentacion="unidad",
        cost_price=costo,
        sale_price=0,
        price_credito=0,
        price_mayorista=0,
        current_stock=0,
        stock_matriz=0,
        active=True,
    )
    if codigo and not Product.query.filter_by(sku=codigo).first():
        producto.sku = codigo
    db.session.add(producto)
    db.session.flush()
    if not producto.sku:
        producto.sku = f"PROD-{producto.product_id}"
    if codigo and len(codigo) >= 4:
        en_uso = Product.query.filter(Product.barcode == codigo,
                                      Product.product_id != producto.product_id).first()
        producto.barcode = codigo if not en_uso else _barcode_unico(producto.product_id)
    else:
        producto.barcode = _barcode_unico(producto.product_id)
    return producto


def importar_factura(datos, bodega, usuario_id):
    """Crea la compra desde el dict parseado. Devuelve un dict de resultado."""
    from app.extensions import db
    from app.models import PurchaseInvoice, PurchaseInvoiceDetail, Supplier, InventoryMovement
    from app.stock import es_ubicacion_valida, sumar_stock, etiqueta_ubicacion
    from app.dinero import parsear_monto

    resultado = {"clave": datos["clave"], "numero": datos["numero"], "ok": False,
                 "invoice_id": None, "mensaje": "", "nuevos": 0, "advertencias": []}

    if not es_ubicacion_valida(bodega):
        bodega = "local"

    proveedor = buscar_proveedor(datos["ruc"], datos["proveedor"])
    if not proveedor:
        plazo = int(datos.get("plazo") or 0)
        term = "30" if plazo and plazo <= 30 else ("60" if plazo <= 60 else ("90" if plazo <= 90 else "0"))
        proveedor = Supplier(
            name=datos["proveedor"] or f"Proveedor {datos['ruc']}",
            ruc=datos["ruc"],
            address=datos.get("direccion") or None,
            credit_term_days=term,
        )
        db.session.add(proveedor)
        db.session.flush()

    existente = _duplicada(proveedor.supplier_id, datos["numero"], datos["clave"])
    if existente:
        resultado["mensaje"] = f"Ya estaba registrada como compra #{existente.invoice_id}."
        return resultado

    fecha = datetime.strptime(datos["fecha"], "%Y-%m-%d").date()
    plazo = int(datos.get("plazo") or 0)
    due_date = fecha + timedelta(days=plazo) if plazo > 0 else None
    payment_type = "credito" if plazo > 0 else "efectivo"

    # Guardar el XML como respaldo de la compra
    from flask import current_app
    carpeta = current_app.config["UPLOAD_FOLDER"]
    os.makedirs(carpeta, exist_ok=True)
    nombre_xml = f"sri_{datos['clave']}.xml"
    ruta_xml = os.path.join(carpeta, nombre_xml)
    try:
        with open(ruta_xml, "w", encoding="utf-8") as archivo:
            archivo.write(datos.get("xml") or "")
    except OSError:
        ruta_xml = None

    factura = PurchaseInvoice(
        supplier_id=proveedor.supplier_id,
        invoice_number=datos["numero"],
        invoice_date=fecha,
        source_type="pdf",
        file_path=ruta_xml,
        registered_by=usuario_id,
        payment_type=payment_type,
        due_date=due_date,
        status="pendiente",
        bodega_destino=bodega,
        subtotal=parsear_monto(datos["subtotal"]),
        iva_porcentaje=parsear_monto(datos["iva_pct"]),
        iva_amount=parsear_monto(datos["iva"]),
        total_amount=parsear_monto(datos["total"]),
        sri_clave_acceso=datos["clave"],
    )
    db.session.add(factura)
    db.session.flush()

    for linea in datos["detalles"]:
        costo = parsear_monto(linea["costo_unitario"])
        cantidad = max(1, int(linea["cantidad"]))
        producto = buscar_producto(linea["descripcion"], linea["codigo"])
        if not producto:
            producto = _crear_producto(linea, proveedor, como_float(costo))
            resultado["nuevos"] += 1

        db.session.add(PurchaseInvoiceDetail(
            invoice_id=factura.invoice_id,
            product_id=producto.product_id,
            quantity=cantidad,
            unit_cost=costo,
        ))
        sumar_stock(producto, bodega, cantidad)
        if costo > 0:
            producto.cost_price = como_float(costo)
        db.session.add(InventoryMovement(
            product_id=producto.product_id,
            movement_type="entrada",
            quantity=cantidad,
            reference_type="compra",
            reference_id=factura.invoice_id,
            user_id=usuario_id,
            notes=f"Compra #{factura.invoice_id} (XML SRI {datos['numero']}) -> {etiqueta_ubicacion(bodega)}",
        ))

    db.session.commit()
    resultado.update({
        "ok": True,
        "invoice_id": factura.invoice_id,
        "proveedor": proveedor.name,
        "total": str(factura.total_amount),
        "advertencias": datos.get("advertencias", []),
    })
    return resultado
