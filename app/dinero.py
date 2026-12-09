"""
Utilidades de dinero.

Todo lo que sea dinero (costos, precios, pagos, caja) se calcula con
`Decimal` y se redondea a 2 centavos con ROUND_HALF_UP, que es como redondea
una factura real. Con `float` aparecen centavos fantasma (0.1 * 3 =
0.30000000000000004) y las facturas dejan de cuadrar contra el papel.
"""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

CENTAVO = Decimal("0.01")
CERO = Decimal("0.00")


def a_decimal(valor, defecto=CERO):
    """Convierte cualquier valor numerico a Decimal sin lanzar excepciones."""
    if valor is None or valor == "":
        return Decimal(defecto)
    if isinstance(valor, Decimal):
        return valor
    if isinstance(valor, str) and "," in valor:
        monto = parsear_monto(valor)
        return monto if monto is not None else Decimal(defecto)
    try:
        return Decimal(str(valor).strip())
    except (InvalidOperation, ValueError, TypeError):
        return Decimal(defecto)


def redondear(valor, decimales=2):
    """Redondea a centavos (o a los decimales indicados) con ROUND_HALF_UP."""
    cuantia = Decimal(1).scaleb(-int(decimales))
    return a_decimal(valor).quantize(cuantia, rounding=ROUND_HALF_UP)


def centavos(valor):
    """Entero de centavos, util para comparar dos montos sin errores."""
    return int(redondear(valor).scaleb(2))


def iguales(a, b, tolerancia_centavos=0):
    """True si dos montos son iguales al centavo (o dentro de la tolerancia)."""
    return abs(centavos(a) - centavos(b)) <= int(tolerancia_centavos)


def como_float(valor):
    if isinstance(valor, str):
        monto = parsear_monto(valor)
        return float(redondear(monto if monto is not None else 0))
    return float(redondear(valor))


def _limpiar_monto(texto):
    limpio = "".join(ch for ch in str(texto or "").strip()
                     if ch.isdigit() or ch in ".,-")
    return limpio


def parsear_monto(texto, defecto=None):
    """
    Lee un monto escrito por una persona y devuelve Decimal o `defecto`.

    Acepta:  1.234,56   1,234.56   12,50   12.50   $ 1.234,56   1 234,56
    Regla: el ULTIMO separador (punto o coma) es el decimal; el otro es de miles.
    Si solo hay coma, se toma como decimal (12,50 -> 12.50).
    """
    texto = _limpiar_monto(texto)
    if not texto or texto in ("-", ".", ","):
        return defecto

    negativo = texto.startswith("-")
    texto = texto.lstrip("-")
    if not texto:
        return defecto

    if "." in texto and "," in texto:
        if texto.rfind(",") > texto.rfind("."):
            texto = texto.replace(".", "").replace(",", ".")
        else:
            texto = texto.replace(",", "")
    elif "," in texto:
        # Con una sola coma se asume decimal ("12,50" -> 12.50). Solo se toma
        # como separador de miles cuando hay varias comas ("1,234,567").
        # Asi un "12,505" nunca se convierte en 12.505 dolares por error.
        if texto.count(",") > 1:
            texto = texto.replace(",", "")
        else:
            texto = texto.replace(",", ".")
    elif texto.count(".") > 1:
        texto = texto.replace(".", "")

    try:
        valor = Decimal(texto)
    except InvalidOperation:
        return defecto
    return -valor if negativo else valor


def parsear_entero(texto, defecto=0):
    valor = parsear_monto(texto)
    if valor is None:
        return defecto
    try:
        return int(valor)
    except (ValueError, OverflowError):
        return defecto
