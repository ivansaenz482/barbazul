"""
Etiquetas de código de barras (para impresoras Zebra ZD220 u otras térmicas).

El sistema arma una página por etiqueta con el tamaño exacto en milímetros,
así el navegador la manda a la impresora sin márgenes ni escalado.
"""

TAMANOS = {
    "50x25": {"ancho": 50, "alto": 25, "etiqueta": "50 × 25 mm (2×1)"},
    "38x25": {"ancho": 38, "alto": 25, "etiqueta": "38 × 25 mm (1,5×1)"},
    "40x30": {"ancho": 40, "alto": 30, "etiqueta": "40 × 30 mm"},
    "32x25": {"ancho": 32, "alto": 25, "etiqueta": "32 × 25 mm"},
    "30x30": {"ancho": 30, "alto": 30, "etiqueta": "30 × 30 mm (3×3 cm, solo barra y precio)"},
    "50x30": {"ancho": 50, "alto": 30, "etiqueta": "50 × 30 mm"},
    "60x40": {"ancho": 60, "alto": 40, "etiqueta": "60 × 40 mm"},
    "100x50": {"ancho": 100, "alto": 50, "etiqueta": "100 × 50 mm (4×2)"},
}

ESTILOS = {
    "estandar": {"etiqueta": "Nombre + código + precio (con logo si está activo)"},
    "detallada": {"etiqueta": "Marca + nombre + código + precio (con logo si está activo)"},
    "compacta": {"etiqueta": "Compacta: nombre corto + precio (+ logo)"},
    "solo_codigo_precio": {"etiqueta": "Solo barra y precio (sin nombre ni logo)"},
}

ESTILO_DEFAULT = "estandar"

TAMANO_DEFAULT = "50x25"


def obtener_tamano(clave):
    return TAMANOS.get(str(clave or "").strip(), TAMANOS[TAMANO_DEFAULT])


def obtener_estilo(clave):
    clave = str(clave or "").strip()
    return clave if clave in ESTILOS else ESTILO_DEFAULT


def codigo_de(product):
    return (product.barcode or product.sku or f"PROD-{product.product_id}") if product else ""


def precio_de(product, lista="contado"):
    """Precio a mostrar en la etiqueta (0 si aún no tiene precio de venta)."""
    if not product:
        return 0.0
    if lista == "credito" and product.price_credito:
        return float(product.price_credito)
    if lista == "mayorista" and product.price_mayorista:
        return float(product.price_mayorista)
    return float(product.sale_price or 0)
