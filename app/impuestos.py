"""Calculos de impuestos para la venta (los precios del sistema incluyen IVA)."""
from decimal import Decimal

from app.dinero import a_decimal, redondear

# IVA fijo del Ecuador para compras y ventas: siempre 15 %.
IVA_PORCENTAJE = 15


def iva_porcentaje_actual():
    """IVA fijo del 15 % (siempre 15 en compras y ventas)."""
    return float(IVA_PORCENTAJE)


def desglose_iva(total, porcentaje=None):
    """Devuelve (subtotal_sin_iva, iva) a partir de un total que ya incluye IVA."""
    total = a_decimal(total)
    tasa = a_decimal(porcentaje if porcentaje is not None else iva_porcentaje_actual())
    if tasa <= 0:
        return redondear(total), Decimal("0.00")
    subtotal = redondear(total / (1 + tasa / 100))
    return subtotal, redondear(total - subtotal)
