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


import math


def dimensiones_logo(tamano):
    alto = 9.2 if tamano["alto"] <= 25 else (12.0 if tamano["alto"] <= 30 else (15.0 if tamano["alto"] <= 40 else 20.0))
    ancho = min(round(tamano["ancho"] * 0.34, 1), round(alto * 1.2, 1))
    return ancho, alto


def alto_barras_etiqueta(tamano, mostrar_logo):
    if mostrar_logo:
        return 10.5 if tamano["alto"] <= 25 else (11.0 if tamano["alto"] <= 30 else (14.0 if tamano["alto"] <= 40 else 18.0))
    return 11.0 if tamano["alto"] <= 25 else (13.0 if tamano["alto"] <= 30 else (17.0 if tamano["alto"] <= 40 else 18.0))


def calcular_fuente_codigo(codigo, tamano, mostrar_logo=False, modo_simple=False):
    """Tamano de letra (pt) para que el codigo legible bajo la barra quepa completo."""
    texto = str(codigo or "").strip()
    if not texto:
        return 6.0
    compacto = tamano["alto"] <= 25
    pad_h = 1.4 if compacto else 2.0
    ancho_util = max(8.0, tamano["ancho"] - 2 * pad_h)
    max_pt = 7.6 if modo_simple else (6.4 if compacto else 7.4)
    min_pt = 3.8
    # Fuente monoespaciada: ancho aproximado 0.60 em por caracter
    f = ancho_util / (max(1, len(texto)) * 0.60 * 0.3528)
    return round(max(min_pt, min(max_pt, f)), 1)


def calcular_fuente_nombre(nombre, tamano, estilo, mostrar_logo):
    """Estima el tamaño de letra (pt) para que el nombre completo quepa en la etiqueta."""
    texto = str(nombre or "").strip()
    if not texto:
        return 7.0
    compacto = tamano["alto"] <= 25
    pad_h = 1.4 if compacto else 2.0
    pad_v = 1.0 if compacto else 1.5
    footer = 3.3 if compacto else 4.8
    logo_ancho, logo_alto = dimensiones_logo(tamano)
    ancho_util = tamano["ancho"] - 2 * pad_h - ((logo_ancho + 0.8) if mostrar_logo else 0)
    ancho_util = max(8.0, ancho_util)
    if mostrar_logo:
        alto_util = logo_alto
    else:
        alto_util = max(4.0, tamano["alto"] - 2 * pad_v - alto_barras_etiqueta(tamano, False) - footer - 0.5)
    if estilo == "compacta":
        base = 6.8 if compacto else 7.8
    elif estilo == "detallada":
        base = 6.2 if compacto else 8.2
    else:
        base = 6.8 if compacto else 9.2
    if not compacto and not mostrar_logo:
        base = max(base, 7.2)
    f = base
    while f >= 3.8:
        f_mm = f * 0.3528
        chars_por_linea = max(1, int(ancho_util / (0.68 * f_mm)))
        lineas = math.ceil(len(texto) / chars_por_linea)
        if lineas * f_mm * 1.12 <= alto_util + 0.05:
            return round(f, 1)
        f -= 0.2
    return 3.8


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
