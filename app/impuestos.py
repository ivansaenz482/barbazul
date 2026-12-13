"""Calculos de impuestos para la venta (los precios del sistema incluyen IVA)."""
from decimal import Decimal

from app.dinero import a_decimal, redondear


def iva_porcentaje_actual():
    """IVA configurado en el SRI (15 por defecto)."""
    try:
        from app.models import SriConfig
        config = SriConfig.actual()
        if config and config.iva_porcentaje:
            return float(config.iva_porcentaje)
    except Exception:  # noqa: BLE001
        pass
    return 15.0


def desglose_iva(total, porcentaje=None):
    """Devuelve (subtotal_sin_iva, iva) a partir de un total que ya incluye IVA."""
    total = a_decimal(total)
    tasa = a_decimal(porcentaje if porcentaje is not None else iva_porcentaje_actual())
    if tasa <= 0:
        return redondear(total), Decimal("0.00")
    subtotal = redondear(total / (1 + tasa / 100))
    return subtotal, redondear(total - subtotal)
