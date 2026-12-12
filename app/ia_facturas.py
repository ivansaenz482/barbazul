"""
Lectura de facturas de proveedor por foto (IA de visión).

La IA solo PROPONE los datos: el usuario los revisa y corrige antes de
guardar. La compra, el stock y los precios se crean con las funciones que ya
existen para el XML del SRI.
"""
import base64
import io
import json
import re
from datetime import datetime

import requests
from flask import current_app

from app.dinero import parsear_monto, redondear, como_float
from app.utils import fecha_local


class SinIA(Exception):
    """No hay clave de IA configurada."""


class LecturaFallida(Exception):
    """La IA no pudo leer la factura."""


PROMPT = """Eres un experto en facturas de Ecuador. Analiza la imagen de la factura
y devuelve SOLO un objeto JSON con esta forma exacta:

{
  "supplier_ruc": "13 dígitos o vacío",
  "supplier_name": "razón social del proveedor",
  "invoice_number": "estab-pto-secuencial o el número visible",
  "date": "AAAA-MM-DD",
  "subtotal": 0.00,
  "tax_rate": 15,
  "tax": 0.00,
  "total": 0.00,
  "prices_include_tax": false,
  "items": [
    {"code": "código si aparece", "description": "descripción",
     "quantity": 1, "unit_price": 0.00, "line_total": 0.00}
  ],
  "confidence": "alta|media|baja",
  "notes": "aclaraciones breves"
}

Reglas:
- Montos como números, sin símbolos ni separadores de miles. Usa punto decimal.
- Si un dato no se ve con claridad, usa null o cadena vacía y baja la confianza.
- No inventes productos ni líneas.
- "unit_price" es el precio unitario SIN IVA si la factura lo muestra así.
  Si los precios ya incluyen IVA, pon "prices_include_tax": true.
- "date" en formato AAAA-MM-DD.
- El emisor de la factura es el PROVEEDOR (no el comprador).
- Devuelve únicamente el JSON, sin explicaciones ni bloques de código.
"""


# --------------------------------------------------------------------------
# Preparacion de la imagen
# --------------------------------------------------------------------------

def _imagen_desde_archivo(ruta, extension):
    """Devuelve (base64, mime) listo para la API de visión."""
    extension = (extension or "").lower().lstrip(".")
    if extension == "pdf":
        try:
            import fitz  # PyMuPDF
        except ImportError as error:
            raise LecturaFallida(
                "Para leer PDF se necesita PyMuPDF. Sube una foto JPG/PNG."
            ) from error
        documento = fitz.open(ruta)
        if not documento:
            raise LecturaFallida("El PDF está vacío.")
        pagina = documento[0]
        pixmap = pagina.get_pixmap(matrix=fitz.Matrix(2, 2))
        contenido = pixmap.tobytes("png")
        documento.close()
    else:
        with open(ruta, "rb") as archivo:
            contenido = archivo.read()

    try:
        from PIL import Image
        imagen = Image.open(io.BytesIO(contenido))
        if imagen.mode not in ("RGB", "L"):
            imagen = imagen.convert("RGB")
        imagen.thumbnail((1600, 1600))
        salida = io.BytesIO()
        imagen.save(salida, format="JPEG", quality=85)
        contenido = salida.getvalue()
    except Exception:  # noqa: BLE001
        # Si Pillow falla, se envía el archivo tal cual (puede ser más pesado).
        pass

    return base64.b64encode(contenido).decode("ascii"), "image/jpeg"


# --------------------------------------------------------------------------
# Llamada a la IA
# --------------------------------------------------------------------------

def disponible():
    return bool(current_app.config.get("AI_API_KEY"))


def _pedir_json(mensajes):
    base = current_app.config["AI_BASE_URL"].rstrip("/")
    clave = current_app.config["AI_API_KEY"]
    modelo = current_app.config.get("AI_MODEL_VISION") or current_app.config["AI_MODEL"]
    cuerpo = {
        "model": modelo,
        "messages": mensajes,
        "temperature": 0.1,
        "max_tokens": int(current_app.config.get("AI_MAX_TOKENS", 700)),
    }
    cabeceras = {"Authorization": f"Bearer {clave}", "Content-Type": "application/json"}

    respuesta = requests.post(f"{base}/chat/completions", headers=cabeceras,
                              json={**cuerpo, "response_format": {"type": "json_object"}},
                              timeout=90)
    if respuesta.status_code == 400:
        # Algunos proveedores no soportan response_format
        respuesta = requests.post(f"{base}/chat/completions", headers=cabeceras,
                                  json=cuerpo, timeout=90)
    respuesta.raise_for_status()
    datos = respuesta.json()
    texto = (datos.get("choices", [{}])[0].get("message", {}).get("content") or "").strip()
    if not texto:
        raise LecturaFallida("La IA no devolvió contenido.")
    return texto


def _json_de(texto):
    texto = re.sub(r"^```(?:json)?|```$", "", texto.strip(), flags=re.MULTILINE).strip()
    inicio, fin = texto.find("{"), texto.rfind("}")
    if inicio == -1 or fin == -1:
        raise LecturaFallida("La IA no devolvió un JSON válido.")
    try:
        return json.loads(texto[inicio:fin + 1])
    except json.JSONDecodeError as error:
        raise LecturaFallida(f"No se pudo interpretar la respuesta de la IA: {error}") from error


def _numero(valor, defecto=0.0):
    monto = parsear_monto(valor)
    return float(redondear(monto)) if monto is not None else float(defecto)


def _fecha(valor):
    texto = (valor or "").strip()
    for formato in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d/%m/%y"):
        try:
            return datetime.strptime(texto, formato).date()
        except ValueError:
            continue
    return fecha_local()


def extraer(ruta, extension):
    """Lee la factura y devuelve los datos normalizados."""
    if not disponible():
        raise SinIA("Falta configurar AI_API_KEY para leer facturas por foto.")

    b64, mime = _imagen_desde_archivo(ruta, extension)
    mensajes = [
        {"role": "system", "content": PROMPT},
        {"role": "user", "content": [
            {"type": "text", "text": "Lee esta factura y devuelve el JSON."},
            {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
        ]},
    ]
    crudo = _json_de(_pedir_json(mensajes))
    return normalizar(crudo)


def normalizar(crudo):
    """Limpia y valida lo que devolvió la IA."""
    subtotal_ia = _numero(crudo.get("subtotal"))
    total_ia = _numero(crudo.get("total"))
    iva_ia = _numero(crudo.get("tax"))
    iva_pct = _numero(crudo.get("tax_rate"), 15)

    items = []
    for item in (crudo.get("items") or [])[:200]:
        descripcion = str(item.get("description") or "").strip()[:150]
        if not descripcion:
            continue
        cantidad = _numero(item.get("quantity"), 1)
        cantidad = max(1, int(round(cantidad)))
        unitario = _numero(item.get("unit_price"))
        total_linea = _numero(item.get("line_total"))
        if not unitario and total_linea and cantidad:
            unitario = total_linea / cantidad
        if not total_linea and unitario:
            total_linea = unitario * cantidad
        items.append({
            "codigo": str(item.get("code") or "").strip()[:50],
            "descripcion": descripcion,
            "cantidad": cantidad,
            "precio_unitario": round(unitario, 2),
            "total_linea": round(total_linea, 2),
        })

    if not items:
        raise LecturaFallida(
            "No se detectaron productos en la imagen. Prueba con una foto más clara "
            "o ingresa la factura manualmente."
        )

    suma = sum(i["total_linea"] for i in items)
    subtotal = subtotal_ia or round(suma, 2)
    total = total_ia or round(subtotal + (iva_ia or subtotal * iva_pct / 100), 2)
    if not iva_ia:
        iva_ia = max(0.0, round(total - subtotal, 2))

    return {
        "ruc": str(crudo.get("supplier_ruc") or "").strip()[:20],
        "proveedor": str(crudo.get("supplier_name") or "").strip()[:150],
        "numero": str(crudo.get("invoice_number") or "").strip()[:50],
        "fecha": _fecha(crudo.get("date")).isoformat(),
        "subtotal": round(subtotal, 2),
        "iva_pct": round(iva_pct, 2),
        "iva": round(iva_ia, 2),
        "total": round(total, 2),
        "precios_incluyen_iva": bool(crudo.get("prices_include_tax")),
        "items": items,
        "confianza": str(crudo.get("confidence") or "media").lower()[:10],
        "notas": str(crudo.get("notes") or "").strip()[:300],
    }


# --------------------------------------------------------------------------
# Crear la compra con lo revisado por el usuario
# --------------------------------------------------------------------------

def crear_compra(datos, bodega, usuario_id):
    """Crea la compra, productos y stock. Devuelve la factura."""
    from app.extensions import db
    from app.models import PurchaseInvoice, PurchaseInvoiceDetail
    from app.stock import es_ubicacion_valida, sumar_stock, etiqueta_ubicacion
    from app.sri_import import buscar_proveedor, buscar_producto, _crear_producto

    from app.models import Supplier

    if not es_ubicacion_valida(bodega):
        bodega = "local"

    proveedor = buscar_proveedor(datos.get("ruc"), datos.get("proveedor"))
    if not proveedor:
        proveedor = Supplier(
            name=datos.get("proveedor") or f"Proveedor {datos.get('ruc') or 'nuevo'}",
            ruc=datos.get("ruc") or None,
            credit_term_days="0",
        )
        db.session.add(proveedor)
        db.session.flush()

    numero = (datos.get("numero") or "").strip() or None
    if numero:
        clave = re.sub(r"[^0-9a-z]", "", numero.lower())
        for existente in PurchaseInvoice.query.filter_by(supplier_id=proveedor.supplier_id).all():
            if re.sub(r"[^0-9a-z]", "", (existente.invoice_number or "").lower()) == clave:
                raise ValueError(f"Ya existe la compra #{existente.invoice_id} con esa factura.")

    fecha = _fecha(datos.get("fecha"))
    subtotal = redondear(datos.get("subtotal") or 0)
    total = redondear(datos.get("total") or 0)
    if subtotal <= 0:
        raise ValueError("El subtotal debe ser mayor a cero.")
    if total < subtotal:
        raise ValueError("El total no puede ser menor que el subtotal.")
    iva = redondear(total - subtotal)
    iva_pct = redondear(datos.get("iva_pct") or 0)

    factura = PurchaseInvoice(
        supplier_id=proveedor.supplier_id,
        invoice_number=numero,
        invoice_date=fecha,
        source_type="imagen",
        file_path=datos.get("archivo"),
        registered_by=usuario_id,
        payment_type="efectivo",
        status="pendiente",
        bodega_destino=bodega,
        subtotal=subtotal,
        iva_porcentaje=iva_pct,
        iva_amount=iva,
        total_amount=total,
    )
    db.session.add(factura)
    db.session.flush()

    for linea in datos.get("items", []):
        costo = redondear(linea.get("precio_unitario") or 0)
        cantidad = max(1, int(linea.get("cantidad") or 1))
        producto = buscar_producto(linea.get("descripcion"), linea.get("codigo"))
        if not producto:
            producto = _crear_producto(linea, proveedor, como_float(costo))

        db.session.add(PurchaseInvoiceDetail(
            invoice_id=factura.invoice_id,
            product_id=producto.product_id,
            quantity=cantidad,
            unit_cost=costo,
        ))
        sumar_stock(producto, bodega, cantidad)
        if costo > 0:
            producto.cost_price = como_float(costo)

    db.session.commit()
    return factura
